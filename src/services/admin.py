"""Admin panel services: doctor management, assignments, 6-month review, audit logs.

Privacy rule: Admins see account metadata, assignment mappings, and anonymised
aggregate counts—never patients' medical images or individual screening pixels.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from src.auth.permissions import AuthorizationError, require_report_access, require_role
from src.auth.security import AuthSession, from_iso, to_iso, utc_now
from src.config import get_settings
from src.db.connection import get_db
from src.services.audit import log_audit_event


def add_doctor_note(
    session: AuthSession | None,
    report_id: int,
    note_text: str,
    *,
    database_url: str | None = None,
) -> None:
    """Allow an assigned doctor to record clinical follow-up advice on a report."""
    user = require_role(session, {"doctor"}, database_url=database_url)
    require_report_access(session, report_id, database_url=database_url)
    cleaned = note_text.strip()
    if not cleaned:
        raise ValueError("Note cannot be empty.")

    settings = get_settings()
    now_iso = to_iso(utc_now())
    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE reports
            SET doctor_notes = ?, reviewed_by_doctor_id = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (cleaned, user["id"], now_iso, report_id),
        )
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role="doctor",
            action="DOCTOR_NOTE_ADDED",
            target_table="reports",
            target_record_id=report_id,
        )


def list_doctors_for_admin(
    session: AuthSession | None, *, database_url: str | None = None
) -> list[dict[str, Any]]:
    """Return doctor verification metadata (admin only, no medical images)."""
    require_role(session, {"admin"}, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT
                id, full_name, email, phone, council_reg_number,
                verified_by, verified_on, expires_on,
                is_active, is_locked, locked_reason, must_change_password, created_at
            FROM users
            WHERE role = 'doctor'
            ORDER BY id DESC
            """
        )


def list_patients_for_assignment(
    session: AuthSession | None, *, database_url: str | None = None
) -> list[dict[str, Any]]:
    """Return non-clinical patient account list for doctor assignment (admin only)."""
    require_role(session, {"admin"}, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT
                p.id AS patient_id, p.patient_code, u.full_name, u.email, u.phone,
                p.consent_screening, p.consent_training_images, p.deletion_requested, p.created_at
            FROM patients p
            JOIN users u ON u.id = p.user_id
            ORDER BY p.id DESC
            """
        )


def list_doctor_assignments(
    session: AuthSession | None, *, database_url: str | None = None
) -> list[dict[str, Any]]:
    """List doctor-patient assignments (admin only)."""
    require_role(session, {"admin"}, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT
                da.id, da.doctor_user_id, doc.full_name AS doctor_name,
                doc.council_reg_number, da.patient_id, pat.patient_code,
                pu.full_name AS patient_name, da.is_active, da.assigned_at
            FROM doctor_assignments da
            JOIN users doc ON doc.id = da.doctor_user_id
            JOIN patients pat ON pat.id = da.patient_id
            JOIN users pu ON pu.id = pat.user_id
            ORDER BY da.assigned_at DESC
            """
        )


def unassign_doctor_from_patient(
    session: AuthSession | None,
    *,
    doctor_user_id: int,
    patient_id: int,
    database_url: str | None = None,
) -> None:
    """Deactivate a doctor-patient assignment (admin only)."""
    admin_user = require_role(session, {"admin"}, database_url=database_url)
    actor_role = admin_user["admin_subrole"] or "admin"
    settings = get_settings()
    now_iso = to_iso(utc_now())

    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE doctor_assignments
            SET is_active = 0, unassigned_at = ?
            WHERE doctor_user_id = ? AND patient_id = ?
            """,
            (now_iso, doctor_user_id, patient_id),
        )
        log_audit_event(
            db,
            actor_user_id=admin_user["id"],
            actor_role=actor_role,
            action="DOCTOR_PATIENT_UNASSIGNED",
            target_table="patients",
            target_record_id=patient_id,
            details={"doctor_user_id": doctor_user_id},
        )


def list_case_lifecycle_summary(
    session: AuthSession | None, *, database_url: str | None = None
) -> list[dict[str, Any]]:
    """Return non-image case lifecycle metadata (status & delete_after) for system_admin."""
    require_role(
        session,
        {"admin"},
        allowed_admin_subroles={"system_admin"},
        database_url=database_url,
    )
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT
                r.id AS report_id, p.patient_code, r.body_part,
                r.case_status, r.closed_on, r.delete_after,
                r.deletion_notice_sent, r.created_at
            FROM reports r
            JOIN patients p ON p.id = r.patient_id
            ORDER BY r.id DESC
            """
        )


