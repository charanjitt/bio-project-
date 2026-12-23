"""Phase 11 tests: Supabase Auth integration, OAuth consent enforcement, and safe local fallback."""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from server import app
from src.auth.permissions import AuthenticationError
from src.auth.security import to_iso, utc_now
from src.auth.service import (
    authenticate_user,
    bootstrap_admin,
    change_password,
    create_doctor_account,
    register_patient,
    request_password_reset_otp,
    request_patient_otp,
    reset_password_with_otp,
    verify_patient_otp,
)
from src.auth.supabase_auth import is_supabase_configured
from src.config import get_settings
from src.db.connection import get_db
from src.db.init_db import init_database


class _MockHTTPResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


@pytest.fixture()
def supabase_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    db_url = f"sqlite:///{tmp_path / 'supabase_auth.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SESSION_SECRET", "phase11-supabase-secret-key-0123456789")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_MODE", "true")
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")
    monkeypatch.setenv("AUTH_PROVIDER", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://demo-project.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-key-secret")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role-secret")
    monkeypatch.setenv("SUPABASE_GOOGLE_OAUTH_ENABLED", "true")
    init_database(db_url)
    return {"db_url": db_url}


def test_local_fallback_when_supabase_keys_are_placeholders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite:///{tmp_path / 'fallback.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SESSION_SECRET", "phase11-fallback-secret-0123456789")
    monkeypatch.setenv("AUTH_PROVIDER", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "replace-with-supabase-project-url")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "replace-with-supabase-anon-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "replace-with-supabase-service-role-key")
    init_database(db_url)

    settings = get_settings()
    assert is_supabase_configured(settings) is False

    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["auth_mode"] == "local_fallback"
        assert cfg["supabase_google_oauth_enabled"] is False


def test_supabase_signup_login_password_sync_and_lockout(
    supabase_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = supabase_env["db_url"]
    sb_users: dict[str, dict] = {}
    calls: list[str] = []

    def mock_request(method: str, url: str, **kwargs):
        calls.append(f"{method} {url}")
        body = kwargs.get("json") or {}
        if url.endswith("/auth/v1/admin/users") and method == "POST":
            uid = f"sb-uid-{len(sb_users) + 1}"
            sb_users[uid] = {
                "id": uid,
                "email": body.get("email"),
                "phone": body.get("phone"),
                "password": body["password"],
                "full_name": (body.get("user_metadata") or {}).get("full_name", ""),
            }
            return _MockHTTPResponse(201, {"id": uid, "email": body.get("email")})

        if "/auth/v1/admin/users/" in url and method == "PUT":
            uid = url.rsplit("/", 1)[-1]
            if uid in sb_users:
                sb_users[uid]["password"] = body["password"]
                return _MockHTTPResponse(200, {"id": uid})
            return _MockHTTPResponse(404, {"msg": "User not found"})

        if "/auth/v1/token?grant_type=password" in url and method == "POST":
            for uid, rec in sb_users.items():
                if (body.get("email") and rec["email"] == body["email"]) or (
                    body.get("phone") and rec["phone"] == body["phone"]
                ):
                    if rec["password"] == body["password"]:
                        return _MockHTTPResponse(
                            200,
                            {"access_token": f"tok-{uid}", "user": {"id": uid, "email": rec["email"]}},
                        )
            return _MockHTTPResponse(400, {"error_description": "Invalid login credentials"})

        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    monkeypatch.setattr("src.auth.supabase_auth.requests.post", lambda u, **kw: mock_request("POST", u, **kw))
    monkeypatch.setattr("src.auth.supabase_auth.requests.put", lambda u, **kw: mock_request("PUT", u, **kw))

    otp = request_patient_otp("sbpat@example.com", database_url=db_url)
    verify_patient_otp("sbpat@example.com", otp["prototype_otp"], database_url=db_url)
    reg = register_patient(
        email="sbpat@example.com",
        full_name="Supabase Patient",
        password="PatientPass123",
        consent_screening=True,
        database_url=db_url,
    )
    assert reg["patient_id"] > 0

    with get_db(db_url) as db:
        row = db.fetchone("SELECT supabase_uid FROM users WHERE id = ?", (reg["user_id"],))
    assert row["supabase_uid"] == "sb-uid-1"

    # Correct password verifies through Supabase token endpoint
    sess = authenticate_user("sbpat@example.com", "PatientPass123", database_url=db_url)
    assert sess.role == "patient"

    # Wrong password rejected without leaking Supabase details
    with pytest.raises(AuthenticationError, match="Invalid credentials"):
        authenticate_user("sbpat@example.com", "WrongPass999", database_url=db_url)

    # Reset password syncs new password to Supabase Admin endpoint
    reset_otp = request_password_reset_otp("sbpat@example.com", database_url=db_url)
    reset_password_with_otp(
        "sbpat@example.com",
        reset_otp["prototype_otp"],
        "UpdatedPass456",
        database_url=db_url,
    )
    assert sb_users["sb-uid-1"]["password"] == "UpdatedPass456"
    assert authenticate_user("sbpat@example.com", "UpdatedPass456", database_url=db_url).role == "patient"

    # Public config exposes auth_mode='supabase' without leaking API secrets
    with TestClient(app) as client:
        cfg_resp = client.get("/api/config")
        assert cfg_resp.status_code == 200
        cfg = cfg_resp.json()
        assert cfg["auth_mode"] == "supabase"
        assert cfg["supabase_google_oauth_enabled"] is True
        assert "anon-key-secret" not in cfg_resp.text
        assert "service-role-secret" not in cfg_resp.text


def test_supabase_google_oauth_requires_consent_and_respects_doctor_expiry(
    supabase_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = supabase_env["db_url"]
    token_map = {
        "tok-google-new": {
            "id": "sb-google-1",
            "email": "new.google@example.com",
            "user_metadata": {"full_name": "Google User"},
        },
        "tok-google-doc": {
            "id": "sb-doc-1",
            "email": "doc.oauth@hospital.org",
            "user_metadata": {"full_name": "Dr. OAuth"},
        },
    }

    def mock_get(url: str, **kwargs):
        auth = (kwargs.get("headers") or {}).get("Authorization", "")
        tok = auth.replace("Bearer ", "").strip()
        if url.endswith("/auth/v1/user") and tok in token_map:
            return _MockHTTPResponse(200, token_map[tok])
        return _MockHTTPResponse(401, {"msg": "Invalid JWT"})

    monkeypatch.setattr("src.auth.supabase_auth.requests.get", mock_get)
    monkeypatch.setattr(
        "src.auth.supabase_auth.requests.post",
        lambda u, **kw: _MockHTTPResponse(201, {"id": "sb-doc-1", "email": (kw.get("json") or {}).get("email")}),
    )

    with TestClient(app) as client:
        # 1. Invalid Supabase token rejected
        bad = client.post("/api/auth/supabase/session", json={"access_token": "forged-token"})
        assert bad.status_code == 401

        # 2. Brand-new Google OAuth user must give explicit screening consent first
        first = client.post("/api/auth/supabase/session", json={"access_token": "tok-google-new"})
        assert first.status_code == 200
        assert first.json()["status"] == "needs_consent"
        assert "vitascan_session" not in client.cookies

        no_consent = client.post(
            "/api/auth/supabase/complete-oauth",
            json={
                "access_token": "tok-google-new",
                "full_name": "Google User",
                "consent_screening": False,
            },
        )
        assert no_consent.status_code == 400

        done = client.post(
            "/api/auth/supabase/complete-oauth",
            json={
                "access_token": "tok-google-new",
                "full_name": "Google User",
                "consent_screening": True,
                "consent_training_images": False,
            },
        )
        assert done.status_code == 200
        assert done.json()["role"] == "patient"
        assert "vitascan_session" in client.cookies

        # Subsequent login exchanges token directly for session cookie
        client.cookies.clear()
        returning = client.post("/api/auth/supabase/session", json={"access_token": "tok-google-new"})
        assert returning.status_code == 200
        assert returning.json()["status"] == "authenticated"
        assert returning.json()["user"]["role"] == "patient"

        # 3. Expired doctor cannot sign in via Supabase OAuth either
        bootstrap_admin(
            email="verif_sb@example.org",
            full_name="Verif",
            password="AdminPass123",
            admin_subrole="verification_admin",
            database_url=db_url,
        )
        verif_s = authenticate_user("verif_sb@example.org", "AdminPass123", database_url=db_url)
        doc = create_doctor_account(
            verif_s,
            full_name="Dr. OAuth",
            council_reg_number="KMC-SB-100",
            email="doc.oauth@hospital.org",
            database_url=db_url,
        )
        with get_db(db_url) as db:
            db.execute(
                "UPDATE users SET expires_on = ? WHERE id = ?",
                (to_iso(utc_now() - timedelta(days=1)), doc["doctor_user_id"]),
            )
        expired_resp = client.post("/api/auth/supabase/session", json={"access_token": "tok-google-doc"})
        assert expired_resp.status_code == 401


def test_non_destructive_sqlite_users_migration_adds_supabase_uid(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_users.db"
    conn = sqlite3.connect(legacy_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            phone TEXT UNIQUE,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('patient', 'doctor', 'admin')),
            admin_subrole TEXT,
            is_verified INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            is_locked INTEGER NOT NULL DEFAULT 0,
            locked_reason TEXT,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            preferred_language TEXT NOT NULL DEFAULT 'en',
            council_reg_number TEXT UNIQUE,
            verified_by INTEGER,
            verified_on TEXT,
            expires_on TEXT,
            encrypted_doc_path TEXT,
            last_login_at TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        INSERT INTO users (email, full_name, password_hash, role, is_verified)
        VALUES ('existing@example.com', 'Existing Patient', 'hash123', 'patient', 1);
        """
    )
    conn.commit()
    conn.close()

    url = f"sqlite:///{legacy_db}"
    init_database(url)

    with get_db(url) as db:
        cols = {row["name"] for row in db.fetchall("PRAGMA table_info(users)")}
        preserved = db.fetchall("SELECT * FROM users WHERE email = ?", ("existing@example.com",))

    assert "supabase_uid" in cols
    assert len(preserved) == 1
    assert preserved[0]["full_name"] == "Existing Patient"
