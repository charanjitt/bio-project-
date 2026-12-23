"""Audit logging service for security, access-control, and admin actions.

Important privacy rule: never write names, emails, phones, passwords, OTPs,
or medical images into `audit_log`. Store only IDs and non-PII action metadata.
"""

from __future__ import annotations

import json
from typing import Any

from src.db.connection import DBConnection


def log_audit_event(
    db: DBConnection,
    *,
    actor_user_id: int | None,
    actor_role: str,
    action: str,
    target_table: str | None = None,
    target_record_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Insert a non-PII audit entry using parameterised SQL."""
    details_json = json.dumps(details or {}, sort_keys=True)
    db.execute(
        """
        INSERT INTO audit_log (
            actor_user_id, actor_role, action, target_table, target_record_id, details_json
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (actor_user_id, actor_role, action, target_table, target_record_id, details_json),
    )
