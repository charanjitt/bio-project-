"""SQLite database connection management and schema initialization."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import get_settings

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_code TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    age INTEGER NOT NULL CHECK (age >= 0 AND age <= 125),
    sex TEXT NOT NULL CHECK (sex IN ('male', 'female', 'other')),
    skin_tone_fitzpatrick INTEGER CHECK (skin_tone_fitzpatrick BETWEEN 1 AND 6),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('clinician', 'patient')),
    password_hash TEXT NOT NULL,
    patient_id INTEGER REFERENCES patients(id) ON DELETE SET NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS image_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    body_region TEXT NOT NULL CHECK (body_region IN ('nails', 'tongue', 'eyes', 'skin')),
    file_path TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    blur_score REAL NOT NULL,
    brightness_score REAL NOT NULL,
    mean_rgb_r REAL NOT NULL,
    mean_rgb_g REAL NOT NULL,
    mean_rgb_b REAL NOT NULL,
    pallor_index REAL NOT NULL,
    erythema_index REAL NOT NULL,
    quality_passed INTEGER NOT NULL CHECK (quality_passed IN (0, 1)),
    captured_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_image_samples_patient ON image_samples(patient_id);
CREATE INDEX IF NOT EXISTS idx_image_samples_region ON image_samples(body_region);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_id INTEGER NOT NULL REFERENCES image_samples(id) ON DELETE CASCADE,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    model_mode TEXT NOT NULL,
    target_vitamin TEXT NOT NULL,
    predicted_label TEXT NOT NULL CHECK (predicted_label IN ('likely_deficient', 'normal')),
    deficiency_probability REAL NOT NULL CHECK (deficiency_probability >= 0.0 AND deficiency_probability <= 1.0),
    confidence_score REAL NOT NULL CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
    feature_summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_predictions_sample ON predictions(sample_id);

CREATE TABLE IF NOT EXISTS blood_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    test_date TEXT NOT NULL,
    hemoglobin_g_dl REAL,
    ferritin_ng_ml REAL,
    vitamin_b12_pg_ml REAL,
    folate_ng_ml REAL,
    vitamin_d_ng_ml REAL,
    zinc_ug_dl REAL,
    biotin_pg_ml REAL,
    deficient_markers_json TEXT NOT NULL DEFAULT '[]',
    clinical_status TEXT NOT NULL CHECK (clinical_status IN ('deficient', 'normal', 'inconclusive')),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_blood_tests_patient ON blood_tests(patient_id);

CREATE TABLE IF NOT EXISTS prediction_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prediction_id INTEGER NOT NULL REFERENCES predictions(id) ON DELETE CASCADE,
    blood_test_id INTEGER NOT NULL REFERENCES blood_tests(id) ON DELETE CASCADE,
    ground_truth_label TEXT NOT NULL CHECK (ground_truth_label IN ('likely_deficient', 'normal')),
    is_concordant INTEGER NOT NULL CHECK (is_concordant IN (0, 1)),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE(prediction_id, blood_test_id)
);
"""


def init_db(db_path: Path | None = None) -> None:
    """Ensure parent directories exist and apply the SQLite schema."""
    settings = get_settings()
    target_path = db_path or settings.db_path
    target_path.parent.mkdir(parents=True, exist_ok=True)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.model_dir.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(target_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row dictionary access and foreign keys enabled."""
    target_path = db_path or get_settings().db_path
    conn = sqlite3.connect(target_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency yielding a managed database connection."""
    with get_connection() as conn:
        yield conn
