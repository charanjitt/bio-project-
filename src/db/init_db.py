"""Initialize runtime storage directories and apply the database schema."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from src.db.connection import BASE_DIR, _resolve_sqlite_path, get_database_url

SCHEMA_SQLITE_PATH = BASE_DIR / "schema.sql"
SCHEMA_POSTGRES_PATH = Path(__file__).resolve().parent / "schema_postgres.sql"


def ensure_private_directories() -> None:
    """Create private storage folders outside any public web directory."""
    storage_root = Path(os.getenv("PRIVATE_STORAGE_DIR", str(BASE_DIR / "private_storage")))
    for sub in ("images", "thumbnails", "gradcam", "doctor_docs"):
        (storage_root / sub).mkdir(parents=True, exist_ok=True)

    (BASE_DIR / "data").mkdir(parents=True, exist_ok=True)
    (BASE_DIR / "models").mkdir(parents=True, exist_ok=True)


def _migrate_sqlite_columns(conn: sqlite3.Connection) -> None:
    """Safely add auth/OTP columns to existing SQLite databases without data loss."""
    user_cols = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "supabase_uid" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN supabase_uid TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_supabase_uid ON users(supabase_uid)")

    existing = {row[1] for row in conn.execute("PRAGMA table_info(otp_verifications)").fetchall()}
    migrations = {
        "channel": "ALTER TABLE otp_verifications ADD COLUMN channel TEXT NOT NULL DEFAULT 'email'",
        "provider": "ALTER TABLE otp_verifications ADD COLUMN provider TEXT",
        "delivery_status": "ALTER TABLE otp_verifications ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'pending'",
        "invalidated_at": "ALTER TABLE otp_verifications ADD COLUMN invalidated_at TEXT",
    }
    for col, ddl in migrations.items():
        if col not in existing:
            conn.execute(ddl)

    ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='otp_verifications'"
    ).fetchone()
    table_sql = (ddl_row[0] if ddl_row and ddl_row[0] else "").lower()
    if "'whatsapp'" not in table_sql:
        conn.execute("DROP TABLE IF EXISTS otp_verifications_new")
        conn.execute(
            """
            CREATE TABLE otp_verifications_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_target TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'email' CHECK (channel IN ('email', 'whatsapp')),
                otp_hash TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN ('register', 'password_reset')),
                provider TEXT,
                delivery_status TEXT NOT NULL DEFAULT 'pending' CHECK (
                    delivery_status IN ('pending', 'sent', 'failed', 'dev_only')
                ),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                expires_at TEXT NOT NULL,
                verified_at TEXT,
                invalidated_at TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            )
            """
        )
        conn.execute(
            """
            INSERT INTO otp_verifications_new (
                id, contact_target, channel, otp_hash, purpose, provider,
                delivery_status, attempts, expires_at, verified_at, invalidated_at, created_at
            )
            SELECT
                id,
                contact_target,
                CASE WHEN channel = 'sms' THEN 'whatsapp' ELSE channel END,
                otp_hash,
                purpose,
                provider,
                delivery_status,
                attempts,
                expires_at,
                verified_at,
                invalidated_at,
                created_at
            FROM otp_verifications
            """
        )
        conn.execute("DROP TABLE otp_verifications")
        conn.execute("ALTER TABLE otp_verifications_new RENAME TO otp_verifications")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_otp_target ON otp_verifications(contact_target, purpose)"
        )


def init_database(database_url: str | None = None) -> None:
    """Create all tables and indexes for the configured SQLite or PostgreSQL DB."""
    ensure_private_directories()
    url = database_url or get_database_url()

    if url.startswith("sqlite:///"):
        db_path = _resolve_sqlite_path(url)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        schema_sql = SCHEMA_SQLITE_PATH.read_text(encoding="utf-8")
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.executescript(schema_sql)
            _migrate_sqlite_columns(conn)
            conn.commit()
        return

    if url.startswith("postgresql://") or url.startswith("postgres://"):
        import psycopg

        schema_sql = SCHEMA_POSTGRES_PATH.read_text(encoding="utf-8")
        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(
                    """
                    ALTER TABLE users
                        ADD COLUMN IF NOT EXISTS supabase_uid TEXT UNIQUE;
                    ALTER TABLE otp_verifications
                        ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'email',
                        ADD COLUMN IF NOT EXISTS provider TEXT,
                        ADD COLUMN IF NOT EXISTS delivery_status TEXT NOT NULL DEFAULT 'pending',
                        ADD COLUMN IF NOT EXISTS invalidated_at TIMESTAMPTZ;
                    UPDATE otp_verifications SET channel = 'whatsapp' WHERE channel = 'sms';
                    ALTER TABLE otp_verifications DROP CONSTRAINT IF EXISTS otp_verifications_channel_check;
                    ALTER TABLE otp_verifications
                        ADD CONSTRAINT otp_verifications_channel_check
                        CHECK (channel IN ('email', 'whatsapp'));
                    """
                )
            conn.commit()
        return

    raise ValueError("Unsupported DATABASE_URL scheme. Use sqlite:/// or postgresql://")


if __name__ == "__main__":
    init_database()
    print("Database schema and private storage directories initialized successfully.")
