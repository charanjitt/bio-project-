"""Pytest fixtures providing an isolated SQLite database, upload dir, and JWT secret."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Create a FastAPI TestClient backed by temporary SQLite and storage directories."""
    data_dir = tmp_path / "data"
    model_dir = tmp_path / "models"
    monkeypatch.setenv("VITAMIN_AI_DATA_DIR", str(data_dir))
    monkeypatch.setenv("VITAMIN_AI_DB_PATH", str(data_dir / "test_vitamin.db"))
    monkeypatch.setenv("VITAMIN_AI_UPLOAD_DIR", str(data_dir / "uploads"))
    monkeypatch.setenv("VITAMIN_AI_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("VITAMIN_AI_JWT_SECRET", "test-only-jwt-secret-key-0123456789")

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def clinician_headers(client: TestClient) -> dict[str, str]:
    """Register a clinician user and return Authorization bearer headers."""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "clinician@vitascan.test",
            "full_name": "Dr. Meera Sen",
            "password": "StrongPassword123",
            "role": "clinician",
        },
    )
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
