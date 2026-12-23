"""Authentication workflows: patient OTP signup, doctor provisioning, login, expiry."""

from __future__ import annotations

import secrets
import sqlite3
from datetime import timedelta
from typing import Any

from src.auth.otp_delivery import (
    EmailSenderFn,
    OtpDeliveryError,
    WhatsappSenderFn,
    deliver_otp,
    validate_and_normalize_contact,
)
from src.auth.permissions import (
    AuthenticationError,
    AuthorizationError,
    require_authenticated,
    require_role,
)
from src.auth.supabase_auth import (
    SupabaseAuthError,
    is_supabase_configured,
    supabase_admin_update_password,
    supabase_sign_in_password,
    supabase_sign_up_user,
    supabase_verify_access_token,
)
from src.auth.security import (
    AuthSession,
    create_session_token,
    from_iso,
    generate_otp_code,
    generate_temporary_password,
    hash_otp,
    hash_password,
    to_iso,
    utc_now,
    validate_password_strength,
    verify_otp_hash,
    verify_password,
)
from src.config import get_settings
from src.db.connection import get_db
from src.services.audit import log_audit_event

VALID_LANGUAGES = {"en", "kn", "hi", "te"}


def _normalize_contact(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    return cleaned or None


def bootstrap_admin(
    *,
    email: str,
    full_name: str,
    password: str,
    admin_subrole: str,
    phone: str | None = None,
    database_url: str | None = None,
) -> int:
    """Create an initial verification_admin or system_admin for setup/testing."""
    if admin_subrole not in {"verification_admin", "system_admin"}:
        raise ValueError("admin_subrole must be 'verification_admin' or 'system_admin'.")

    ok, msg = validate_password_strength(password)
    if not ok:
        raise ValueError(msg)

    settings = get_settings()
    pw_hash = hash_password(password)
    now_iso = to_iso(utc_now())

    with get_db(database_url or settings.database_url) as db:
        cur = db.execute(
            """
            INSERT INTO users (
                email, phone, full_name, password_hash, role, admin_subrole,
                is_verified, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'admin', ?, 1, 1, ?, ?)
            """,
            (_normalize_contact(email), _normalize_contact(phone), full_name.strip(), pw_hash, admin_subrole, now_iso, now_iso),
        )
        admin_id = int(cur.lastrowid)
        log_audit_event(
            db,
            actor_user_id=admin_id,
            actor_role=admin_subrole,
            action="ADMIN_BOOTSTRAPPED",
            target_table="users",
            target_record_id=admin_id,
        )
        return admin_id


def request_patient_otp(
    contact_target: str,
    *,
    purpose: str = "register",
    email_sender: EmailSenderFn | None = None,
    whatsapp_sender: WhatsappSenderFn | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Generate a 6-digit OTP, deliver via Email/WhatsApp provider, and store only its hash."""
    target, channel = validate_and_normalize_contact(contact_target)
    if purpose not in {"register", "password_reset"}:
        raise ValueError("Unsupported OTP purpose.")

    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)

    with get_db(database_url or settings.database_url) as db:
        # 1. Enforce resend cooldown
        if settings.otp_resend_cooldown_seconds > 0:
            cooldown_cutoff = to_iso(now - timedelta(seconds=settings.otp_resend_cooldown_seconds))
            latest = db.fetchone(
                """
                SELECT created_at FROM otp_verifications
                WHERE contact_target = ? AND purpose = ? AND delivery_status != 'failed'
                ORDER BY id DESC
                LIMIT 1
                """,
                (target, purpose),
            )
            if latest and latest["created_at"] > cooldown_cutoff:
                raise ValueError(
                    f"Please wait {settings.otp_resend_cooldown_seconds} seconds before requesting another OTP."
                )

        # 2. Enforce 15-minute request rate limit
        recent_cutoff = to_iso(now - timedelta(minutes=15))
        recent_row = db.fetchone(
            """
            SELECT COUNT(*) AS cnt FROM otp_verifications
            WHERE contact_target = ? AND created_at >= ?
            """,
            (target, recent_cutoff),
        )
        if recent_row and int(recent_row["cnt"]) >= settings.otp_rate_limit_count:
            raise ValueError("Too many OTP requests. Please wait a few minutes and try again.")

    # 3. Generate secure OTP and deliver via provider BEFORE invalidating previous OTPs
    otp_code = generate_otp_code()
    otp_digest = hash_otp(target, otp_code, settings.session_secret)
    expires_at = to_iso(now + timedelta(minutes=settings.otp_expiry_minutes))

    try:
        provider_name, delivery_status = deliver_otp(
            contact_target=target,
            channel=channel,
            otp_code=otp_code,
            expires_minutes=settings.otp_expiry_minutes,
            settings=settings,
            email_sender=email_sender,
            whatsapp_sender=whatsapp_sender,
        )
    except OtpDeliveryError:
        with get_db(database_url or settings.database_url) as db:
            db.execute(
                """
                INSERT INTO otp_verifications (
                    contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at
                )
                VALUES (?, ?, ?, ?, ?, 'failed', ?)
                """,
                (target, channel, otp_digest, purpose, "provider_error", expires_at),
            )
            log_audit_event(
                db,
                actor_user_id=None,
                actor_role="anonymous",
                action="OTP_DELIVERY_FAILED",
                target_table="otp_verifications",
                details={"channel": channel, "purpose": purpose},
            )
            db.commit()
        raise

    # 4. Delivery succeeded (or local prototype simulated): invalidate prior active OTPs
    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE otp_verifications
            SET invalidated_at = ?
            WHERE contact_target = ? AND purpose = ?
              AND verified_at IS NULL AND invalidated_at IS NULL
            """,
            (now_iso, target, purpose),
        )
        db.execute(
            """
            INSERT INTO otp_verifications (
                contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (target, channel, otp_digest, purpose, provider_name, delivery_status, expires_at),
        )
        log_audit_event(
            db,
            actor_user_id=None,
            actor_role="anonymous",
            action="OTP_SENT",
            target_table="otp_verifications",
            details={"channel": channel, "provider": provider_name, "purpose": purpose},
        )

    is_prototype = bool(
        settings.app_env == "development" and settings.dev_mode and delivery_status == "dev_only"
    )
    if channel == "whatsapp":
        msg = (
            f"Local Prototype Mode: simulated WhatsApp OTP (valid {settings.otp_expiry_minutes} minutes)."
            if is_prototype
            else f"OTP sent to your WhatsApp number (valid {settings.otp_expiry_minutes} minutes)."
        )
    else:
        msg = (
            f"Local Prototype Mode: simulated Email OTP (valid {settings.otp_expiry_minutes} minutes)."
            if is_prototype
            else f"Verification code sent to your email address (valid {settings.otp_expiry_minutes} minutes)."
        )

    response: dict[str, Any] = {
        "sent": True,
        "channel": channel,
        "expires_minutes": settings.otp_expiry_minutes,
        "cooldown_seconds": settings.otp_resend_cooldown_seconds,
        "prototype_mode": is_prototype,
        "message": msg,
    }
    # Strictly reveal prototype OTP ONLY when unconfigured in local development
    if is_prototype:
        response["prototype_otp"] = otp_code
    return response


def verify_patient_otp(
    contact_target: str,
    otp_code: str,
    *,
    purpose: str = "register",
    database_url: str | None = None,
) -> bool:
    """Verify a submitted OTP against its stored hash, enforcing expiry and max attempts."""
    try:
        target, _ = validate_and_normalize_contact(contact_target)
    except ValueError as exc:
        raise AuthenticationError("Invalid or expired verification code.") from exc

    cleaned_otp = (otp_code or "").strip()
    if not cleaned_otp or not cleaned_otp.isdigit() or len(cleaned_otp) != 6:
        raise AuthenticationError("Invalid or expired verification code.")

    settings = get_settings()
    now = utc_now()

    with get_db(database_url or settings.database_url) as db:
        row = db.fetchone(
            """
            SELECT * FROM otp_verifications
            WHERE contact_target = ? AND purpose = ?
              AND verified_at IS NULL AND invalidated_at IS NULL
              AND delivery_status != 'failed'
            ORDER BY id DESC
            LIMIT 1
            """,
            (target, purpose),
        )
        if row is None:
            raise AuthenticationError("Invalid or expired verification code.")

        if int(row["attempts"]) >= settings.otp_max_attempts:
            raise AuthenticationError("Too many incorrect OTP attempts. Please request a new code.")

        if from_iso(row["expires_at"]) <= now:
            raise AuthenticationError("Verification code has expired. Please request a new code.")

        if not verify_otp_hash(target, cleaned_otp, row["otp_hash"], settings.session_secret):
            db.execute(
                "UPDATE otp_verifications SET attempts = attempts + 1 WHERE id = ?",
                (row["id"],),
            )
            db.commit()
            raise AuthenticationError("Invalid or expired verification code.")

        db.execute(
            "UPDATE otp_verifications SET verified_at = ? WHERE id = ?",
            (to_iso(now), row["id"]),
        )
        return True


def register_patient(
    *,
    full_name: str,
    password: str,
    consent_screening: bool,
    consent_training_images: bool = False,
    email: str | None = None,
    phone: str | None = None,
    age: int | None = None,
    sex: str | None = None,
    village_or_city: str | None = None,
    preferred_language: str = "en",
    database_url: str | None = None,
) -> dict[str, Any]:
    """Self-register a patient ONLY after OTP verification and explicit screening consent."""
    norm_email: str | None = None
    norm_phone: str | None = None
    if email and email.strip():
        norm_email, ch = validate_and_normalize_contact(email)
        if ch != "email":
            raise ValueError("Invalid email address.")
    if phone and phone.strip():
        norm_phone, ch = validate_and_normalize_contact(phone)
        if ch != "whatsapp":
            raise ValueError("Please include country code on mobile number (e.g. +919876543210).")
    if not norm_email and not norm_phone:
        raise ValueError("Provide an email address or mobile number with country code.")
    if not consent_screening:
        raise ValueError("Explicit consent for screening is required to register.")
    if preferred_language not in VALID_LANGUAGES:
        preferred_language = "en"

    ok, msg = validate_password_strength(password)
    if not ok:
        raise ValueError(msg)

    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)
    contact_targets = [c for c in (norm_email, norm_phone) if c is not None]

    with get_db(database_url or settings.database_url) as db:
        # Confirm at least one contact method has a verified OTP within the last 30 minutes
        verified_otp = None
        for target in contact_targets:
            candidate = db.fetchone(
                """
                SELECT * FROM otp_verifications
                WHERE contact_target = ? AND purpose = 'register' AND verified_at IS NOT NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                (target,),
            )
            if candidate and from_iso(candidate["verified_at"]) >= (now - timedelta(minutes=30)):
                verified_otp = candidate
                break

        if verified_otp is None:
            raise AuthenticationError("Please verify your email or phone with an OTP before registering.")

        supabase_uid: str | None = None
        if is_supabase_configured(settings):
            try:
                supabase_uid = supabase_sign_up_user(
                    email=norm_email,
                    phone=norm_phone,
                    password=password,
                    full_name=full_name,
                    settings=settings,
                )
            except SupabaseAuthError as exc:
                raise ValueError(str(exc)) from exc

        pw_hash = hash_password(password)
        try:
            # Role is ALWAYS hard-coded to 'patient' for self-registration.
            cur = db.execute(
                """
                INSERT INTO users (
                    email, phone, full_name, password_hash, role, admin_subrole,
                    is_verified, is_active, preferred_language, supabase_uid, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'patient', NULL, 1, 1, ?, ?, ?, ?)
                """,
                (
                    norm_email,
                    norm_phone,
                    full_name.strip(),
                    pw_hash,
                    preferred_language,
                    supabase_uid,
                    now_iso,
                    now_iso,
                ),
            )
        except sqlite3.IntegrityError as exc:
            email_taken = bool(
                norm_email and db.fetchone("SELECT 1 FROM users WHERE email = ?", (norm_email,))
            )
            phone_taken = bool(
                norm_phone and db.fetchone("SELECT 1 FROM users WHERE phone = ?", (norm_phone,))
            )
            if email_taken and not phone_taken:
                raise ValueError(
                    "This email address is already registered. Leave Email blank to sign up with your verified phone only, or sign in."
                ) from exc
            if phone_taken and not email_taken:
                raise ValueError(
                    "This phone number is already registered. Please sign in or use Forgot Password."
                ) from exc
            raise ValueError("An account with this email or phone already exists. Please sign in.") from exc

        user_id = int(cur.lastrowid)
        patient_code = f"PT-{now.year}-{secrets.token_hex(3).upper()}"

        p_cur = db.execute(
            """
            INSERT INTO patients (
                user_id, patient_code, age, sex, village_or_city,
                consent_screening, consent_screening_at,
                consent_training_images, consent_training_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                patient_code,
                age,
                sex,
                village_or_city,
                now_iso,
                1 if consent_training_images else 0,
                now_iso if consent_training_images else None,
                now_iso,
                now_iso,
            ),
        )
        patient_id = int(p_cur.lastrowid)

        # Consume the verified OTP so it cannot be replayed
        db.execute("DELETE FROM otp_verifications WHERE id = ?", (verified_otp["id"],))

        log_audit_event(
            db,
            actor_user_id=user_id,
            actor_role="patient",
            action="PATIENT_REGISTERED",
            target_table="patients",
            target_record_id=patient_id,
            details={"consent_training_images": bool(consent_training_images)},
        )

    return {"user_id": user_id, "patient_id": patient_id, "patient_code": patient_code}


def create_doctor_account(
    admin_session: AuthSession | None,
    *,
    full_name: str,
    council_reg_number: str,
    email: str | None = None,
    phone: str | None = None,
    encrypted_doc_path: str | None = None,
    validity_days: int | None = None,
    preferred_language: str = "en",
    database_url: str | None = None,
) -> dict[str, Any]:
    """Create a physically verified doctor account (verification_admin only).

    Generates a one-time temporary password with must_change_password = 1 and
    sets expires_on = now + 6 months (default 180 days).
    """
    admin_user = require_role(
        admin_session,
        {"admin"},
        allowed_admin_subroles={"verification_admin"},
        database_url=database_url,
    )

    norm_email = _normalize_contact(email)
    norm_phone = _normalize_contact(phone)
    reg_num = council_reg_number.strip().upper()
    if not norm_email and not norm_phone:
        raise ValueError("Provide an email address or phone number for the doctor.")
    if not reg_num:
        raise ValueError("Medical council registration number is required.")
    if preferred_language not in VALID_LANGUAGES:
        preferred_language = "en"

    settings = get_settings()
    days = validity_days if validity_days is not None else settings.doctor_validity_days
    now = utc_now()
    now_iso = to_iso(now)
    expires_iso = to_iso(now + timedelta(days=days))
    temp_password = generate_temporary_password()
    pw_hash = hash_password(temp_password)
    supabase_uid: str | None = None
    if is_supabase_configured(settings) and settings.supabase_service_role_key:
        try:
            supabase_uid = supabase_sign_up_user(
                email=norm_email,
                phone=norm_phone,
                password=temp_password,
                full_name=full_name,
                settings=settings,
            )
        except SupabaseAuthError as exc:
            raise ValueError(str(exc)) from exc

    with get_db(database_url or settings.database_url) as db:
        try:
            cur = db.execute(
                """
                INSERT INTO users (
                    email, phone, full_name, password_hash, role, admin_subrole,
                    is_verified, is_active, must_change_password, preferred_language,
                    council_reg_number, verified_by, verified_on, expires_on,
                    encrypted_doc_path, supabase_uid, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'doctor', NULL, 1, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_email,
                    norm_phone,
                    full_name.strip(),
                    pw_hash,
                    preferred_language,
                    reg_num,
                    admin_user["id"],
                    now_iso,
                    expires_iso,
                    encrypted_doc_path,
                    supabase_uid,
                    now_iso,
                    now_iso,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Doctor email, phone, or council registration number already exists.") from exc

        doctor_user_id = int(cur.lastrowid)
        log_audit_event(
            db,
            actor_user_id=admin_user["id"],
            actor_role="verification_admin",
            action="DOCTOR_CREATED",
            target_table="users",
            target_record_id=doctor_user_id,
            details={"validity_days": days, "has_encrypted_doc": bool(encrypted_doc_path)},
        )

    return {
        "doctor_user_id": doctor_user_id,
        "temporary_password": temp_password,
        "expires_on": expires_iso,
    }


def renew_doctor_account(
    admin_session: AuthSession | None,
    doctor_user_id: int,
    *,
    validity_days: int | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Renew an expired or expiring doctor account in person (verification_admin only)."""
    admin_user = require_role(
        admin_session,
        {"admin"},
        allowed_admin_subroles={"verification_admin"},
        database_url=database_url,
    )
    settings = get_settings()
    days = validity_days if validity_days is not None else settings.doctor_validity_days
    now = utc_now()
    now_iso = to_iso(now)
    new_expires_iso = to_iso(now + timedelta(days=days))

    with get_db(database_url or settings.database_url) as db:
        doctor = db.fetchone(
            "SELECT id, role FROM users WHERE id = ?", (doctor_user_id,)
        )
        if doctor is None or doctor["role"] != "doctor":
            raise ValueError("Doctor account not found.")

        db.execute(
            """
            UPDATE users
            SET is_locked = 0,
                locked_reason = NULL,
                failed_login_attempts = 0,
                locked_until = NULL,
                verified_by = ?,
                verified_on = ?,
                expires_on = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (admin_user["id"], now_iso, new_expires_iso, now_iso, doctor_user_id),
        )
        log_audit_event(
            db,
            actor_user_id=admin_user["id"],
            actor_role="verification_admin",
            action="DOCTOR_RENEWED",
            target_table="users",
            target_record_id=doctor_user_id,
            details={"validity_days": days},
        )

    return {"doctor_user_id": doctor_user_id, "expires_on": new_expires_iso}


def lock_expired_doctors(*, database_url: str | None = None) -> int:
    """Auto-lock all doctor accounts whose 6-month validity has passed (not deleted)."""
    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)
    locked_count = 0

    with get_db(database_url or settings.database_url) as db:
        doctors = db.fetchall(
            """
            SELECT id, expires_on FROM users
            WHERE role = 'doctor' AND is_locked = 0 AND expires_on IS NOT NULL
            """
        )
        for doc in doctors:
            if from_iso(doc["expires_on"]) <= now:
                db.execute(
                    """
                    UPDATE users
                    SET is_locked = 1, locked_reason = 'account_expired', updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, doc["id"]),
                )
                log_audit_event(
                    db,
                    actor_user_id=None,
                    actor_role="system_cron",
                    action="DOCTOR_EXPIRED_LOCKED",
                    target_table="users",
                    target_record_id=doc["id"],
                    details={"reason": "6_month_validity_expired"},
                )
                locked_count += 1

    return locked_count


def assign_doctor_to_patient(
    admin_session: AuthSession | None,
    *,
    doctor_user_id: int,
    patient_id: int,
    database_url: str | None = None,
) -> None:
    """Assign an active verified doctor to a specific patient (admin only)."""
    admin_user = require_role(admin_session, {"admin"}, database_url=database_url)
    actor_role = admin_user["admin_subrole"] or "admin"
    settings = get_settings()
    now_iso = to_iso(utc_now())

    with get_db(database_url or settings.database_url) as db:
        doctor = db.fetchone(
            "SELECT id, role, is_active, is_locked FROM users WHERE id = ?",
            (doctor_user_id,),
        )
        if doctor is None or doctor["role"] != "doctor" or not doctor["is_active"] or doctor["is_locked"]:
            raise ValueError("Selected doctor account is unavailable.")

        patient = db.fetchone("SELECT id FROM patients WHERE id = ?", (patient_id,))
        if patient is None:
            raise ValueError("Patient record not found.")

        db.execute(
            """
            INSERT INTO doctor_assignments (doctor_user_id, patient_id, assigned_by, is_active, assigned_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT (doctor_user_id, patient_id)
            DO UPDATE SET is_active = 1, assigned_by = excluded.assigned_by, assigned_at = excluded.assigned_at, unassigned_at = NULL
            """,
            (doctor_user_id, patient_id, admin_user["id"], now_iso),
        )
        log_audit_event(
            db,
            actor_user_id=admin_user["id"],
            actor_role=actor_role,
            action="DOCTOR_PATIENT_ASSIGNED",
            target_table="patients",
            target_record_id=patient_id,
            details={"doctor_user_id": doctor_user_id},
        )


def authenticate_user(
    identifier: str,
    password: str,
    *,
    database_url: str | None = None,
) -> AuthSession:
    """Authenticate email/phone + password with brute-force lockout & expiry checks."""
    ident = _normalize_contact(identifier)
    if not ident or not password:
        raise AuthenticationError("Invalid credentials.")
    if "@" not in ident:
        try:
            ident, _ = validate_and_normalize_contact(ident)
        except ValueError:
            pass

    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)

    with get_db(database_url or settings.database_url) as db:
        user = db.fetchone(
            "SELECT * FROM users WHERE email = ? OR phone = ?",
            (ident, ident),
        )
        if user is None:
            raise AuthenticationError("Invalid credentials.")

        if not user["is_active"]:
            raise AuthenticationError("Invalid credentials.")

        if user["locked_until"] and from_iso(user["locked_until"]) > now:
            raise AuthenticationError(
                "Account temporarily locked after too many failed attempts. Try again later."
            )

        # Verify password FIRST so attackers with wrong passwords cannot enumerate locked/expired accounts
        password_ok = False
        if is_supabase_configured(settings) and user.get("supabase_uid"):
            try:
                supabase_sign_in_password(
                    email=user["email"],
                    phone=user["phone"],
                    password=password,
                    settings=settings,
                )
                password_ok = True
            except SupabaseAuthError:
                password_ok = False
        else:
            password_ok = verify_password(password, user["password_hash"])

        if not password_ok:
            attempts = int(user["failed_login_attempts"]) + 1
            locked_until = None
            action = "LOGIN_FAILED"
            if attempts >= settings.max_login_attempts:
                locked_until = to_iso(now + timedelta(minutes=settings.lockout_minutes))
                action = "LOGIN_LOCKED"

            db.execute(
                """
                UPDATE users
                SET failed_login_attempts = ?, locked_until = ?, updated_at = ?
                WHERE id = ?
                """,
                (attempts, locked_until, now_iso, user["id"]),
            )
            actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]
            log_audit_event(
                db,
                actor_user_id=user["id"],
                actor_role=actor_role,
                action=action,
                target_table="users",
                target_record_id=user["id"],
                details={"attempt_count": attempts},
            )
            db.commit()
            if locked_until:
                raise AuthenticationError(
                    "Account temporarily locked after too many failed attempts. Try again later."
                )
            raise AuthenticationError("Invalid credentials.")

        # Check 6-month doctor expiry after password verification
        if user["role"] == "doctor" and user["expires_on"] and from_iso(user["expires_on"]) <= now:
            if not user["is_locked"]:
                db.execute(
                    """
                    UPDATE users
                    SET is_locked = 1, locked_reason = 'account_expired', updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, user["id"]),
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

        if not user["is_verified"]:
            raise AuthenticationError("Account verification is incomplete.")

        # Successful login: clear lockout counters and issue signed session token
        db.execute(
            """
            UPDATE users
            SET failed_login_attempts = 0, locked_until = NULL, last_login_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, now_iso, user["id"]),
        )
        actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="LOGIN_SUCCESS",
            target_table="users",
            target_record_id=user["id"],
        )

    token, expires_at = create_session_token(
        user_id=int(user["id"]),
        role=str(user["role"]),
        admin_subrole=user["admin_subrole"],
        secret=settings.session_secret,
        expiry_minutes=settings.session_expiry_minutes,
    )
    return AuthSession(
        token=token,
        user_id=int(user["id"]),
        role=str(user["role"]),
        admin_subrole=user["admin_subrole"],
        preferred_language=str(user["preferred_language"]),
        must_change_password=bool(user["must_change_password"]),
        expires_at=expires_at,
    )


def change_password(
    session: AuthSession | None,
    current_password: str,
    new_password: str,
    *,
    database_url: str | None = None,
) -> AuthSession:
    """Change user password (required on doctor's first login with temp password)."""
    user = require_authenticated(
        session, allow_password_change_only=True, database_url=database_url
    )
    if not verify_password(current_password, user["password_hash"]):
        raise AuthenticationError("Current password is incorrect.")
    if current_password == new_password:
        raise ValueError("New password must be different from the current password.")

    ok, msg = validate_password_strength(new_password)
    if not ok:
        raise ValueError(msg)

    settings = get_settings()
    now_iso = to_iso(utc_now())
    if is_supabase_configured(settings) and user.get("supabase_uid") and settings.supabase_service_role_key:
        try:
            supabase_admin_update_password(
                supabase_uid=str(user["supabase_uid"]),
                new_password=new_password,
                settings=settings,
            )
        except SupabaseAuthError as exc:
            raise ValueError(str(exc)) from exc

    new_hash = hash_password(new_password)

    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE users
            SET password_hash = ?, must_change_password = 0, updated_at = ?
            WHERE id = ?
            """,
            (new_hash, now_iso, user["id"]),
        )
        actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="PASSWORD_CHANGED",
            target_table="users",
            target_record_id=user["id"],
        )

    assert session is not None
    return AuthSession(
        token=session.token,
        user_id=int(user["id"]),
        role=str(user["role"]),
        admin_subrole=user["admin_subrole"],
        preferred_language=str(user["preferred_language"]),
        must_change_password=False,
        expires_at=session.expires_at,
    )


def request_password_reset_otp(
    contact_target: str,
    *,
    email_sender: EmailSenderFn | None = None,
    whatsapp_sender: WhatsappSenderFn | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Send a 6-digit password reset OTP via Email or WhatsApp without leaking account existence."""
    target, channel = validate_and_normalize_contact(contact_target)
    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)

    with get_db(database_url or settings.database_url) as db:
        # Enforce cooldown & 15-minute rate limit even for unknown targets to prevent probing/spam
        if settings.otp_resend_cooldown_seconds > 0:
            cooldown_cutoff = to_iso(now - timedelta(seconds=settings.otp_resend_cooldown_seconds))
            latest = db.fetchone(
                """
                SELECT created_at FROM otp_verifications
                WHERE contact_target = ? AND purpose = 'password_reset' AND delivery_status != 'failed'
                ORDER BY id DESC
                LIMIT 1
                """,
                (target,),
            )
            if latest and latest["created_at"] > cooldown_cutoff:
                raise ValueError(
                    f"Please wait {settings.otp_resend_cooldown_seconds} seconds before requesting another OTP."
                )

        recent_cutoff = to_iso(now - timedelta(minutes=15))
        recent_row = db.fetchone(
            """
            SELECT COUNT(*) AS cnt FROM otp_verifications
            WHERE contact_target = ? AND created_at >= ?
            """,
            (target, recent_cutoff),
        )
        if recent_row and int(recent_row["cnt"]) >= settings.otp_rate_limit_count:
            raise ValueError("Too many OTP requests. Please wait a few minutes and try again.")

        user = db.fetchone(
            "SELECT id, role, is_active, is_locked, is_verified, expires_on FROM users WHERE email = ? OR phone = ?",
            (target, target),
        )

    is_eligible = False
    if user is not None and user["is_active"] and not user["is_locked"] and user["is_verified"]:
        if user["role"] == "patient":
            is_eligible = True
        elif user["role"] == "doctor":
            if not user["expires_on"] or from_iso(user["expires_on"]) > now:
                is_eligible = True

    generic_msg = (
        f"If an active account exists for this {('WhatsApp number' if channel == 'whatsapp' else 'email')}, "
        f"a password reset OTP has been sent (valid {settings.otp_expiry_minutes} minutes)."
    )

    if not is_eligible:
        # Anti-enumeration: return identical generic acceptance without sending external messages
        with get_db(database_url or settings.database_url) as db:
            log_audit_event(
                db,
                actor_user_id=None,
                actor_role="anonymous",
                action="PASSWORD_RESET_REQUEST_IGNORED",
                target_table="users",
                details={"channel": channel},
            )
        return {
            "sent": True,
            "channel": channel,
            "expires_minutes": settings.otp_expiry_minutes,
            "cooldown_seconds": settings.otp_resend_cooldown_seconds,
            "prototype_mode": False,
            "message": generic_msg,
        }

    otp_code = generate_otp_code()
    otp_digest = hash_otp(target, otp_code, settings.session_secret)
    expires_at = to_iso(now + timedelta(minutes=settings.otp_expiry_minutes))

    try:
        provider_name, delivery_status = deliver_otp(
            contact_target=target,
            channel=channel,
            otp_code=otp_code,
            expires_minutes=settings.otp_expiry_minutes,
            settings=settings,
            email_sender=email_sender,
            whatsapp_sender=whatsapp_sender,
        )
    except OtpDeliveryError:
        with get_db(database_url or settings.database_url) as db:
            db.execute(
                """
                INSERT INTO otp_verifications (
                    contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at
                )
                VALUES (?, ?, ?, 'password_reset', 'provider_error', 'failed', ?)
                """,
                (target, channel, otp_digest, expires_at),
            )
            log_audit_event(
                db,
                actor_user_id=user["id"],
                actor_role=str(user["role"]),
                action="PASSWORD_RESET_OTP_FAILED",
                target_table="otp_verifications",
                details={"channel": channel},
            )
            db.commit()
        raise

    with get_db(database_url or settings.database_url) as db:
        db.execute(
            """
            UPDATE otp_verifications
            SET invalidated_at = ?
            WHERE contact_target = ? AND purpose = 'password_reset'
              AND verified_at IS NULL AND invalidated_at IS NULL
            """,
            (now_iso, target),
        )
        db.execute(
            """
            INSERT INTO otp_verifications (
                contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at
            )
            VALUES (?, ?, ?, 'password_reset', ?, ?, ?)
            """,
            (target, channel, otp_digest, provider_name, delivery_status, expires_at),
        )
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=str(user["role"]),
            action="PASSWORD_RESET_OTP_SENT",
            target_table="otp_verifications",
            details={"channel": channel, "provider": provider_name},
        )

    is_prototype = bool(
        settings.app_env == "development" and settings.dev_mode and delivery_status == "dev_only"
    )
    response: dict[str, Any] = {
        "sent": True,
        "channel": channel,
        "expires_minutes": settings.otp_expiry_minutes,
        "cooldown_seconds": settings.otp_resend_cooldown_seconds,
        "prototype_mode": is_prototype,
        "message": (
            f"Local Prototype Mode: simulated reset OTP (valid {settings.otp_expiry_minutes} minutes)."
            if is_prototype
            else generic_msg
        ),
    }
    if is_prototype:
        response["prototype_otp"] = otp_code
    return response


def reset_password_with_otp(
    contact_target: str,
    otp_code: str,
    new_password: str,
    *,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Reset a user's forgotten password after validating a single-use password_reset OTP."""
    # Validate password strength before consuming any OTP so a weak typo doesn't burn the code
    ok, msg = validate_password_strength(new_password)
    if not ok:
        raise ValueError(msg)

    try:
        target, _ = validate_and_normalize_contact(contact_target)
    except ValueError as exc:
        raise AuthenticationError("Invalid or expired verification code.") from exc

    cleaned_otp = (otp_code or "").strip()
    if not cleaned_otp or not cleaned_otp.isdigit() or len(cleaned_otp) != 6:
        raise AuthenticationError("Invalid or expired verification code.")

    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)

    with get_db(database_url or settings.database_url) as db:
        row = db.fetchone(
            """
            SELECT * FROM otp_verifications
            WHERE contact_target = ? AND purpose = 'password_reset'
              AND verified_at IS NULL AND invalidated_at IS NULL
              AND delivery_status != 'failed'
            ORDER BY id DESC
            LIMIT 1
            """,
            (target,),
        )
        if row is None:
            raise AuthenticationError("Invalid or expired verification code.")

        if int(row["attempts"]) >= settings.otp_max_attempts:
            raise AuthenticationError("Too many incorrect OTP attempts. Please request a new code.")

        if from_iso(row["expires_at"]) <= now:
            raise AuthenticationError("Verification code has expired. Please request a new code.")

        if not verify_otp_hash(target, cleaned_otp, row["otp_hash"], settings.session_secret):
            db.execute(
                "UPDATE otp_verifications SET attempts = attempts + 1 WHERE id = ?",
                (row["id"],),
            )
            db.commit()
            raise AuthenticationError("Invalid or expired verification code.")

        user = db.fetchone(
            "SELECT * FROM users WHERE email = ? OR phone = ?",
            (target, target),
        )
        if user is None or not user["is_active"] or user["is_locked"]:
            raise AuthenticationError("Unable to reset password for this account.")
        if user["role"] == "doctor" and user["expires_on"] and from_iso(user["expires_on"]) <= now:
            raise AuthenticationError("Doctor account validity has expired. Contact Verification Admin.")
        if user["role"] not in {"patient", "doctor"}:
            raise AuthenticationError("Self-service reset is unavailable for this role.")

        if verify_password(new_password, user["password_hash"]):
            raise ValueError("New password must be different from your current password.")

        if is_supabase_configured(settings) and user.get("supabase_uid") and settings.supabase_service_role_key:
            try:
                supabase_admin_update_password(
                    supabase_uid=str(user["supabase_uid"]),
                    new_password=new_password,
                    settings=settings,
                )
            except SupabaseAuthError as exc:
                raise ValueError(str(exc)) from exc

        new_hash = hash_password(new_password)
        db.execute(
            """
            UPDATE users
            SET password_hash = ?,
                failed_login_attempts = 0,
                locked_until = NULL,
                must_change_password = 0,
                updated_at = ?
            WHERE id = ?
            """,
            (new_hash, now_iso, user["id"]),
        )
        # Consume the reset OTP immediately so it can never be replayed
        db.execute("DELETE FROM otp_verifications WHERE id = ?", (row["id"],))
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=str(user["role"]),
            action="PASSWORD_RESET_COMPLETED",
            target_table="users",
            target_record_id=user["id"],
        )

    return {"reset": True, "message": "Password reset successful. You can now sign in with your new password."}


def authenticate_supabase_token(
    access_token: str,
    *,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Exchange a verified Supabase JWT (e.g. from Google OAuth) for an app AuthSession.

    Roles, doctor expiry, lockouts, and patient screening consent remain strictly enforced
    by the local RBAC database.
    """
    settings = get_settings()
    if not is_supabase_configured(settings):
        raise AuthenticationError("Supabase authentication is not configured.")

    try:
        sb_user = supabase_verify_access_token(access_token, settings)
    except SupabaseAuthError as exc:
        raise AuthenticationError(str(exc)) from exc

    sb_uid = str(sb_user["id"])
    sb_email = _normalize_contact(sb_user.get("email"))
    sb_phone = (sb_user.get("phone") or "").strip() or None
    meta = sb_user.get("user_metadata") if isinstance(sb_user.get("user_metadata"), dict) else {}
    sb_name = str(meta.get("full_name") or meta.get("name") or (sb_email or "Patient")).strip()

    now = utc_now()
    now_iso = to_iso(now)

    with get_db(database_url or settings.database_url) as db:
        user = db.fetchone(
            """
            SELECT * FROM users
            WHERE supabase_uid = ?
               OR (? IS NOT NULL AND email = ?)
               OR (? IS NOT NULL AND phone = ?)
            LIMIT 1
            """,
            (sb_uid, sb_email, sb_email, sb_phone, sb_phone),
        )
        if user is None:
            return {
                "status": "needs_consent",
                "email": sb_email,
                "phone": sb_phone,
                "full_name": sb_name,
            }

        if not user["is_active"]:
            raise AuthenticationError("Invalid credentials.")
        if user["locked_until"] and from_iso(user["locked_until"]) > now:
            raise AuthenticationError(
                "Account temporarily locked after too many failed attempts. Try again later."
            )
        if user["role"] == "doctor" and user["expires_on"] and from_iso(user["expires_on"]) <= now:
            raise AuthenticationError(
                "Doctor account validity (6 months) has expired. Please renew in person with Verification Admin."
            )
        if user["is_locked"]:
            raise AuthenticationError("Account is locked. Please contact an administrator.")

        db.execute(
            """
            UPDATE users
            SET supabase_uid = COALESCE(supabase_uid, ?),
                failed_login_attempts = 0,
                locked_until = NULL,
                last_login_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (sb_uid, now_iso, now_iso, user["id"]),
        )
        actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]
        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="LOGIN_SUCCESS_SUPABASE",
            target_table="users",
            target_record_id=user["id"],
        )

    token, expires_at = create_session_token(
        user_id=int(user["id"]),
        role=str(user["role"]),
        admin_subrole=user["admin_subrole"],
        secret=settings.session_secret,
        expiry_minutes=settings.session_expiry_minutes,
    )
    session = AuthSession(
        token=token,
        user_id=int(user["id"]),
        role=str(user["role"]),
        admin_subrole=user["admin_subrole"],
        preferred_language=str(user["preferred_language"]),
        must_change_password=bool(user["must_change_password"]),
        expires_at=expires_at,
    )
    return {"status": "authenticated", "session": session}


