"""Laboratory blood test recording and reference evaluation endpoints."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.schemas import BloodTestCreate, BloodTestOut
from app.services.auth import (
    ensure_patient_access,
    get_current_user,
    require_clinician,
)
from app.services.clinical_comparison import evaluate_blood_panel

router = APIRouter(prefix="/api/v1/blood-tests", tags=["Blood Tests"])


def _row_to_blood_test(row: sqlite3.Row) -> BloodTestOut:
    data = dict(row)
    markers_raw = data.pop("deficient_markers_json", "[]")
    data["deficient_markers"] = json.loads(markers_raw)
    return BloodTestOut(**data)


@router.post("", response_model=BloodTestOut, status_code=status.HTTP_201_CREATED)
def create_blood_test(
    payload: BloodTestCreate,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> BloodTestOut:
    """Log laboratory blood test results and automatically flag below-reference markers."""
    patient = db.execute(
        "SELECT id, sex FROM patients WHERE id = ?",
        (payload.patient_id,),
    ).fetchone()
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")

    panel_dict = payload.model_dump()
    deficient_markers, clinical_status = evaluate_blood_panel(panel_dict, patient["sex"])

    cur = db.execute(
        """
        INSERT INTO blood_tests (
            patient_id, test_date,
            hemoglobin_g_dl, ferritin_ng_ml, vitamin_b12_pg_ml,
            folate_ng_ml, vitamin_d_ng_ml, zinc_ug_dl, biotin_pg_ml,
            deficient_markers_json, clinical_status, notes
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload.patient_id,
            payload.test_date,
            payload.hemoglobin_g_dl,
            payload.ferritin_ng_ml,
            payload.vitamin_b12_pg_ml,
            payload.folate_ng_ml,
            payload.vitamin_d_ng_ml,
            payload.zinc_ug_dl,
            payload.biotin_pg_ml,
            json.dumps(deficient_markers),
            clinical_status,
            payload.notes,
        ),
    )
    row = db.execute("SELECT * FROM blood_tests WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_blood_test(row)


@router.get("", response_model=list[BloodTestOut])
def list_blood_tests(
    patient_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> list[BloodTestOut]:
    """List blood test records (patients see only their own records)."""
    effective_patient_id = patient_id
    if current_user["role"] == "patient":
        if patient_id is not None and patient_id != current_user["patient_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view another patient's blood tests.",
            )
        effective_patient_id = current_user["patient_id"]
        if effective_patient_id is None:
            return []

    if effective_patient_id is not None:
        rows = db.execute(
            "SELECT * FROM blood_tests WHERE patient_id = ? ORDER BY test_date DESC, id DESC LIMIT ? OFFSET ?",
            (effective_patient_id, min(max(limit, 1), 200), max(offset, 0)),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM blood_tests ORDER BY test_date DESC, id DESC LIMIT ? OFFSET ?",
            (min(max(limit, 1), 200), max(offset, 0)),
        ).fetchall()
    return [_row_to_blood_test(r) for r in rows]


@router.get("/{test_id}", response_model=BloodTestOut)
def get_blood_test(
    test_id: int,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> BloodTestOut:
    """Fetch a specific blood test record."""
    row = db.execute("SELECT * FROM blood_tests WHERE id = ?", (test_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blood test not found.")
    ensure_patient_access(current_user, row["patient_id"])
    return _row_to_blood_test(row)


@router.delete("/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_blood_test(
    test_id: int,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> None:
    """Delete a blood test record and cascaded prediction comparisons (clinician only)."""
    cur = db.execute("DELETE FROM blood_tests WHERE id = ?", (test_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blood test not found.")
