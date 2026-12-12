"""Image upload, quality check, and AI vitamin deficiency screening endpoints."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.config import get_settings
from app.database import get_db
from app.schemas import (
    BodyRegion,
    ImageSampleOut,
    ModelBackbone,
    PredictionOut,
    ScreeningAnalyzeResponse,
)
from app.services.auth import ensure_patient_access, get_current_user
from app.services.image_analysis import analyze_image_bytes
from app.services.ml_inference import run_deficiency_inference

router = APIRouter(prefix="/api/v1/screenings", tags=["Image Screenings"])

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def _row_to_prediction(row: sqlite3.Row) -> PredictionOut:
    data = dict(row)
    summary_raw = data.pop("feature_summary_json", "{}")
    data["feature_summary"] = json.loads(summary_raw)
    return PredictionOut(**data)


def _row_to_sample(
    row: sqlite3.Row,
    prediction_row: sqlite3.Row | None = None,
) -> ImageSampleOut:
    data = dict(row)
    data["quality_passed"] = bool(data["quality_passed"])
    data["latest_prediction"] = (
        _row_to_prediction(prediction_row) if prediction_row is not None else None
    )
    return ImageSampleOut(**data)


@router.post("/analyze", response_model=ScreeningAnalyzeResponse, status_code=status.HTTP_201_CREATED)
async def analyze_screening_image(
    patient_id: int = Form(...),
    body_region: BodyRegion = Form(...),
    model_backbone: ModelBackbone = Form(default=ModelBackbone.mobilenet_v2),
    target_vitamin: str | None = Form(default=None),
    captured_at: str | None = Form(default=None),
    enforce_quality: bool = Form(default=False),
    file: UploadFile = File(...),
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> ScreeningAnalyzeResponse:
    """Upload a clinical/smartphone photo (nails, tongue, eyes, skin) and run AI screening."""
    ensure_patient_access(current_user, patient_id)
    patient = db.execute("SELECT id FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")

    raw_bytes = await file.read()
    settings = get_settings()

    try:
        processed = analyze_image_bytes(raw_bytes, settings)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if enforce_quality and not processed.quality_passed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Image failed quality gate (blur_score={processed.blur_score}, "
                f"brightness_score={processed.brightness_score}). Please capture a clearer photo."
            ),
        )

    ext = Path(file.filename or "image.png").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        ext = ".png"

    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{patient_id}_{body_region.value}_{uuid.uuid4().hex}{ext}"
    stored_path = settings.upload_dir / stored_name
    stored_path.write_bytes(raw_bytes)

    inference = run_deficiency_inference(
        processed=processed,
        body_region=body_region.value,
        backbone=model_backbone.value,
        settings=settings,
        target_vitamin=target_vitamin,
    )

    sample_cur = db.execute(
        """
        INSERT INTO image_samples (
            patient_id, body_region, file_path, original_filename,
            width, height, blur_score, brightness_score,
            mean_rgb_r, mean_rgb_g, mean_rgb_b,
            pallor_index, erythema_index, quality_passed, captured_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            patient_id,
            body_region.value,
            str(stored_path),
            file.filename or stored_name,
            processed.width,
            processed.height,
            processed.blur_score,
            processed.brightness_score,
            processed.mean_rgb[0],
            processed.mean_rgb[1],
            processed.mean_rgb[2],
            processed.pallor_index,
            processed.erythema_index,
            1 if processed.quality_passed else 0,
            captured_at,
        ),
    )
    sample_id = sample_cur.lastrowid

    pred_cur = db.execute(
        """
        INSERT INTO predictions (
            sample_id, model_name, model_version, model_mode,
            target_vitamin, predicted_label, deficiency_probability,
            confidence_score, feature_summary_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sample_id,
            inference.model_name,
            inference.model_version,
            inference.model_mode,
            inference.target_vitamin,
            inference.predicted_label,
            inference.deficiency_probability,
            inference.confidence_score,
            json.dumps(inference.feature_summary),
        ),
    )

    sample_row = db.execute("SELECT * FROM image_samples WHERE id = ?", (sample_id,)).fetchone()
    pred_row = db.execute("SELECT * FROM predictions WHERE id = ?", (pred_cur.lastrowid,)).fetchone()

    prediction_out = _row_to_prediction(pred_row)
    sample_out = _row_to_sample(sample_row, pred_row)
    return ScreeningAnalyzeResponse(sample=sample_out, prediction=prediction_out)


@router.get("/samples", response_model=list[ImageSampleOut])
def list_samples(
    patient_id: int | None = None,
    body_region: BodyRegion | None = None,
    limit: int = 50,
    offset: int = 0,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> list[ImageSampleOut]:
    """List uploaded image samples with optional patient or region filters."""
    clauses: list[str] = []
    params: list[object] = []

    if current_user["role"] == "patient":
        if patient_id is not None and patient_id != current_user["patient_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view another patient's screenings.",
            )
        effective_patient_id = current_user["patient_id"]
        if effective_patient_id is None:
            return []
        clauses.append("patient_id = ?")
        params.append(effective_patient_id)
    elif patient_id is not None:
        clauses.append("patient_id = ?")
        params.append(patient_id)

    if body_region is not None:
        clauses.append("body_region = ?")
        params.append(body_region.value)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.extend([min(max(limit, 1), 200), max(offset, 0)])

    sample_rows = db.execute(
        f"SELECT * FROM image_samples {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
        params,
    ).fetchall()

    results: list[ImageSampleOut] = []
    for sample_row in sample_rows:
        pred_row = db.execute(
            "SELECT * FROM predictions WHERE sample_id = ? ORDER BY id DESC LIMIT 1",
            (sample_row["id"],),
        ).fetchone()
        results.append(_row_to_sample(sample_row, pred_row))
    return results


@router.get("/samples/{sample_id}", response_model=ImageSampleOut)
def get_sample(
    sample_id: int,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> ImageSampleOut:
    """Get a single image sample and its latest AI prediction."""
    sample_row = db.execute("SELECT * FROM image_samples WHERE id = ?", (sample_id,)).fetchone()
    if sample_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image sample not found.")
    ensure_patient_access(current_user, sample_row["patient_id"])

    pred_row = db.execute(
        "SELECT * FROM predictions WHERE sample_id = ? ORDER BY id DESC LIMIT 1",
        (sample_id,),
    ).fetchone()
    return _row_to_sample(sample_row, pred_row)


@router.delete("/samples/{sample_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_sample(
    sample_id: int,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> None:
    """Delete an image sample, its stored image file, and cascaded predictions."""
    row = db.execute("SELECT patient_id, file_path FROM image_samples WHERE id = ?", (sample_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image sample not found.")
    ensure_patient_access(current_user, row["patient_id"])

    file_path = Path(row["file_path"])
    db.execute("DELETE FROM image_samples WHERE id = ?", (sample_id,))
    if file_path.exists() and file_path.is_file():
        file_path.unlink()