def complete_supabase_oauth_registration(
    access_token: str,
    *,
    full_name: str,
    consent_screening: bool,
    consent_training_images: bool = False,
    age: int | None = None,
    sex: str | None = None,
    village_or_city: str | None = None,
    preferred_language: str = "en",
    database_url: str | None = None,
) -> AuthSession:
    """Create a consented patient profile for a newly authenticated Supabase OAuth user."""
    if not consent_screening:
        raise ValueError("Explicit consent for screening is required to register.")
    if preferred_language not in VALID_LANGUAGES:
        preferred_language = "en"

    settings = get_settings()
    if not is_supabase_configured(settings):
        raise AuthenticationError("Supabase authentication is not configured.")

    try:
        sb_user = supabase_verify_access_token(access_token, settings)
    except SupabaseAuthError as exc:
        raise AuthenticationError(str(exc)) from exc

    sb_uid = str(sb_user["id"])
    sb_email = _normalize_contact(sb_user.get("email"))
    sb_phone = (sb_user.get("phone") or "").strip() or None
    if not sb_email and not sb_phone:
        raise ValueError("Verified email or phone is required from Supabase account.")

    clean_name = (full_name or "").strip()
    if not clean_name:
        meta = sb_user.get("user_metadata") if isinstance(sb_user.get("user_metadata"), dict) else {}
        clean_name = str(meta.get("full_name") or meta.get("name") or (sb_email or "Patient")).strip()

    now = utc_now()
    now_iso = to_iso(now)
    # Random unusable local hash because login relies on verified Supabase identity
    sentinel_hash = hash_password(f"Sb!{secrets.token_urlsafe(24)}9a")

    with get_db(database_url or settings.database_url) as db:
        existing = db.fetchone(
            "SELECT id FROM users WHERE supabase_uid = ? OR (? IS NOT NULL AND email = ?) LIMIT 1",
            (sb_uid, sb_email, sb_email),
        )
        if existing is not None:
            raise ValueError("An account with this Supabase identity already exists. Please sign in.")

        cur = db.execute(
            """
            INSERT INTO users (
                email, phone, full_name, password_hash, role, admin_subrole,
                is_verified, is_active, preferred_language, supabase_uid, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'patient', NULL, 1, 1, ?, ?, ?, ?)
            """,
            (sb_email, sb_phone, clean_name, sentinel_hash, preferred_language, sb_uid, now_iso, now_iso),
        )
        user_id = int(cur.lastrowid)
        patient_code = f"PT-{now.year}-{secrets.token_hex(3).upper()}"
        p_cur = db.execute(
            """
            INSERT INTO patients (
                user_id, patient_code, age, sex, village_or_city,
                consent_screening, consent_screening_at,
                consent_training_images, consent_training_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                patient_code,
                age,
                sex,
                village_or_city,
                now_iso,
                1 if consent_training_images else 0,
                now_iso if consent_training_images else None,
                now_iso,
                now_iso,
            ),
        )
        patient_id = int(p_cur.lastrowid)
        log_audit_event(
            db,
            actor_user_id=user_id,
            actor_role="patient",
            action="PATIENT_REGISTERED_SUPABASE",
            target_table="patients",
            target_record_id=patient_id,
            details={"consent_training_images": bool(consent_training_images)},
        )

    token, expires_at = create_session_token(
        user_id=user_id,
        role="patient",
        admin_subrole=None,
        secret=settings.session_secret,
        expiry_minutes=settings.session_expiry_minutes,
    )
    return AuthSession(
        token=token,
        user_id=user_id,
        role="patient",
        admin_subrole=None,
        preferred_language=preferred_language,
        must_change_password=False,
        expires_at=expires_at,
    )
