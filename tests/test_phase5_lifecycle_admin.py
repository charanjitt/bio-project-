"""Phase 5 tests: admin sub-roles, 6-month review, audit log, retention notices, hard-deletion."""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
from cryptography.fernet import Fernet
from PIL import Image

from src.auth.permissions import AuthorizationError
from src.auth.security import to_iso, utc_now
from src.auth.service import (
    assign_doctor_to_patient,
    authenticate_user,
    bootstrap_admin,
    change_password,
    create_doctor_account,
    register_patient,
    request_patient_otp,
    verify_patient_otp,
)
from src.db.connection import get_db
from src.db.init_db import init_database
from src.ml.train import build_mobilenetv2_model
from src.services.admin import (
    add_doctor_note,
    get_audit_logs,
    get_six_month_review_summary,
    list_case_lifecycle_summary,
    record_admin_review,
)
from src.services.lifecycle import close_case, request_early_deletion, run_daily_cleanup
from src.services.screening import run_screening_and_save


def _sharp_jpeg() -> bytes:
    arr = np.random.default_rng(99).integers(40, 215, size=(128, 128, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def phase5_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path | str]:
    db_url = f"sqlite:///{tmp_path / 'phase5.db'}"
    storage_dir = tmp_path / "private_storage"
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SESSION_SECRET", "phase5-test-secret-key-0123456789")
    monkeypatch.setenv("RETENTION_DAYS", "180")
    monkeypatch.setenv("RETENTION_NOTICE_DAYS", "30")
    monkeypatch.setenv("DEV_MODE", "true")
    init_database(db_url)

    model, _ = build_mobilenetv2_model(weights=None, dropout_rate=0.3)
    model.save(models_dir / "eyelid_mobilenetv2.keras")

    return {"db_url": db_url, "storage_dir": storage_dir, "models_dir": models_dir}


def _make_patient(db_url: str, email: str, name: str) -> dict:
    captured: list[str] = []
    request_patient_otp(
        email,
        email_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    verify_patient_otp(email, captured[-1], database_url=db_url)
    return register_patient(
        email=email,
        full_name=name,
        password="PatientPass123",
        consent_screening=True,
        database_url=db_url,
    )


def test_case_closure_30day_notice_and_hard_deletion_keeps_stats(phase5_env: dict) -> None:
    db_url = str(phase5_env["db_url"])
    storage_dir = Path(phase5_env["storage_dir"])
    models_dir = Path(phase5_env["models_dir"])

    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verif Admin",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    bootstrap_admin(
        email="sys@bitm.edu",
        full_name="Sys Admin",
        password="AdminPass123",
        admin_subrole="system_admin",
        database_url=db_url,
    )
    verif_s = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)
    sys_s = authenticate_user("sys@bitm.edu", "AdminPass123", database_url=db_url)

    pat = _make_patient(db_url, "pat@bitm.edu", "Ramesh Kumar")
    pat_s = authenticate_user("pat@bitm.edu", "PatientPass123", database_url=db_url)

    doc = create_doctor_account(
        verif_s,
        full_name="Dr. Suma",
        council_reg_number="KMC-88112",
        email="suma@hospital.org",
        database_url=db_url,
    )
    doc_s = authenticate_user("suma@hospital.org", doc["temporary_password"], database_url=db_url)
    doc_s = change_password(doc_s, doc["temporary_password"], "SumaPass123", database_url=db_url)
    assign_doctor_to_patient(
        verif_s, doctor_user_id=doc["doctor_user_id"], patient_id=pat["patient_id"], database_url=db_url
    )

    rep = run_screening_and_save(
        pat_s,
        patient_id=pat["patient_id"],
        raw_image_bytes=_sharp_jpeg(),
        original_filename="eye.jpg",
        body_part="eyelid",
        models_dir=models_dir,
        database_url=db_url,
    )
    report_id = rep["report_id"]
    add_doctor_note(doc_s, report_id, "Advise CBC hemoglobin check.", database_url=db_url)

    # Confirm 3 encrypted files exist on disk
    assert len(list((storage_dir / "images").glob("*.enc"))) == 1
    assert len(list((storage_dir / "thumbnails").glob("*.enc"))) == 1
    assert len(list((storage_dir / "gradcam").glob("*.enc"))) == 1

    # Doctor closes case -> delete_after = closed_on + 180 days
    closed = close_case(doc_s, report_id, database_url=db_url)
    assert closed["case_status"] == "closed"

    # Insert a chat log for this user to verify retention sync
    with get_db(db_url) as db:
        db.execute(
            """
            INSERT INTO chat_logs (user_id, session_id, language, role, interaction_mode, message_text, delete_after)
            VALUES (?, 's1', 'en', 'user', 'guided', 'How to upload?', ?)
            """,
            (pat["user_id"], closed["delete_after"]),
        )

    # Move delete_after to 15 days from now -> within 30-day notice window
    in_15d = to_iso(utc_now() + timedelta(days=15))
    with get_db(db_url) as db:
        db.execute("UPDATE reports SET delete_after = ? WHERE id = ?", (in_15d, report_id))

    step1 = run_daily_cleanup(database_url=db_url)
    assert step1["notices_sent"] == 1
    assert step1["reports_deleted"] == 0

    with get_db(db_url) as db:
        row = db.fetchone("SELECT case_status, deletion_notice_sent FROM reports WHERE id = ?", (report_id,))
    assert row["case_status"] == "pending_deletion"
    assert row["deletion_notice_sent"] == 1

    # Move delete_after and chat_logs.delete_after into the past -> hard-delete!
    past = to_iso(utc_now() - timedelta(days=1))
    with get_db(db_url) as db:
        db.execute("UPDATE reports SET delete_after = ? WHERE id = ?", (past, report_id))
        db.execute("UPDATE chat_logs SET delete_after = ? WHERE user_id = ?", (past, pat["user_id"]))

    step2 = run_daily_cleanup(database_url=db_url)
    assert step2["reports_deleted"] == 1
    assert step2["chat_logs_deleted"] == 1

    # DB rows AND all 3 encrypted files must be gone
    assert list((storage_dir / "images").glob("*.enc")) == []
    assert list((storage_dir / "thumbnails").glob("*.enc")) == []
    assert list((storage_dir / "gradcam").glob("*.enc")) == []

    with get_db(db_url) as db:
        assert db.fetchone("SELECT id FROM reports WHERE id = ?", (report_id,)) is None
        assert db.fetchall("SELECT id FROM chat_logs WHERE user_id = ?", (pat["user_id"],)) == []
        stats = db.fetchone("SELECT * FROM anonymised_stats WHERE body_part = 'eyelid'")
        audit = db.fetchone(
            "SELECT * FROM audit_log WHERE action = 'DATA_HARD_DELETED' AND target_record_id = ?",
            (report_id,),
        )

    # Anonymised stats and ID-only audit log survive
    assert stats["total_screenings"] == 1
    assert audit is not None
    assert "Ramesh" not in str(audit)


