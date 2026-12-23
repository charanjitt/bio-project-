"""Phase 4 tests: validated upload, encrypted storage, MobileNetV2 prediction, report persistence."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from cryptography.fernet import Fernet
from PIL import Image

from src.auth.permissions import AuthorizationError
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
from src.ml.config import SCREENING_DISCLAIMER
from src.ml.image_validation import ImageValidationError
from src.ml.train import build_mobilenetv2_model
from src.services.screening import (
    ModelNotAvailableError,
    get_decrypted_report,
    list_patient_reports,
    run_screening_and_save,
)


def _sharp_jpeg_bytes() -> bytes:
    rng = np.random.default_rng(123)
    arr = rng.integers(40, 215, size=(128, 128, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG")
    return buf.getvalue()


def _flat_jpeg_bytes() -> bytes:
    arr = np.full((128, 128, 3), 128, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def phase4_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path | str]:
    db_url = f"sqlite:///{tmp_path / 'phase4.db'}"
    storage_dir = tmp_path / "private_storage"
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SESSION_SECRET", "phase4-test-secret-key-0123456789")
    monkeypatch.setenv("DEV_MODE", "true")
    init_database(db_url)
    return {"db_url": db_url, "storage_dir": storage_dir, "models_dir": models_dir}


def _create_patient(db_url: str, email: str, name: str) -> dict:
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


def test_missing_model_never_invents_predictions(phase4_env: dict) -> None:
    db_url = str(phase4_env["db_url"])
    models_dir = Path(phase4_env["models_dir"])
    p1 = _create_patient(db_url, "nomodel@bitm.edu", "No Model Patient")
    session = authenticate_user("nomodel@bitm.edu", "PatientPass123", database_url=db_url)

    with pytest.raises(ModelNotAvailableError, match="No trained MobileNetV2 checkpoint"):
        run_screening_and_save(
            session,
            patient_id=p1["patient_id"],
            raw_image_bytes=_sharp_jpeg_bytes(),
            original_filename="eye.jpg",
            body_part="eyelid",
            models_dir=models_dir,
            database_url=db_url,
        )


def test_full_screening_upload_encrypt_predict_save_and_rbac(phase4_env: dict) -> None:
    db_url = str(phase4_env["db_url"])
    storage_dir = Path(phase4_env["storage_dir"])
    models_dir = Path(phase4_env["models_dir"])

    # Save a real MobileNetV2 .keras checkpoint (weights=None for fast offline test)
    model, _ = build_mobilenetv2_model(weights=None, dropout_rate=0.3)
    model.save(models_dir / "eyelid_mobilenetv2.keras")

    bootstrap_admin(
        email="verif@bitm.edu",
        full_name="Verif Admin",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    verif_session = authenticate_user("verif@bitm.edu", "AdminPass123", database_url=db_url)

    p1 = _create_patient(db_url, "p1@bitm.edu", "Patient One")
    p2 = _create_patient(db_url, "p2@bitm.edu", "Patient Two")
    p1_session = authenticate_user("p1@bitm.edu", "PatientPass123", database_url=db_url)
    p2_session = authenticate_user("p2@bitm.edu", "PatientPass123", database_url=db_url)

    doc_info = create_doctor_account(
        verif_session,
        full_name="Dr. Anita",
        council_reg_number="KMC-33445",
        email="anita@hospital.org",
        database_url=db_url,
    )
    doc_session = authenticate_user(
        "anita@hospital.org", doc_info["temporary_password"], database_url=db_url
    )
    doc_session = change_password(
        doc_session, doc_info["temporary_password"], "AnitaPass123", database_url=db_url
    )
    assign_doctor_to_patient(
        verif_session,
        doctor_user_id=doc_info["doctor_user_id"],
        patient_id=p1["patient_id"],
        database_url=db_url,
    )

    # Blurry image is rejected before inference or DB save
    with pytest.raises(ImageValidationError, match="blurry"):
        run_screening_and_save(
            p1_session,
            patient_id=p1["patient_id"],
            raw_image_bytes=_flat_jpeg_bytes(),
            original_filename="blurry.jpg",
            body_part="eyelid",
            models_dir=models_dir,
            database_url=db_url,
        )

    # Valid image succeeds: predicts, generates Grad-CAM, encrypts on disk, saves to DB
    result = run_screening_and_save(
        p1_session,
        patient_id=p1["patient_id"],
        raw_image_bytes=_sharp_jpeg_bytes(),
        original_filename="user_secret_name.jpg",
        body_part="eyelid",
        threshold=0.50,
        models_dir=models_dir,
        database_url=db_url,
    )
    assert result["prediction_label"] in {"likely_deficient", "normal"}
    assert 0.0 <= result["confidence_score"] <= 1.0
    assert result["disclaimer"] == SCREENING_DISCLAIMER
    assert result["image_png_bytes"].startswith(b"\x89PNG")
    assert result["gradcam_png_bytes"].startswith(b"\x89PNG")

    # Verify stored files on disk are Fernet-encrypted (not raw PNG/JPEG bytes)
    enc_images = list((storage_dir / "images").glob("*.enc"))
    assert len(enc_images) == 1
    assert not enc_images[0].read_bytes().startswith(b"\x89PNG")
    assert "user_secret_name" not in enc_images[0].name

    # Patient 1 and assigned Doctor can view & decrypt; Patient 2 and Admin are blocked
    reports = list_patient_reports(p1_session, p1["patient_id"], database_url=db_url)
    assert len(reports) == 1
    decrypted_for_doc = get_decrypted_report(doc_session, result["report_id"], database_url=db_url)
    assert decrypted_for_doc["disclaimer"] == SCREENING_DISCLAIMER
    assert decrypted_for_doc["image_png_bytes"].startswith(b"\x89PNG")

    with pytest.raises(AuthorizationError):
        get_decrypted_report(p2_session, result["report_id"], database_url=db_url)
    with pytest.raises(AuthorizationError):
        get_decrypted_report(verif_session, result["report_id"], database_url=db_url)

    # Anonymised aggregate stats updated without PII
    with get_db(db_url) as db:
        stat = db.fetchone("SELECT * FROM anonymised_stats WHERE body_part = 'eyelid'")
    assert stat is not None
    assert stat["total_screenings"] == 1
