"""Authentication endpoints: register, login, and current session profile."""

from __future__ import annotations

import secrets
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.schemas import TokenResponse, UserLogin, UserOut, UserRegister, UserRole
from app.services.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


def _row_to_user(row: sqlite3.Row) -> UserOut:
    data = dict(row)
    data.pop("password_hash", None)
    data["is_active"] = bool(data["is_active"])
    return UserOut(**data)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register_user(
    payload: UserRegister,
    db: sqlite3.Connection = Depends(get_db),
) -> TokenResponse:
    """Register a clinician or patient account and issue a bearer JWT token."""
    normalized_email = payload.email.strip().lower()
    existing = db.execute("SELECT id FROM users WHERE email = ?", (normalized_email,)).fetchone()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    patient_id: int | None = None
    if payload.role == UserRole.patient:
        external_code = f"USR-{secrets.token_hex(4).upper()}"
        p_cur = db.execute(
            """
            INSERT INTO patients (external_code, full_name, age, sex, skin_tone_fitzpatrick)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                external_code,
                payload.full_name.strip(),
                payload.age,
                payload.sex.value if payload.sex else "other",
                payload.skin_tone_fitzpatrick,
            ),
        )
        patient_id = p_cur.lastrowid

    pw_hash = hash_password(payload.password)
    u_cur = db.execute(
        """
        INSERT INTO users (email, full_name, role, password_hash, patient_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            normalized_email,
            payload.full_name.strip(),
            payload.role.value,
            pw_hash,
            patient_id,
        ),
    )
    user_row = db.execute("SELECT * FROM users WHERE id = ?", (u_cur.lastrowid,)).fetchone()
    token = create_access_token(
        user_id=user_row["id"],
        email=user_row["email"],
        role=user_row["role"],
    )
    return TokenResponse(access_token=token, user=_row_to_user(user_row))


@router.post("/login", response_model=TokenResponse)
def login_user(
    payload: UserLogin,
    db: sqlite3.Connection = Depends(get_db),
) -> TokenResponse:
    """Authenticate with email and password and return a JWT access token."""
    normalized_email = payload.email.strip().lower()
    user_row = db.execute("SELECT * FROM users WHERE email = ?", (normalized_email,)).fetchone()

    if user_row is None or not verify_password(payload.password, user_row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user_row["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated.",
        )

    token = create_access_token(
        user_id=user_row["id"],
        email=user_row["email"],
        role=user_row["role"],
    )
    return TokenResponse(access_token=token, user=_row_to_user(user_row))


@router.get("/me", response_model=UserOut)
def get_me(current_user: sqlite3.Row = Depends(get_current_user)) -> UserOut:
    """Return the authenticated user's profile."""
    return _row_to_user(current_user)
