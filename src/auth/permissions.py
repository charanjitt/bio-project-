"""Server-side RBAC, session validation, and patient/report ownership checks.

All permissions are enforced here in Python using the authenticated database
record—never from UI visibility, query parameters, or chatbot text.
"""

from __future__ import annotations

from typing import Any

from src.auth.security import AuthSession, decode_session_token, from_iso, to_iso, utc_now
from src.config import get_settings
from src.db.connection import get_db
from src.services.audit import log_audit_event


class AuthenticationError(Exception):
    """Raised when a user is unauthenticated, locked, or has an expired session/account."""


class AuthorizationError(Exception):
    """Raised when an authenticated user lacks permission for the requested action."""


def _effective_actor_role(user: dict[str, Any]) -> str:
    if user["role"] == "admin" and user.get("admin_subrole"):
        return str(user["admin_subrole"])
    return str(user["role"])


def require_authenticated(
    session: AuthSession | None,
    *,
    allow_password_change_only: bool = False,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Validate session token, DB account status, lockouts, and doctor 6-month expiry."""
    if session is None or not session.token:
        raise AuthenticationError("Please sign in to continue.")

    settings = get_settings()
    payload = decode_session_token(session.token, settings.session_secret)
    if payload is None:
        raise AuthenticationError("Session expired or invalid. Please sign in again.")

    user_id = int(payload["uid"])
    with get_db(database_url or settings.database_url) as db:
        user = db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        if user is None or not user["is_active"]:
            raise AuthenticationError("Account unavailable. Please contact support.")

        now = utc_now()

        # Check temporary brute-force lockout
        if user["locked_until"] and from_iso(user["locked_until"]) > now:
            raise AuthenticationError("Account is temporarily locked due to failed login attempts.")

        # Enforce 6-month doctor account validity on every request
        if user["role"] == "doctor" and user["expires_on"] and from_iso(user["expires_on"]) <= now:
            if not user["is_locked"]:
                db.execute(
                    """
                    UPDATE users
                    SET is_locked = 1, locked_reason = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    ("account_expired", to_iso(now), user["id"]),
                )
                log_audit_event(
                    db,
                    actor_user_id=None,
                    actor_role="system_cron",
                    action="DOCTOR_EXPIRED_LOCKED",
                    target_table="users",
                    target_record_id=user["id"],
                    details={"reason": "6_month_validity_expired"},
                )
                db.commit()
            raise AuthenticationError(
                "Doctor account validity (6 months) has expired. Please renew in person with Verification Admin."
            )

        if user["is_locked"]:
            raise AuthenticationError("Account is locked. Please contact an administrator.")

        if user["must_change_password"] and not allow_password_change_only:
            raise AuthorizationError(
                "You must change your temporary password before accessing the system."
            )

        return user


def require_role(
    session: AuthSession | None,
    allowed_roles: set[str],
    *,
    allowed_admin_subroles: set[str] | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Enforce that the authenticated user holds an allowed role (and admin subrole)."""
    user = require_authenticated(session, database_url=database_url)
    actor_role = _effective_actor_role(user)
    settings = get_settings()

    role_ok = user["role"] in allowed_roles
    subrole_ok = True
    if user["role"] == "admin" and allowed_admin_subroles is not None:
        subrole_ok = user.get("admin_subrole") in allowed_admin_subroles

    if not (role_ok and subrole_ok):
        with get_db(database_url or settings.database_url) as db:
            log_audit_event(
                db,
                actor_user_id=user["id"],
                actor_role=actor_role,
                action="UNAUTHORIZED_ACCESS_DENIED",
                details={
                    "required_roles": sorted(allowed_roles),
                    "required_subroles": sorted(allowed_admin_subroles) if allowed_admin_subroles else [],
                },
            )
        raise AuthorizationError("You do not have permission to perform this action.")

    return user


def require_patient_access(
    session: AuthSession | None,
    target_patient_id: int,
    *,
    allow_admin_with_task_reason: str | None = None,
    database_url: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Enforce ownership/assignment rules before reading any patient data.

    - Patient: can access ONLY their own patient record.
    - Doctor: can access ONLY patients actively assigned in doctor_assignments.
    - Admin: denied by default for patient medical data unless an explicit assigned
      maintenance/audit reason is provided (and recorded in audit_log).
    """
    user = require_authenticated(session, database_url=database_url)
    actor_role = _effective_actor_role(user)
    settings = get_settings()

    with get_db(database_url or settings.database_url) as db:
        patient = db.fetchone("SELECT * FROM patients WHERE id = ?", (target_patient_id,))
        if patient is None:
            raise AuthorizationError("Record not found or access denied.")

        allowed = False
        if user["role"] == "patient":
            allowed = patient["user_id"] == user["id"]
        elif user["role"] == "doctor":
            assignment = db.fetchone(
                """
                SELECT id FROM doctor_assignments
                WHERE doctor_user_id = ? AND patient_id = ? AND is_active = 1
                """,
                (user["id"], target_patient_id),
            )
            allowed = assignment is not None
        elif user["role"] == "admin":
            if allow_admin_with_task_reason:
                allowed = True
                log_audit_event(
                    db,
                    actor_user_id=user["id"],
                    actor_role=actor_role,
                    action="ADMIN_ASSIGNED_PATIENT_ACCESS",
                    target_table="patients",
                    target_record_id=target_patient_id,
                    details={"task_reason": allow_admin_with_task_reason},
                )

        if not allowed:
            log_audit_event(
                db,
                actor_user_id=user["id"],
                actor_role=actor_role,
                action="UNAUTHORIZED_ACCESS_DENIED",
                target_table="patients",
                target_record_id=target_patient_id,
            )
            db.commit()
            raise AuthorizationError("Record not found or access denied.")

        return user, patient


def require_report_access(
    session: AuthSession | None,
    report_id: int,
    *,
    allow_admin_with_task_reason: str | None = None,
    database_url: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Verify the authenticated user is allowed to open a specific screening report."""
    user = require_authenticated(session, database_url=database_url)
    actor_role = _effective_actor_role(user)
    settings = get_settings()

    with get_db(database_url or settings.database_url) as db:
        report = db.fetchone("SELECT * FROM reports WHERE id = ?", (report_id,))

    if report is None:
        raise AuthorizationError("Record not found or access denied.")

    # Delegate ownership/assignment validation to require_patient_access
    require_patient_access(
        session,
        int(report["patient_id"]),
        allow_admin_with_task_reason=allow_admin_with_task_reason,
        database_url=database_url,
    )

    with get_db(database_url or settings.database_url) as db:
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="REPORT_VIEWED",
            target_table="reports",
            target_record_id=report_id,
        )

    return user, report
