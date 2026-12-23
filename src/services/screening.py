"""Screening workflow: validate image, run MobileNetV2 + Grad-CAM, encrypt & save report."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import tensorflow as tf
from PIL import Image

from src.auth.permissions import (
    AuthorizationError,
    require_authenticated,
    require_patient_access,
    require_report_access,
    require_role,
)
from src.auth.security import AuthSession, to_iso, utc_now
from src.config import get_settings
from src.db.connection import get_db
from src.ml.config import (
    DEFAULT_BODY_PART,
    IMG_SIZE,
    SCREENING_DISCLAIMER,
    SUPPORTED_BODY_PARTS,
    model_path_for_body_part,
)
from src.ml.demo_data import DEMO_WARNING_LABEL, synthetic_demo_predict
from src.ml.gradcam import generate_gradcam
from src.ml.image_validation import ImageValidationError, validate_uploaded_image
from src.services.audit import log_audit_event
from src.services.storage import read_decrypted_bytes, save_encrypted_bytes


class ModelNotAvailableError(FileNotFoundError):
    """Raised when the trained .keras model for the selected body part is missing."""


@lru_cache(maxsize=4)
def _load_keras_model(model_path_str: str) -> tf.keras.Model:
    return tf.keras.models.load_model(model_path_str)


def _encode_png(rgb_array: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb_array).save(buf, format="PNG")
    return buf.getvalue()


def _encode_jpeg_thumbnail(rgb_array: np.ndarray, size: tuple[int, int] = (160, 160)) -> bytes:
    img = Image.fromarray(rgb_array)
    img.thumbnail(size)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def get_my_patient_profile(
    session: AuthSession | None, *, database_url: str | None = None
) -> dict[str, Any]:
    """Return the logged-in patient's own row from `patients`."""
    user = require_role(session, {"patient"}, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        patient = db.fetchone("SELECT * FROM patients WHERE user_id = ?", (user["id"],))
        if patient is None:
            raise AuthorizationError("Patient profile not found.")
        return patient


def list_assigned_patients_for_doctor(
    session: AuthSession | None, *, database_url: str | None = None
) -> list[dict[str, Any]]:
    """Return ONLY patients actively assigned to the authenticated doctor."""
    user = require_role(session, {"doctor"}, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT p.id AS patient_id, p.patient_code, u.full_name, p.age, p.sex
            FROM doctor_assignments da
            JOIN patients p ON p.id = da.patient_id
            JOIN users u ON u.id = p.user_id
            WHERE da.doctor_user_id = ? AND da.is_active = 1
            ORDER BY u.full_name ASC
            """,
            (user["id"],),
        )


def run_screening_and_save(
    session: AuthSession | None,
    *,
    patient_id: int,
    raw_image_bytes: bytes,
    original_filename: str,
    body_part: str = DEFAULT_BODY_PART,
    threshold: float = 0.50,
    allow_low_quality: bool = False,
    demo_mode: bool = False,
    models_dir: Path | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Validate upload, run MobileNetV2 + Grad-CAM (or explicit DEMO_ONLY mode), encrypt files, and save report."""
    if body_part not in SUPPORTED_BODY_PARTS:
        raise ValueError(f"Unsupported body_part '{body_part}'.")
    if not (0.0 < threshold < 1.0):
        raise ValueError("Decision threshold must be between 0.0 and 1.0.")

    # Only the patient themselves or an assigned doctor may submit a screening
    user, patient = require_patient_access(session, patient_id, database_url=database_url)
    if user["role"] not in {"patient", "doctor"}:
        raise AuthorizationError("Only patients or assigned doctors may submit screenings.")
    if not patient["consent_screening"]:
        raise AuthorizationError("Patient screening consent is required before screening.")

    # 1. File size, extension, PIL verify, and OpenCV blur/brightness checks
    validated = validate_uploaded_image(raw_image_bytes, original_filename)
    if not validated.quality_passed and not allow_low_quality:
        raise ImageValidationError(" ".join(validated.quality_warnings))

    # 2. Load real per-body-part MobileNetV2 checkpoint, or explicit synthetic demo mode
    model_path = model_path_for_body_part(body_part, models_dir=models_dir)
    if model_path.exists() and not demo_mode:
        model = _load_keras_model(str(model_path.resolve()))
        resized_rgb = np.asarray(
            Image.fromarray(validated.rgb_array).resize(IMG_SIZE), dtype=np.float32
        )
        prob = float(model.predict(np.expand_dims(resized_rgb, axis=0), verbose=0)[0][0])
        prob = float(np.clip(prob, 0.0, 1.0))
        _, gradcam_overlay_rgb, _ = generate_gradcam(model, validated.rgb_array)
        resolved_model_name = model_path.stem
    elif demo_mode:
        prob, gradcam_overlay_rgb = synthetic_demo_predict(validated.rgb_array)
        resolved_model_name = "DEMO_ONLY_SYNTHETIC"
    else:
        raise ModelNotAvailableError(
            f"No trained MobileNetV2 checkpoint found for '{body_part}' at {model_path}. "
            f"Train the model first using: python -m src.ml.train --body-part {body_part}"
        )

    prediction_label = "likely_deficient" if prob >= threshold else "normal"
    confidence_score = prob if prediction_label == "likely_deficient" else (1.0 - prob)

    # 4. Encrypt original (re-encoded clean PNG to strip EXIF metadata), thumbnail, and Grad-CAM
    clean_image_png = _encode_png(validated.rgb_array)
    thumb_bytes = _encode_jpeg_thumbnail(validated.rgb_array)
    gradcam_png = _encode_png(gradcam_overlay_rgb)

    enc_image_path = save_encrypted_bytes(
        clean_image_png, subdir="images", file_uuid=validated.image_uuid
    )
    enc_thumb_path = save_encrypted_bytes(
        thumb_bytes, subdir="thumbnails", file_uuid=validated.image_uuid
    )
    enc_gradcam_path = save_encrypted_bytes(
        gradcam_png, subdir="gradcam", file_uuid=validated.image_uuid
    )

    # 5. Save report + update anonymised monthly stats + audit log
    settings = get_settings()
    now = utc_now()
    now_iso = to_iso(now)
    stat_month = now.strftime("%Y-%m")
    actor_role = user["admin_subrole"] if user["role"] == "admin" else user["role"]

    with get_db(database_url or settings.database_url) as db:
        cur = db.execute(
            """
            INSERT INTO reports (
                patient_id, uploaded_by_user_id, body_part, model_name, threshold_used,
                prediction_label, deficiency_probability, confidence_score,
                blur_score, quality_passed, image_uuid,
                encrypted_image_path, encrypted_thumbnail_path, encrypted_gradcam_path,
                disclaimer_shown, case_status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'open', ?)
            """,
            (
                patient_id,
                user["id"],
                body_part,
                resolved_model_name,
                round(float(threshold), 3),
                prediction_label,
                round(prob, 4),
                round(confidence_score, 4),
                validated.blur_score,
                1 if validated.quality_passed else 0,
                validated.image_uuid,
                enc_image_path,
                enc_thumb_path,
                enc_gradcam_path,
                now_iso,
            ),
        )
        report_id = int(cur.lastrowid)

        # Update anonymised aggregate stats ONLY for real trained model runs (never demo mode)
        if not demo_mode:
            inc_def = 1 if prediction_label == "likely_deficient" else 0
            inc_norm = 1 if prediction_label == "normal" else 0
            db.execute(
                """
                INSERT INTO anonymised_stats (
                    stat_month, body_part, total_screenings, likely_deficient_count, normal_count, updated_at
                )
                VALUES (?, ?, 1, ?, ?, ?)
                ON CONFLICT (stat_month, body_part)
                DO UPDATE SET
                    total_screenings = total_screenings + 1,
                    likely_deficient_count = likely_deficient_count + excluded.likely_deficient_count,
                    normal_count = normal_count + excluded.normal_count,
                    updated_at = excluded.updated_at
                """,
                (stat_month, body_part, inc_def, inc_norm, now_iso),
            )

        log_audit_event(
            db,
            actor_user_id=user["id"],
            actor_role=actor_role,
            action="SCREENING_REPORT_CREATED",
            target_table="reports",
            target_record_id=report_id,
            details={
                "body_part": body_part,
                "prediction_label": prediction_label,
                "demo_mode": bool(demo_mode),
            },
        )

    return {
        "report_id": report_id,
        "patient_id": patient_id,
        "body_part": body_part,
        "model_name": resolved_model_name,
        "is_demo": bool(demo_mode),
        "demo_banner": DEMO_WARNING_LABEL if demo_mode else None,
        "prediction_label": prediction_label,
        "deficiency_probability": round(prob, 4),
        "confidence_score": round(confidence_score, 4),
        "threshold_used": round(float(threshold), 3),
        "blur_score": validated.blur_score,
        "brightness_score": validated.brightness_score,
        "quality_passed": validated.quality_passed,
        "quality_warnings": validated.quality_warnings,
        "disclaimer": SCREENING_DISCLAIMER,
        "image_png_bytes": clean_image_png,
        "gradcam_png_bytes": gradcam_png,
        "created_at": now_iso,
    }


def list_patient_reports(
    session: AuthSession | None,
    patient_id: int,
    *,
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """List screening report summaries for an authorized patient or assigned doctor."""
    require_patient_access(session, patient_id, database_url=database_url)
    settings = get_settings()
    with get_db(database_url or settings.database_url) as db:
        return db.fetchall(
            """
            SELECT
                id, patient_id, body_part, model_name, threshold_used,
                prediction_label, deficiency_probability, confidence_score,
                blur_score, quality_passed, case_status, closed_on,
                delete_after, deletion_notice_sent, disclaimer_shown,
                doctor_notes, created_at
            FROM reports
            WHERE patient_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (patient_id,),
        )


def get_decrypted_report(
    session: AuthSession | None,
    report_id: int,
    *,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Return a screening report plus decrypted image and Grad-CAM bytes if authorized."""
    _, report = require_report_access(session, report_id, database_url=database_url)
    image_bytes = read_decrypted_bytes(report["encrypted_image_path"])
    gradcam_bytes = (
        read_decrypted_bytes(report["encrypted_gradcam_path"])
        if report.get("encrypted_gradcam_path")
        else None
    )
    is_demo = report["model_name"] == "DEMO_ONLY_SYNTHETIC"
    return {
        "report_id": report["id"],
        "patient_id": report["patient_id"],
        "body_part": report["body_part"],
        "model_name": report["model_name"],
        "is_demo": is_demo,
        "demo_banner": DEMO_WARNING_LABEL if is_demo else None,
        "threshold_used": report["threshold_used"],
        "prediction_label": report["prediction_label"],
        "deficiency_probability": report["deficiency_probability"],
        "confidence_score": report["confidence_score"],
        "blur_score": report["blur_score"],
        "quality_passed": bool(report["quality_passed"]),
        "case_status": report["case_status"],
        "deletion_notice_sent": bool(report.get("deletion_notice_sent")),
        "delete_after": report.get("delete_after"),
        "disclaimer": SCREENING_DISCLAIMER,
        "doctor_notes": report.get("doctor_notes"),
        "created_at": report["created_at"],
        "image_png_bytes": image_bytes,
        "gradcam_png_bytes": gradcam_bytes,
    }


def current_user_summary(
    session: AuthSession | None, *, database_url: str | None = None
) -> dict[str, Any]:
    """Return minimal authenticated user info for UI display."""
    user = require_authenticated(session, database_url=database_url)
    return {
        "user_id": user["id"],
        "full_name": user["full_name"],
        "role": user["role"],
        "admin_subrole": user.get("admin_subrole"),
        "preferred_language": user["preferred_language"],
    }
