"""Data lifecycle, DPDP-aligned retention, 30-day notices, and hard-deletion jobs.

Note: Data retention periods must comply with applicable medical-record and
data-protection rules (for example, India's Digital Personal Data Protection Act,
2023). RETENTION_DAYS and RETENTION_NOTICE_DAYS are configurable via .env.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from src.auth.permissions import (
    AuthorizationError,
    require_patient_access,
    require_report_access,
    require_role,
)
from src.auth.security import AuthSession, from_iso, to_iso, utc_now
from src.auth.service import lock_expired_doctors
from src.config import get_settings
from src.db.connection import get_db
from src.services.audit import log_audit_event
from src.services.storage import delete_encrypted_file


def close_case(
    session: AuthSession | None,
    report_id: int,
    *,
    retention_days: int | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Close a screening case and schedule delete_after = closed_on + RETENTION_DAYS.

    Callable by the assigned doctor or system_admin.
    """
    settings = get_settings()
    days = retention_days if retention_days is not None else settings.retention_days
    now = utc_now()
    closed_iso = to_iso(now)
    delete_after_iso = to_iso(now + timedelta(days=days))

    if session is not None and session.role == "admin" and session.admin_subrole != "system_admin":
        raise AuthorizationError("Only assigned doctors or system_admin can close cases.")

    user, report = require_report_access(
        session,
        report_id,
        allow_admin_with_task_reason="system_admin_case_closure",
        database_url=database_url,
    )
    if user["role"] == "patient":
        raise AuthorizationError("Patients cannot manually close clinical cases; request deletion instead.")
    if user["role"] == "admin" and user.get("admin_subrole") != "system_admin":
        raise AuthorizationError("Only assigned doctors or system_admin can close cases.")

    actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]
    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE reports
            SET case_status = 'closed',
                closed_on = ?,
                delete_after = ?
            WHERE id = ?
            """,
            (closed_iso, delete_after_iso, report_id),
        )
        # Align this patient's chat_logs delete_after if not already set sooner
        db.execute(
            """
            UPDATE chat_logs
            SET delete_after = ?
            WHERE user_id = (SELECT user_id FROM patients WHERE id = ?)
              AND (delete_after IS NULL OR delete_after > ?)
            """,
            (delete_after_iso, report["patient_id"], delete_after_iso),
        )
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="CASE_CLOSED",
            target_table="reports",
            target_record_id=report_id,
            details={"retention_days": days, "delete_after": delete_after_iso},
        )

    return {
        "report_id": report_id,
        "case_status": "closed",
        "closed_on": closed_iso,
        "delete_after": delete_after_iso,
    }


def request_early_deletion(
    session: AuthSession | None,
    *,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Allow a patient to request immediate/early deletion of their personal data."""
    user = require_role(session, {"patient"}, database_url=database_url)
    settings = get_settings()
    now_iso = to_iso(utc_now())

    with get_db(database_url or settings.database_url) as db:
        patient = db.fetchone("SELECT id FROM patients WHERE user_id = ?", (user["id"],))
        if patient is None:
            raise AuthorizationError("Patient profile not found.")
        patient_id = int(patient["id"])

        db.execute(
            """
            UPDATE patients
            SET deletion_requested = 1, deletion_requested_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, now_iso, patient_id),
        )
        db.execute(
            """
            UPDATE reports
            SET case_status = 'pending_deletion',
                pending_deletion_marked_at = ?,
                delete_after = ?
            WHERE patient_id = ?
            """,
            (now_iso, now_iso, patient_id),
        )
        db.execute(
            "UPDATE chat_logs SET delete_after = ? WHERE user_id = ?",
            (now_iso, user["id"]),
        )
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role="patient",
            action="PATIENT_EARLY_DELETION_REQUESTED",
            target_table="patients",
            target_record_id=patient_id,
        )

    return {"patient_id": patient_id, "deletion_requested_at": now_iso}


def _hard_delete_report_files_and_row(db, report: dict[str, Any]) -> None:
    """Delete encrypted image, thumbnail, Grad-CAM files, and DB row; log ID only."""
    delete_encrypted_file(report.get("encrypted_image_path"))
    delete_encrypted_file(report.get("encrypted_thumbnail_path"))
    delete_encrypted_file(report.get("encrypted_gradcam_path"))

    report_id = int(report["id"])
    db.execute("DELETE FROM reports WHERE id = ?", (report_id,))
    log_audit_event(
        db,
        actor_user_id=None,
        actor_role="system_cron",
        action="DATA_HARD_DELETED",
        target_table="reports",
        target_record_id=report_id,
        details={"files_purged": True},
    )


def run_daily_cleanup(*, database_url: str | None = None) -> dict[str, int]:
    """Execute the daily maintenance job:

    1. Auto-lock expired doctor accounts (6-month validity elapsed).
    2. Send 30-day advance deletion notice and mark due cases `pending_deletion`.
    3. Hard-delete expired reports + encrypted images/thumbnails/Grad-CAMs (log ID only).
    4. Hard-delete patients who requested early deletion after purging their reports.
    5. Purge expired chat_logs and stale OTP records.
    """
    settings = get_settings()
    db_target = database_url or settings.database_url
    now = utc_now()
    now_iso = to_iso(now)
    notice_horizon = now + timedelta(days=settings.retention_notice_days)

    doctors_locked = lock_expired_doctors(database_url=db_target)
    notices_sent = 0
    reports_deleted = 0
    patients_deleted = 0
    chat_logs_deleted = 0

    with get_db(db_target) as db:
        # 2. Mark cases within 30 days of delete_after as pending_deletion + record notice
        closed_cases = db.fetchall(
            """
            SELECT id, patient_id, delete_after, deletion_notice_sent
            FROM reports
            WHERE case_status = 'closed' AND delete_after IS NOT NULL
            """
        )
        for rep in closed_cases:
            del_dt = from_iso(rep["delete_after"])
            if del_dt > now and del_dt <= notice_horizon and not rep["deletion_notice_sent"]:
                db.execute(
                    """
                    UPDATE reports
                    SET case_status = 'pending_deletion',
                        deletion_notice_sent = 1,
                        deletion_notice_sent_at = ?,
                        pending_deletion_marked_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, now_iso, rep["id"]),
                )
                log_audit_event(
                    db,
                    actor_user_id=None,
                    actor_role="system_cron",
                    action="RETENTION_30D_NOTICE_SENT",
                    target_table="reports",
                    target_record_id=int(rep["id"]),
                    details={"delete_after": rep["delete_after"]},
                )
                notices_sent += 1

        # 3. Hard-delete reports whose delete_after has arrived
        due_reports = db.fetchall(
            """
            SELECT * FROM reports
            WHERE delete_after IS NOT NULL
            """
        )
        for rep in due_reports:
            if from_iso(rep["delete_after"]) <= now:
                _hard_delete_report_files_and_row(db, rep)
                reports_deleted += 1

        # 4. Hard-delete patients who requested early deletion (after reports are purged)
        deletion_patients = db.fetchall(
            "SELECT id, user_id FROM patients WHERE deletion_requested = 1"
        )
        for pat in deletion_patients:
            pat_id = int(pat["id"])
            uid = int(pat["user_id"])
            remaining_reports = db.fetchall(
                "SELECT * FROM reports WHERE patient_id = ?", (pat_id,)
            )
            for rep in remaining_reports:
                _hard_delete_report_files_and_row(db, rep)
                reports_deleted += 1

            # Delete user row -> cascades to patients, doctor_assignments, chat_logs
            db.execute("DELETE FROM users WHERE id = ?", (uid,))
            log_audit_event(
                db,
                actor_user_id=None,
                actor_role="system_cron",
                action="PATIENT_ACCOUNT_HARD_DELETED",
                target_table="patients",
                target_record_id=pat_id,
                details={"reason": "patient_requested_deletion"},
            )
            patients_deleted += 1

        # 5. Purge expired chat logs & old OTP verification records (> 24h)
        expired_chats = db.fetchall(
            "SELECT id, delete_after FROM chat_logs WHERE delete_after IS NOT NULL"
        )
        expired_chat_ids = [
            int(c["id"]) for c in expired_chats if from_iso(c["delete_after"]) <= now
        ]
        for cid in expired_chat_ids:
            db.execute("DELETE FROM chat_logs WHERE id = ?", (cid,))
            chat_logs_deleted += 1

        if chat_logs_deleted > 0:
            log_audit_event(
                db,
                actor_user_id=None,
                actor_role="system_cron",
                action="CHAT_LOGS_PURGED",
                target_table="chat_logs",
                details={"count": chat_logs_deleted},
            )

        otp_cutoff = to_iso(now - timedelta(hours=24))
        db.execute("DELETE FROM otp_verifications WHERE created_at <= ?", (otp_cutoff,))

    return {
        "doctors_locked": doctors_locked,
        "notices_sent": notices_sent,
        "reports_deleted": reports_deleted,
        "patients_deleted": patients_deleted,
        "chat_logs_deleted": chat_logs_deleted,
    }
