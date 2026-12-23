"""Database connection helper supporting SQLite (demo) and PostgreSQL.

All database queries in this project must use parameterised placeholders
(`?` in query strings) so SQL injection is impossible. When `DATABASE_URL`
starts with `postgresql://`, placeholders are converted to `%s` for psycopg.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "screening.db"


def get_database_url() -> str:
    """Return the configured DATABASE_URL or default local SQLite path."""
    return os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DB_PATH}")


def _resolve_sqlite_path(database_url: str) -> Path:
    raw = database_url.removeprefix("sqlite:///")
    path = Path(raw)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


class DBConnection:
    """Thin wrapper enforcing parameterised SQL across SQLite and PostgreSQL."""

    def __init__(self, backend: str, raw_conn: Any) -> None:
        self.backend = backend
        self._conn = raw_conn

    def _adapt_sql(self, sql: str) -> str:
        # Convert SQLite `?` placeholders to PostgreSQL `%s` if needed.
        if self.backend == "postgres":
            return sql.replace("?", "%s")
        return sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        """Execute a parameterised SQL statement (INSERT/UPDATE/DELETE/SELECT)."""
        adapted = self._adapt_sql(sql)
        if self.backend == "sqlite":
            return self._conn.execute(adapted, tuple(params))
        cur = self._conn.cursor()
        cur.execute(adapted, tuple(params))
        return cur

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        """Run a SELECT and return one row as a plain dictionary, or None."""
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        if self.backend == "sqlite":
            return dict(row)
        columns = [desc[0] for desc in cur.description]
        return dict(zip(columns, row))

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        """Run a SELECT and return all rows as plain dictionaries."""
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        if self.backend == "sqlite":
            return [dict(r) for r in rows]
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, r)) for r in rows]

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()


@contextmanager
def get_db(database_url: str | None = None) -> Iterator[DBConnection]:
    """Yield a transactional database connection and close it cleanly."""
    url = database_url or get_database_url()

    if url.startswith("sqlite:///"):
        db_path = _resolve_sqlite_path(url)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(db_path, timeout=15.0)
        raw.row_factory = sqlite3.Row
        # SQLite disables foreign-key enforcement per connection unless turned on.
        raw.execute("PRAGMA foreign_keys = ON;")
        db = DBConnection("sqlite", raw)
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            raw.close()
        return

    if url.startswith("postgresql://") or url.startswith("postgres://"):
        import psycopg  # Optional dependency only needed when migrating to Postgres

        raw = psycopg.connect(url)
        db = DBConnection("postgres", raw)
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            raw.close()
        return

    raise ValueError("Unsupported DATABASE_URL scheme. Use sqlite:/// or postgresql://")