def test_early_deletion_request_and_admin_review_subroles(phase5_env: dict) -> None:
    db_url = str(phase5_env["db_url"])
    models_dir = Path(phase5_env["models_dir"])

    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verif Admin",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    bootstrap_admin(
        email="sys@bitm.edu",
        full_name="Sys Admin",
        password="AdminPass123",
        admin_subrole="system_admin",
        database_url=db_url,
    )
    verif_s = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)
    sys_s = authenticate_user("sys@bitm.edu", "AdminPass123", database_url=db_url)

    # Sub-role isolation: verification_admin cannot open system_admin lifecycle list
    with pytest.raises(AuthorizationError):
        list_case_lifecycle_summary(verif_s, database_url=db_url)

    # Patient creates a report and requests early deletion
    pat = _make_patient(db_url, "early@bitm.edu", "Early Delete User")
    pat_s = authenticate_user("early@bitm.edu", "PatientPass123", database_url=db_url)
    run_screening_and_save(
        pat_s,
        patient_id=pat["patient_id"],
        raw_image_bytes=_sharp_jpeg(),
        original_filename="eye.jpg",
        body_part="eyelid",
        models_dir=models_dir,
        database_url=db_url,
    )

    request_early_deletion(pat_s, database_url=db_url)
    summary_before = get_six_month_review_summary(sys_s, database_url=db_url)
    assert summary_before["cases_due_deletion_count"] >= 1

    review_id = record_admin_review(sys_s, notes="Verified retention queue", database_url=db_url)
    assert review_id > 0

    cleanup = run_daily_cleanup(database_url=db_url)
    assert cleanup["patients_deleted"] == 1
    assert cleanup["reports_deleted"] == 1

    logs = get_audit_logs(sys_s, action_filter="PATIENT_ACCOUNT_HARD_DELETED", database_url=db_url)
    assert len(logs) == 1
    assert logs[0]["target_record_id"] == pat["patient_id"]
