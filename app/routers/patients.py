"""Patient CRUD API endpoints (authenticated with role-based access)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.schemas import PatientCreate, PatientOut, PatientUpdate
from app.services.auth import (
    ensure_patient_access,
    get_current_user,
    require_clinician,
)

router = APIRouter(prefix="/api/v1/patients", tags=["Patients"])


def _row_to_patient(row: sqlite3.Row) -> PatientOut:
    return PatientOut(**dict(row))


@router.post("", response_model=PatientOut, status_code=status.HTTP_201_CREATED)
def create_patient(
    payload: PatientCreate,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> PatientOut:
    """Register a new patient/subject profile (clinician only)."""
    try:
        cur = db.execute(
            """
            INSERT INTO patients (external_code, full_name, age, sex, skin_tone_fitzpatrick)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload.external_code.strip(),
                payload.full_name.strip(),
                payload.age,
                payload.sex.value,
                payload.skin_tone_fitzpatrick,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Patient with external_code '{payload.external_code}' already exists.",
        ) from exc

    row = db.execute("SELECT * FROM patients WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_patient(row)


@router.get("", response_model=list[PatientOut])
def list_patients(
    limit: int = 50,
    offset: int = 0,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> list[PatientOut]:
    """List patients (clinicians see all; patients see only their linked record)."""
    if current_user["role"] == "patient":
        if current_user["patient_id"] is None:
            return []
        row = db.execute(
            "SELECT * FROM patients WHERE id = ?",
            (current_user["patient_id"],),
        ).fetchone()
        return [_row_to_patient(row)] if row is not None else []

    rows = db.execute(
        "SELECT * FROM patients ORDER BY id DESC LIMIT ? OFFSET ?",
        (min(max(limit, 1), 200), max(offset, 0)),
    ).fetchall()
    return [_row_to_patient(r) for r in rows]


@router.get("/{patient_id}", response_model=PatientOut)
def get_patient(
    patient_id: int,
    db: sqlite3.Connection = Depends(get_db),
    current_user: sqlite3.Row = Depends(get_current_user),
) -> PatientOut:
    """Fetch a single patient by ID."""
    ensure_patient_access(current_user, patient_id)
    row = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")
    return _row_to_patient(row)


@router.patch("/{patient_id}", response_model=PatientOut)
def update_patient(
    patient_id: int,
    payload: PatientUpdate,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> PatientOut:
    """Update demographic fields on an existing patient (clinician only)."""
    existing = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return _row_to_patient(existing)

    if "sex" in updates and updates["sex"] is not None:
        updates["sex"] = updates["sex"].value

    assignments = ", ".join(f"{col} = ?" for col in updates)
    values = [*updates.values(), patient_id]
    db.execute(f"UPDATE patients SET {assignments} WHERE id = ?", values)

    row = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    return _row_to_patient(row)


@router.delete("/{patient_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_patient(
    patient_id: int,
    db: sqlite3.Connection = Depends(get_db),
    _: sqlite3.Row = Depends(require_clinician),
) -> None:
    """Delete a patient and cascaded records (clinician only)."""
    cur = db.execute("DELETE FROM patients WHERE id = ?", (patient_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")