def get_six_month_review_summary(
    session: AuthSession | None,
    *,
    expiring_within_days: int = 30,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Build the 6-month Admin Review dashboard data (counts & expiring doctors, no images)."""
    require_role(session, {"admin"}, database_url=database_url)
    settings = get_settings()
    now = utc_now()
    soon_cutoff = now + timedelta(days=expiring_within_days)
    six_months_ago_iso = to_iso(now - timedelta(days=180))

    with get_db(database_url or settings.database_url) as db:
        doctors = db.fetchall(
            """
            SELECT id, full_name, council_reg_number, verified_on, expires_on, is_locked, locked_reason
            FROM users WHERE role = 'doctor'
            """
        )
        active_doctors = [d for d in doctors if not d["is_locked"]]
        expiring_doctors = [
            d
            for d in doctors
            if d["expires_on"] and (d["is_locked"] or from_iso(d["expires_on"]) <= soon_cutoff)
        ]

        new_users_row = db.fetchone(
            "SELECT COUNT(*) AS cnt FROM users WHERE created_at >= ?",
            (six_months_ago_iso,),
        )
        due_reports_row = db.fetchone(
            """
            SELECT COUNT(*) AS cnt FROM reports
            WHERE case_status = 'pending_deletion'
               OR (delete_after IS NOT NULL AND delete_after <= ?)
            """,
            (to_iso(soon_cutoff),),
        )
        deletion_req_row = db.fetchone(
            "SELECT COUNT(*) AS cnt FROM patients WHERE deletion_requested = 1"
        )
        stats_rows = db.fetchall(
            """
            SELECT
                body_part,
                SUM(total_screenings) AS total_screenings,
                SUM(likely_deficient_count) AS likely_deficient_count,
                SUM(normal_count) AS normal_count
            FROM anonymised_stats
            GROUP BY body_part
            """
        )
        past_reviews = db.fetchall(
            """
            SELECT ar.id, u.full_name AS reviewed_by_name, ar.active_doctors_count,
                   ar.expiring_doctors_count, ar.new_users_count,
                   ar.cases_due_deletion_count, ar.notes, ar.reviewed_at
            FROM admin_reviews ar
            LEFT JOIN users u ON u.id = ar.reviewed_by_user_id
            ORDER BY ar.reviewed_at DESC
            LIMIT 10
            """
        )

    for row in stats_rows:
        total = int(row["total_screenings"] or 0)
        deficient = int(row["likely_deficient_count"] or 0)
        row["percent_deficient"] = round((deficient / total) * 100.0, 2) if total > 0 else 0.0

    return {
        "active_doctors_count": len(active_doctors),
        "expiring_or_expired_doctors_count": len(expiring_doctors),
        "expiring_or_expired_doctors": expiring_doctors,
        "new_users_last_180d_count": int(new_users_row["cnt"]) if new_users_row else 0,
        "cases_due_deletion_count": (
            (int(due_reports_row["cnt"]) if due_reports_row else 0)
            + (int(deletion_req_row["cnt"]) if deletion_req_row else 0)
        ),
        "anonymised_stats": stats_rows,
        "past_reviews": past_reviews,
    }


def record_admin_review(
    session: AuthSession | None,
    *,
    notes: str = "",
    database_url: str | None = None,
) -> int:
    """Sign off and log a 6-month Admin Review in `admin_reviews` and `audit_log`."""
    admin_user = require_role(session, {"admin"}, database_url=database_url)
    actor_role = admin_user["admin_subrole"] or "admin"
    summary = get_six_month_review_summary(session, database_url=database_url)
    settings = get_settings()
    now_iso = to_iso(utc_now())

    with get_db(database_url or settings.database_url) as db:
        cur = db.execute(
            """
            INSERT INTO admin_reviews (
                reviewed_by_user_id, active_doctors_count, expiring_doctors_count,
                new_users_count, cases_due_deletion_count, notes, reviewed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                admin_user["id"],
                summary["active_doctors_count"],
                summary["expiring_or_expired_doctors_count"],
                summary["new_users_last_180d_count"],
                summary["cases_due_deletion_count"],
                notes.strip() or None,
                now_iso,
            ),
        )
        review_id = int(cur.lastrowid)
        log_audit_event(
            db,
            actor_user_id=admin_user["id"],
            actor_role=actor_role,
            action="ADMIN_6MONTH_REVIEW_COMPLETED",
            target_table="admin_reviews",
            target_record_id=review_id,
            details={
                "active_doctors": summary["active_doctors_count"],
                "expiring_doctors": summary["expiring_or_expired_doctors_count"],
                "cases_due_deletion": summary["cases_due_deletion_count"],
            },
        )
        return review_id


def get_audit_logs(
    session: AuthSession | None,
    *,
    action_filter: str | None = None,
    role_filter: str | None = None,
    limit: int = 100,
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """Return non-PII audit log entries for system_admin or verification_admin."""
    require_role(session, {"admin"}, database_url=database_url)
    settings = get_settings()
    clauses: list[str] = []
    params: list[Any] = []

    if action_filter and action_filter != "ALL":
        clauses.append("action = ?")
        params.append(action_filter)
    if role_filter and role_filter != "ALL":
        clauses.append("actor_role = ?")
        params.append(role_filter)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(min(max(int(limit), 1), 500))

    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            f"""
            SELECT id, actor_user_id, actor_role, action, target_table, target_record_id, details_json, created_at
            FROM audit_log
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        )
