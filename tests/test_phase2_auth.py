"""Phase 2 tests: OTP signup, doctor provisioning, forced password change, 6-month expiry, RBAC."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from src.auth.permissions import (
    AuthenticationError,
    AuthorizationError,
    require_authenticated,
    require_patient_access,
    require_report_access,
)
from src.auth.security import to_iso, utc_now
from src.auth.service import (
    assign_doctor_to_patient,
    authenticate_user,
    bootstrap_admin,
    change_password,
    create_doctor_account,
    lock_expired_doctors,
    register_patient,
    renew_doctor_account,
    request_patient_otp,
    verify_patient_otp,
)
from src.db.connection import get_db
from src.db.init_db import init_database


@pytest.fixture()
def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'phase2_test.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SESSION_SECRET", "test-only-super-secret-key-for-phase2-checks")
    monkeypatch.setenv("DEV_MODE", "true")
    monkeypatch.setenv("MAX_LOGIN_ATTEMPTS", "3")
    monkeypatch.setenv("OTP_MAX_ATTEMPTS", "2")
    init_database(url)
    return url


def _register_verified_patient(db_url: str, email: str, full_name: str) -> dict:
    captured: list[str] = []
    otp_info = request_patient_otp(
        email,
        email_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    assert otp_info["sent"] is True
    assert "dev_otp" not in otp_info
    assert verify_patient_otp(email, captured[-1], database_url=db_url)
    return register_patient(
        email=email,
        full_name=full_name,
        password="PatientPass123",
        consent_screening=True,
        consent_training_images=False,
        database_url=db_url,
    )


def test_patient_otp_signup_consent_and_wrong_otp_limit(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")
    # Cannot register without OTP verification
    with pytest.raises(AuthenticationError):
        register_patient(
            email="nootp@bitm.edu",
            full_name="No OTP",
            password="PatientPass123",
            consent_screening=True,
            database_url=db_url,
        )

    # Wrong OTP hits attempt limit
    captured: list[str] = []
    otp_info = request_patient_otp(
        "patient1@bitm.edu",
        email_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    assert otp_info["sent"] is True
    assert "dev_otp" not in otp_info
    wrong_code = "000000" if captured[-1] != "000000" else "111111"
    with pytest.raises(AuthenticationError):
        verify_patient_otp("patient1@bitm.edu", wrong_code, database_url=db_url)
    with pytest.raises(AuthenticationError):
        verify_patient_otp("patient1@bitm.edu", wrong_code, database_url=db_url)
    # 3rd try blocked even with real OTP because OTP_MAX_ATTEMPTS=2
    with pytest.raises(AuthenticationError, match="Too many"):
        verify_patient_otp("patient1@bitm.edu", captured[-1], database_url=db_url)

    # Fresh OTP succeeds; registration still requires explicit screening consent
    fresh_codes: list[str] = []
    fresh = request_patient_otp(
        "patient1@bitm.edu",
        email_sender=lambda _to, code, _ttl: fresh_codes.append(code),
        database_url=db_url,
    )
    assert fresh["sent"] is True
    assert verify_patient_otp("patient1@bitm.edu", fresh_codes[-1], database_url=db_url)
    with pytest.raises(ValueError, match="consent"):
        register_patient(
            email="patient1@bitm.edu",
            full_name="Asha Rao",
            password="PatientPass123",
            consent_screening=False,
            database_url=db_url,
        )

    created = register_patient(
        email="patient1@bitm.edu",
        full_name="Asha Rao",
        password="PatientPass123",
        consent_screening=True,
        consent_training_images=True,
        database_url=db_url,
    )
    assert created["patient_code"].startswith("PT-")

    session = authenticate_user("patient1@bitm.edu", "PatientPass123", database_url=db_url)
    assert session.role == "patient"
    assert session.must_change_password is False


def test_doctor_provisioning_forced_password_change_and_subroles(db_url: str) -> None:
    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verification Officer",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    bootstrap_admin(
        email="sysadmin@bitm.edu",
        full_name="System Officer",
        password="AdminPass123",
        admin_subrole="system_admin",
        database_url=db_url,
    )

    verif_session = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)
    sys_session = authenticate_user("sysadmin@bitm.edu", "AdminPass123", database_url=db_url)

    # system_admin must NOT be allowed to create doctor accounts
    with pytest.raises(AuthorizationError):
        create_doctor_account(
            sys_session,
            full_name="Dr. Blocked",
            council_reg_number="KMC-99999",
            email="blocked@hospital.org",
            database_url=db_url,
        )

    # verification_admin creates doctor with one-time temporary password
    doc_info = create_doctor_account(
        verif_session,
        full_name="Dr. Kavita Kulkarni",
        council_reg_number="KMC-45210",
        email="kavita@hospital.org",
        database_url=db_url,
    )
    temp_pw = doc_info["temporary_password"]

    doc_session = authenticate_user("kavita@hospital.org", temp_pw, database_url=db_url)
    assert doc_session.must_change_password is True

    # Forced password change blocks access until updated
    with pytest.raises(AuthorizationError, match="change your temporary password"):
        require_authenticated(doc_session, database_url=db_url)

    updated_session = change_password(
        doc_session, temp_pw, "DoctorNewPass123", database_url=db_url
    )
    assert updated_session.must_change_password is False
    user = require_authenticated(updated_session, database_url=db_url)
    assert user["council_reg_number"] == "KMC-45210"


def test_doctor_six_month_expiry_autolock_and_renewal(db_url: str) -> None:
    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verification Officer",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    verif_session = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)

    doc_info = create_doctor_account(
        verif_session,
        full_name="Dr. Ravi Patil",
        council_reg_number="KMC-77889",
        email="ravi@hospital.org",
        database_url=db_url,
    )
    doc_session = authenticate_user(
        "ravi@hospital.org", doc_info["temporary_password"], database_url=db_url
    )
    doc_session = change_password(
        doc_session, doc_info["temporary_password"], "RaviStrongPass123", database_url=db_url
    )

    # Simulate 6 months having elapsed by moving expires_on into the past
    past_iso = to_iso(utc_now() - timedelta(days=1))
    with get_db(db_url) as db:
        db.execute(
            "UPDATE users SET expires_on = ? WHERE id = ?",
            (past_iso, doc_info["doctor_user_id"]),
        )

    # Daily cleanup / expiry job auto-locks the doctor account (does NOT delete it)
    locked = lock_expired_doctors(database_url=db_url)
    assert locked == 1

    # Expired doctor cannot use existing session or log in
    with pytest.raises(AuthenticationError, match="expired"):
        require_authenticated(doc_session, database_url=db_url)
    with pytest.raises(AuthenticationError, match="expired"):
        authenticate_user("ravi@hospital.org", "RaviStrongPass123", database_url=db_url)

    # Verification admin renews doctor in person -> unlocked & valid for another 6 months
    renew_doctor_account(verif_session, doc_info["doctor_user_id"], database_url=db_url)
    renewed_session = authenticate_user("ravi@hospital.org", "RaviStrongPass123", database_url=db_url)
    assert require_authenticated(renewed_session, database_url=db_url)["is_locked"] == 0


def test_ownership_assignment_and_admin_image_privacy(db_url: str) -> None:
    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verification Officer",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    verif_session = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)

    p1 = _register_verified_patient(db_url, "p1@bitm.edu", "Patient One")
    p2 = _register_verified_patient(db_url, "p2@bitm.edu", "Patient Two")

    p1_session = authenticate_user("p1@bitm.edu", "PatientPass123", database_url=db_url)
    p2_session = authenticate_user("p2@bitm.edu", "PatientPass123", database_url=db_url)

    doc_info = create_doctor_account(
        verif_session,
        full_name="Dr. Meera",
        council_reg_number="KMC-11223",
        email="meera@hospital.org",
        database_url=db_url,
    )
    doc_session = authenticate_user(
        "meera@hospital.org", doc_info["temporary_password"], database_url=db_url
    )
    doc_session = change_password(
        doc_session, doc_info["temporary_password"], "MeeraPass123", database_url=db_url
    )

    # Assign ONLY patient 1 to Dr. Meera
    assign_doctor_to_patient(
        verif_session,
        doctor_user_id=doc_info["doctor_user_id"],
        patient_id=p1["patient_id"],
        database_url=db_url,
    )

    # Create a dummy report for patient 2
    with get_db(db_url) as db:
        cur = db.execute(
            """
            INSERT INTO reports (
                patient_id, uploaded_by_user_id, body_part, model_name, threshold_used,
                prediction_label, deficiency_probability, confidence_score,
                blur_score, quality_passed, image_uuid,
                encrypted_image_path, encrypted_thumbnail_path
            )
            VALUES (?, ?, 'eyelid', 'mobilenetv2_eyelid_v1', 0.5, 'normal', 0.2, 0.8, 45.0, 1, 'uuid-123', 'enc/1.bin', 'enc/1t.bin')
            """,
            (p2["patient_id"], p2["user_id"]),
        )
        p2_report_id = int(cur.lastrowid)

    # Patient 1 CANNOT open Patient 2's report or profile
    with pytest.raises(AuthorizationError):
        require_report_access(p1_session, p2_report_id, database_url=db_url)

    # Patient 2 CAN open their own report
    _, rep = require_report_access(p2_session, p2_report_id, database_url=db_url)
    assert rep["id"] == p2_report_id

    # Doctor CAN view assigned Patient 1, CANNOT view unassigned Patient 2
    _, pat1 = require_patient_access(doc_session, p1["patient_id"], database_url=db_url)
    assert pat1["id"] == p1["patient_id"]
    with pytest.raises(AuthorizationError):
        require_report_access(doc_session, p2_report_id, database_url=db_url)

    # Admin CANNOT browse patient medical reports by default
    with pytest.raises(AuthorizationError):
        require_report_access(verif_session, p2_report_id, database_url=db_url)

    # Denied attempts must be recorded in audit_log
    with get_db(db_url) as db:
        denials = db.fetchall(
            "SELECT * FROM audit_log WHERE action = 'UNAUTHORIZED_ACCESS_DENIED'"
        )
    assert len(denials) >= 3


def test_login_lockout_after_failed_attempts(db_url: str) -> None:
    _register_verified_patient(db_url, "lockme@bitm.edu", "Lock Test")

    # MAX_LOGIN_ATTEMPTS=3 in fixture
    for _ in range(2):
        with pytest.raises(AuthenticationError, match="Invalid credentials"):
            authenticate_user("lockme@bitm.edu", "WrongPassword1", database_url=db_url)

    with pytest.raises(AuthenticationError, match="temporarily locked"):
        authenticate_user("lockme@bitm.edu", "WrongPassword1", database_url=db_url)

    # Even the correct password is rejected while locked
    with pytest.raises(AuthenticationError, match="temporarily locked"):
        authenticate_user("lockme@bitm.edu", "PatientPass123", database_url=db_url)
