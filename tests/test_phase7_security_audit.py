"""Phase 7 security regression tests covering audit findings."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from src.auth.permissions import AuthenticationError, AuthorizationError
from src.auth.security import to_iso, utc_now, validate_password_strength
from src.auth.service import (
    authenticate_user,
    bootstrap_admin,
    create_doctor_account,
    register_patient,
    request_patient_otp,
    verify_patient_otp,
)
from src.config import get_settings
from src.db.connection import get_db
from src.db.init_db import init_database
from src.ml.demo_data import DEMO_WARNING_LABEL, generate_synthetic_dataset
from src.ml.split_data import split_dataset_by_person
from src.services.lifecycle import close_case
from src.services.screening import run_screening_and_save
from src.services.storage import read_decrypted_bytes, save_encrypted_bytes
from setup_db import setup_database_and_admins


@pytest.fixture()
def sec_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'sec_audit.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("SESSION_SECRET", "phase7-audit-secret-key-0123456789")
    monkeypatch.setenv("DEV_MODE", "true")
    init_database(url)
    return url


def test_production_mode_requires_explicit_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEV_MODE", "false")
    monkeypatch.setenv("SESSION_SECRET", "replace-with-long-random-session-secret")
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        get_settings()

    monkeypatch.setenv("SESSION_SECRET", "real-production-session-secret-0123456789")
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", "replace-with-fernet-key")
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(tmp_path / "vault"))
    with pytest.raises(RuntimeError, match="FILE_ENCRYPTION_KEY"):
        save_encrypted_bytes(b"test", subdir="images", file_uuid="abc")


def test_wrong_password_on_expired_doctor_does_not_leak_status(sec_db: str) -> None:
    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verif",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=sec_db,
    )
    verif_s = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=sec_db)
    doc = create_doctor_account(
        verif_s,
        full_name="Dr. Expiry",
        council_reg_number="KMC-00011",
        email="docexp@hospital.org",
        database_url=sec_db,
    )
    with get_db(sec_db) as db:
        db.execute(
            "UPDATE users SET expires_on = ? WHERE id = ?",
            (to_iso(utc_now() - timedelta(days=2)), doc["doctor_user_id"]),
        )

    # Wrong password must return generic error (not "expired")
    with pytest.raises(AuthenticationError, match="^Invalid credentials\\.$"):
        authenticate_user("docexp@hospital.org", "WrongPassword123", database_url=sec_db)


def test_otp_consumed_and_rate_limited(sec_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")
    email = "otpuser@bitm.edu"
    captured: list[str] = []
    otp = request_patient_otp(
        email,
        email_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=sec_db,
    )
    assert otp["sent"] is True
    assert "dev_otp" not in otp
    verify_patient_otp(email, captured[-1], database_url=sec_db)
    register_patient(
        email=email,
        full_name="OTP User",
        password="PatientPass123",
        consent_screening=True,
        database_url=sec_db,
    )
    # Verified OTP row should be deleted after consumption
    with get_db(sec_db) as db:
        leftover = db.fetchall("SELECT * FROM otp_verifications WHERE contact_target = ?", (email,))
    assert leftover == []

    # Rate limit: 5 requests ok in 15 min, 6th blocked
    target = "flood@bitm.edu"
    for _ in range(5):
        request_patient_otp(
            target,
            email_sender=lambda _to, _code, _ttl: None,
            database_url=sec_db,
        )
    with pytest.raises(ValueError, match="Too many OTP requests"):
        request_patient_otp(
            target,
            email_sender=lambda _to, _code, _ttl: None,
            database_url=sec_db,
        )


def test_path_traversal_blocked_in_private_storage(sec_db: str) -> None:
    with pytest.raises(ValueError, match="outside private_storage"):
        read_decrypted_bytes("../../etc/passwd")


def test_bcrypt_72_byte_limit_enforced_and_verif_admin_blocked_from_close_case(sec_db: str) -> None:
    ok, _ = validate_password_strength("Aa1" + "x" * 75)
    assert ok is False

    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verif",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=sec_db,
    )
    verif_s = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=sec_db)
    with pytest.raises(AuthorizationError):
        close_case(verif_s, 1, database_url=sec_db)
    with get_db(sec_db) as db:
        misleading = db.fetchall("SELECT * FROM audit_log WHERE action = 'ADMIN_ASSIGNED_PATIENT_ACCESS'")
    assert misleading == []


def test_setup_db_and_synthetic_demo_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'setup_demo.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("SESSION_SECRET", "phase7-demo-secret-key-0123456789")
    monkeypatch.setenv("DEV_MODE", "true")

    created = setup_database_and_admins(
        verif_email="v@bitm.edu",
        verif_password="VerifPass123",
        sys_email="s@bitm.edu",
        sys_password="SysPass123",
        database_url=db_url,
    )
    assert created["verification_admin_id"] is not None
    assert created["system_admin_id"] is not None

    # Generate synthetic dataset & verify person-disjoint split
    csv_path = generate_synthetic_dataset(tmp_path / "synth", num_persons=10, images_per_person=2)
    split_summary = split_dataset_by_person(csv_path, tmp_path / "splits", body_part="eyelid")
    assert split_summary["train_persons"] + split_summary["val_persons"] + split_summary["test_persons"] == 10

    # Patient can run explicit DEMO ONLY screening without polluting anonymised_stats
    demo_codes: list[str] = []
    request_patient_otp(
        "demo_pat@bitm.edu",
        email_sender=lambda _to, code, _ttl: demo_codes.append(code),
        database_url=db_url,
    )
    verify_patient_otp("demo_pat@bitm.edu", demo_codes[-1], database_url=db_url)
    pat = register_patient(
        email="demo_pat@bitm.edu",
        full_name="Demo Patient",
        password="PatientPass123",
        consent_screening=True,
        database_url=db_url,
    )
    pat_s = authenticate_user("demo_pat@bitm.edu", "PatientPass123", database_url=db_url)
    first_img = next((tmp_path / "synth" / "images").glob("*.png")).read_bytes()

    res = run_screening_and_save(
        pat_s,
        patient_id=pat["patient_id"],
        raw_image_bytes=first_img,
        original_filename="demo.png",
        demo_mode=True,
        models_dir=tmp_path / "empty_models",
        database_url=db_url,
    )
    assert res["is_demo"] is True
    assert res["demo_banner"] == DEMO_WARNING_LABEL
    assert res["model_name"] == "DEMO_ONLY_SYNTHETIC"

    with get_db(db_url) as db:
        stats = db.fetchall("SELECT * FROM anonymised_stats")
    assert stats == []
