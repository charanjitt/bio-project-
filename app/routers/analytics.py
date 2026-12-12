"""AI-prediction vs. blood-test comparison and clinical evaluation analytics endpoints."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.schemas import (
    BodyRegion,
    ComparisonCreate,
    ComparisonOut,
    EvaluationMetricsOut,
)
from app.services.auth import get_current_user, require_clinician
from app.services.clinical_comparison import (
    compute_evaluation_metrics,
    derive_ground_truth_label,
)

router = APIRouter(prefix="/api/v1/analytics", tags=["Clinical Validation & Analytics"])

COMPARISON_JOIN_SQL = """
SELECT
    pc.id,
    pc.prediction_id,
    pc.blood_test_id,
    pc.ground_truth_label,
    pc.is_concordant,
    pc.notes,
    pc.created_at,
    p.target_vitamin,
    p.predicted_label,
    p.deficiency_probability,
    s.body_region,
    s.patient_id,
    bt.hemoglobin_g_dl,
    bt.ferritin_ng_ml,
    bt.vitamin_b12_pg_ml,
    bt.folate_ng_ml,
    bt.vitamin_d_ng_ml,
    bt.zinc_ug_dl,
    bt.biotin_pg_ml
FROM prediction_comparisons pc
JOIN predictions p ON p.id = pc.prediction_id
JOIN image_samples s ON s.id = p.sample_id
JOIN blood_tests bt ON bt.id = pc.blood_test_id
"""


def _row_to_comparison(row: sqlite3.Row) -> ComparisonOut:
    return ComparisonOut(
        id=row["id"],
        prediction_id=row["prediction_id"],
        blood_test_id=row["blood_test_id"],
        body_region=row["body_region"],
        target_vitamin=row["target_vitamin"],
        predicted_label=row["predicted_label"],
        deficiency_probability=row["deficiency_probability"],
        ground_truth_label=row["ground_truth_label"],
        is_concordant=bool(row["is_concordant"]),
        notes=row["notes"],
        created_at=row["created_at"],
    )


@router.post("/compare", response_model=ComparisonOut, status_code=status.HTTP_201_CREATED)
def compare_prediction_with_blood_test(
    payload: ComparisonCreate,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> ComparisonOut:
    """Pair an AI screening prediction with a patient's blood test to record ground-truth concordance."""
    pred_row = db.execute(
        """
        SELECT p.*, s.patient_id, s.body_region
        FROM predictions p
        JOIN image_samples s ON s.id = p.sample_id
        WHERE p.id = ?
        """,
        (payload.prediction_id,),
    ).fetchone()
    if pred_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prediction not found.")

    blood_row = db.execute(
        "SELECT * FROM blood_tests WHERE id = ?",
        (payload.blood_test_id,),
    ).fetchone()
    if blood_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blood test not found.")

    if pred_row["patient_id"] != blood_row["patient_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Prediction and blood test must belong to the same patient.",
        )

    deficient_markers = json.loads(blood_row["deficient_markers_json"])
    try:
        ground_truth = derive_ground_truth_label(
            target_vitamin=pred_row["target_vitamin"],
            deficient_markers=deficient_markers,
            blood_row=dict(blood_row),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    is_concordant = 1 if pred_row["predicted_label"] == ground_truth else 0

    try:
        cur = db.execute(
            """
            INSERT INTO prediction_comparisons (
                prediction_id, blood_test_id, ground_truth_label, is_concordant, notes
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload.prediction_id,
                payload.blood_test_id,
                ground_truth,
                is_concordant,
                payload.notes,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This prediction and blood test pair has already been compared.",
        ) from exc

    joined = db.execute(f"{COMPARISON_JOIN_SQL} WHERE pc.id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_comparison(joined)


@router.get("/comparisons", response_model=list[ComparisonOut])
def list_comparisons(
    patient_id: int | None = None,
    body_region: BodyRegion | None = None,
    limit: int = 100,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> list[ComparisonOut]:
    """List paired AI-vs-blood-test comparisons (patients see only their own)."""
    clauses: list[str] = []
    params: list[object] = []

    if current_user["role"] == "patient":
        if patient_id is not None and patient_id != current_user["patient_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view another patient's comparisons.",
            )
        effective_patient_id = current_user["patient_id"]
        if effective_patient_id is None:
            return []
        clauses.append("s.patient_id = ?")
        params.append(effective_patient_id)
    elif patient_id is not None:
        clauses.append("s.patient_id = ?")
        params.append(patient_id)

    if body_region is not None:
        clauses.append("s.body_region = ?")
        params.append(body_region.value)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(min(max(limit, 1), 500))

    rows = db.execute(
        f"{COMPARISON_JOIN_SQL} {where_sql} ORDER BY pc.id DESC LIMIT ?",
        params,
    ).fetchall()
    return [_row_to_comparison(r) for r in rows]


@router.get("/evaluation", response_model=EvaluationMetricsOut)
def get_evaluation_metrics(
    body_region: BodyRegion | None = None,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> EvaluationMetricsOut:
    """Compute screening sensitivity, specificity, confusion matrix, and blood-marker correlations."""
    params: list[object] = []
    where_sql = ""
    if body_region is not None:
        where_sql = "WHERE s.body_region = ?"
        params.append(body_region.value)

    rows = db.execute(f"{COMPARISON_JOIN_SQL} {where_sql}", params).fetchall()
    metrics = compute_evaluation_metrics([dict(r) for r in rows])
    return EvaluationMetricsOut(**metrics)
