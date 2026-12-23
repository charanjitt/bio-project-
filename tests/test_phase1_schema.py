"""Phase 1 tests: verify SQLite schema creation, constraints, and audit survival."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.db.connection import get_db
from src.db.init_db import init_database

EXPECTED_TABLES = {
    "users",
    "patients",
    "doctor_assignments",
    "reports",
    "audit_log",
    "chat_logs",
    "otp_verifications",
    "anonymised_stats",
    "admin_reviews",
}


def test_schema_creates_all_tables(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'test_phase1.db'}"
    init_database(db_url)

    with get_db(db_url) as db:
        rows = db.fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    table_names = {r["name"] for r in rows}
    assert EXPECTED_TABLES.issubset(table_names)


def test_role_and_doctor_constraints_enforced(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'constraints.db'}"
    init_database(db_url)

    with get_db(db_url) as db:
        # Admin must specify a valid admin_subrole
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """
                INSERT INTO users (email, full_name, password_hash, role, admin_subrole)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("badadmin@bitm.edu", "Bad Admin", "hash", "admin", None),
            )

        # Patient cannot have an admin_subrole
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """
                INSERT INTO users (email, full_name, password_hash, role, admin_subrole)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("badpat@bitm.edu", "Bad Patient", "hash", "patient", "system_admin"),
            )

        # Doctor must have a council_reg_number
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """
                INSERT INTO users (email, full_name, password_hash, role)
                VALUES (?, ?, ?, ?)
                """,
                ("baddoc@bitm.edu", "Dr. Missing Reg", "hash", "doctor"),
            )


def test_audit_log_survives_user_and_patient_hard_deletion(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'lifecycle.db'}"
    init_database(db_url)

    with get_db(db_url) as db:
        cur = db.execute(
            """
            INSERT INTO users (email, full_name, password_hash, role, is_verified)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("patient1@bitm.edu", "Test Patient", "bcrypt_hash", "patient", 1),
        )
        user_id = cur.lastrowid

        cur = db.execute(
            """
            INSERT INTO patients (user_id, patient_code, consent_screening)
            VALUES (?, ?, ?)
            """,
            (user_id, "PT-2026-0001", 1),
        )
        patient_id = cur.lastrowid

        db.execute(
            """
            INSERT INTO audit_log (actor_user_id, actor_role, action, target_table, target_record_id, details_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (None, "system_cron", "DATA_HARD_DELETED", "patients", patient_id, '{"reason": "retention_expired"}'),
        )

        # Hard-delete user (cascades to patients), audit_log must remain intact
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    with get_db(db_url) as db:
        patient = db.fetchone("SELECT * FROM patients WHERE id = ?", (patient_id,))
        audit = db.fetchone(
            "SELECT * FROM audit_log WHERE target_table = ? AND target_record_id = ?",
            ("patients", patient_id),
        )

    assert patient is None
    assert audit is not None
    assert audit["action"] == "DATA_HARD_DELETED"
