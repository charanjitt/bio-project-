"""Phase 10 tests: Meta WhatsApp Cloud API & Email OTP delivery, Prototype Mode, and security."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from server import app
from src.auth.otp_delivery import OtpDeliveryError, validate_and_normalize_contact
from src.auth.permissions import AuthenticationError
from src.auth.security import to_iso, utc_now
from src.auth.service import (
    authenticate_user,
    bootstrap_admin,
    create_doctor_account,
    register_patient,
    request_password_reset_otp,
    request_patient_otp,
    reset_password_with_otp,
    verify_patient_otp,
)
from src.db.connection import get_db
from src.db.init_db import init_database


@pytest.fixture()
def otp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path | str]:
    db_path = tmp_path / "phase10_wa_otp.db"
    db_url = f"sqlite:///{db_path}"
    storage_dir = tmp_path / "private_storage"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SESSION_SECRET", "phase10-test-secret-key-0123456789")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_MODE", "false")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key_123")
    monkeypatch.setenv("EMAIL_FROM", "VitaScan <noreply@example.com>")
    monkeypatch.setenv("WHATSAPP_PROVIDER", "meta")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "EAAG_test_whatsapp_token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "109876543210")
    monkeypatch.setenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "998877665544")
    monkeypatch.setenv("WHATSAPP_OTP_TEMPLATE_NAME", "otp_verification")
    monkeypatch.setenv("WHATSAPP_OTP_TEMPLATE_LANG", "en_US")
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "60")
    monkeypatch.setenv("OTP_RATE_LIMIT_COUNT", "5")
    monkeypatch.setenv("OTP_MAX_ATTEMPTS", "3")
    init_database(db_url)
    return {"db_url": db_url, "db_path": db_path, "storage_dir": storage_dir}


class _MockHTTPResponse:
    def __init__(self, status_code: int, text: str = "{}") -> None:
        self.status_code = status_code
        self.text = text

    def json(self) -> dict:
        return json.loads(self.text)


def test_valid_whatsapp_number_receives_otp_via_meta_cloud_api(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent_calls: list[dict] = []

    def mock_post(url: str, **kwargs):
        sent_calls.append({"url": url, "kwargs": kwargs})
        return _MockHTTPResponse(200, '{"messages":[{"id":"wamid.HBgMOTE5ODc2NTQzMjEw"}]}')

    monkeypatch.setattr("src.auth.otp_delivery.requests.post", mock_post)

    res = request_patient_otp("+91 98765-43210", database_url=str(otp_env["db_url"]))
    assert res["sent"] is True
    assert res["channel"] == "whatsapp"
    assert res["prototype_mode"] is False
    assert "prototype_otp" not in res
    assert "dev_otp" not in res
    assert "whatsapp number" in res["message"].lower()

    assert len(sent_calls) == 1
    assert sent_calls[0]["url"] == "https://graph.facebook.com/v21.0/109876543210/messages"
    payload = sent_calls[0]["kwargs"]["json"]
    assert payload["messaging_product"] == "whatsapp"
    assert payload["to"] == "919876543210"
    assert payload["type"] == "template"
    assert payload["template"]["name"] == "otp_verification"
    code = payload["template"]["components"][0]["parameters"][0]["text"]
    assert re.fullmatch(r"\d{6}", code)

    # Stored row contains hash only, channel='whatsapp', provider='meta_whatsapp'
    with get_db(str(otp_env["db_url"])) as db:
        row = db.fetchone(
            "SELECT otp_hash, channel, provider, delivery_status FROM otp_verifications WHERE contact_target = ?",
            ("+919876543210",),
        )
    assert row is not None
    assert row["otp_hash"] != code
    assert row["channel"] == "whatsapp"
    assert row["provider"] == "meta_whatsapp"
    assert row["delivery_status"] == "sent"

    assert verify_patient_otp("+919876543210", code, database_url=str(otp_env["db_url"])) is True
    patient = register_patient(
        phone="+919876543210",
        full_name="WhatsApp Patient",
        password="PatientPass123",
        consent_screening=True,
        database_url=str(otp_env["db_url"]),
    )
    assert patient["patient_id"] > 0
    session = authenticate_user("+91 98765 43210", "PatientPass123", database_url=str(otp_env["db_url"]))
    assert session.role == "patient"


def test_optional_twilio_whatsapp_alternative_works(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WHATSAPP_PROVIDER", "twilio")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACtest00000000000000000000000000")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twilio_test_token")
    monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "+14155238886")

    sent_calls: list[dict] = []

    def mock_post(url: str, **kwargs):
        sent_calls.append({"url": url, "kwargs": kwargs})
        return _MockHTTPResponse(201, '{"sid":"SM_WA_123"}')

    monkeypatch.setattr("src.auth.otp_delivery.requests.post", mock_post)

    res = request_patient_otp("+919123456780", database_url=str(otp_env["db_url"]))
    assert res["sent"] is True
    assert res["channel"] == "whatsapp"
    assert res["prototype_mode"] is False
    data = sent_calls[0]["kwargs"]["data"]
    assert data["To"] == "whatsapp:+919123456780"
    assert data["From"] == "whatsapp:+14155238886"
    code = re.search(r"\b(\d{6})\b", data["Body"]).group(1)
    assert verify_patient_otp("+919123456780", code, database_url=str(otp_env["db_url"])) is True


def test_email_otp_continues_working_independently(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent_calls: list[dict] = []

    def mock_post(url: str, **kwargs):
        sent_calls.append({"url": url, "kwargs": kwargs})
        return _MockHTTPResponse(200, '{"id":"email_123"}')

    monkeypatch.setattr("src.auth.otp_delivery.requests.post", mock_post)

    res = request_patient_otp("Asha.Rao@Example.COM", database_url=str(otp_env["db_url"]))
    assert res["sent"] is True
    assert res["channel"] == "email"
    assert res["prototype_mode"] is False
    assert "prototype_otp" not in res
    assert "dev_otp" not in res
    assert sent_calls[0]["url"] == "https://api.resend.com/emails"
    code = re.search(r"\b(\d{6})\b", sent_calls[0]["kwargs"]["json"]["text"]).group(1)
    assert verify_patient_otp("asha.rao@example.com", code, database_url=str(otp_env["db_url"])) is True


def test_invalid_numbers_and_emails_rejected(otp_env: dict) -> None:
    for bad in (
        "8861437514",
        "919876543210",
        "+0123456789",
        "+91123",
        "not-an-email",
        "user@localhost",
        "bad\n@example.com",
        "",
    ):
        with pytest.raises(ValueError):
            validate_and_normalize_contact(bad)
        with pytest.raises(ValueError):
            request_patient_otp(bad, database_url=str(otp_env["db_url"]))


def test_incorrect_expired_and_reused_otp_rejected(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[str] = []
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")
    db_url = str(otp_env["db_url"])

    # Wrong code rejected
    request_patient_otp(
        "+919988776655",
        whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    wrong = "000000" if captured[-1] != "000000" else "111111"
    with pytest.raises(AuthenticationError, match="Invalid or expired verification code"):
        verify_patient_otp("+919988776655", wrong, database_url=db_url)

    # Expired OTP rejected
    with get_db(db_url) as db:
        db.execute(
            "UPDATE otp_verifications SET expires_at = ? WHERE contact_target = ?",
            (to_iso(utc_now() - timedelta(minutes=1)), "+919988776655"),
        )
    with pytest.raises(AuthenticationError, match="expired"):
        verify_patient_otp("+919988776655", captured[-1], database_url=db_url)

    # Single-use: verified OTP cannot be reused
    request_patient_otp(
        "+919988776655",
        whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    valid_code = captured[-1]
    assert verify_patient_otp("+919988776655", valid_code, database_url=db_url) is True
    with pytest.raises(AuthenticationError, match="Invalid or expired"):
        verify_patient_otp("+919988776655", valid_code, database_url=db_url)


def test_resend_invalidates_previous_otp_and_enforces_cooldown_and_rate_limit(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = str(otp_env["db_url"])
    captured: list[str] = []

    request_patient_otp(
        "+919800000001",
        whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    first_code = captured[-1]

    # Cooldown prevents rapid duplicate requests
    with pytest.raises(ValueError, match="Please wait"):
        request_patient_otp(
            "+919800000001",
            whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
            database_url=db_url,
        )

    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")
    request_patient_otp(
        "+919800000001",
        whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
        database_url=db_url,
    )
    second_code = captured[-1]
    if first_code != second_code:
        with pytest.raises(AuthenticationError, match="Invalid or expired"):
            verify_patient_otp("+919800000001", first_code, database_url=db_url)

    # Rate limit blocks 6th request in 15 min
    for _ in range(3):
        request_patient_otp(
            "+919800000001",
            whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
            database_url=db_url,
        )
    with pytest.raises(ValueError, match="Too many OTP requests"):
        request_patient_otp(
            "+919800000001",
            whatsapp_sender=lambda _to, code, _ttl: captured.append(code),
            database_url=db_url,
        )

    assert verify_patient_otp("+919800000001", captured[-1], database_url=db_url) is True


def test_whatsapp_provider_failure_never_claims_success_or_falls_back_to_prototype(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = str(otp_env["db_url"])
    # Even in development mode, if real WhatsApp credentials ARE configured and API fails,
    # it must NOT silently switch to Local Prototype Mode.
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_MODE", "true")
    monkeypatch.setenv("OTP_RESEND_COOLDOWN_SECONDS", "0")

    captured: list[str] = []

    def ok_meta(url: str, **kwargs):
        payload = kwargs["json"]
        captured.append(payload["template"]["components"][0]["parameters"][0]["text"])
        return _MockHTTPResponse(200, '{"messages":[{"id":"wamid.1"}]}')

    monkeypatch.setattr("src.auth.otp_delivery.requests.post", ok_meta)
    request_patient_otp("+919700000001", database_url=db_url)
    first_code = captured[-1]

    # Now fail upstream WhatsApp API with HTTP 500
    monkeypatch.setattr(
        "src.auth.otp_delivery.requests.post",
        lambda url, **kwargs: _MockHTTPResponse(500, '{"error":{"message":"token expired"}}'),
    )
    with TestClient(app) as client:
        resp = client.post("/api/auth/otp/request", json={"contact_target": "+919700000001"})
    assert resp.status_code == 502
    assert "sent" not in resp.json()
    assert "prototype_otp" not in resp.json()

    # Prior working OTP was NOT invalidated by failed resend
    assert verify_patient_otp("+919700000001", first_code, database_url=db_url) is True


def test_local_prototype_mode_works_without_whatsapp_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite:///{tmp_path / 'proto_wa.db'}"
    storage_dir = tmp_path / "private_storage"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRIVATE_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("FILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SESSION_SECRET", "phase10-proto-secret-key-0123456789")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_MODE", "true")
    monkeypatch.setenv("WHATSAPP_PROVIDER", "meta")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "")
    init_database(db_url)

    with TestClient(app) as client:
        resp = client.post("/api/auth/otp/request", json={"contact_target": "+919600000001"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["sent"] is True
    assert body["channel"] == "whatsapp"
    assert body["prototype_mode"] is True
    proto_code = body["prototype_otp"]
    assert re.fullmatch(r"\d{6}", proto_code)
    assert (storage_dir / ".dev_otp.txt").exists()

    assert verify_patient_otp("+919600000001", proto_code, database_url=db_url) is True


def test_production_mode_never_exposes_dev_otp(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_MODE", "true")  # APP_ENV=production overrides DEV_MODE
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "")

    with pytest.raises(OtpDeliveryError):
        request_patient_otp("+919500000001", database_url=str(otp_env["db_url"]))

    assert not (Path(otp_env["storage_dir"]) / ".dev_otp.txt").exists()


def test_non_destructive_sqlite_sms_to_whatsapp_migration_preserves_rows(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_sms.db"
    conn = sqlite3.connect(legacy_db)
    conn.executescript(
        """
        CREATE TABLE otp_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_target TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'email' CHECK (channel IN ('email', 'sms')),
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
        );
        INSERT INTO otp_verifications (contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at)
        VALUES ('+919999999999', 'sms', 'legacyhash', 'register', 'twilio', 'sent', '2099-01-01T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    url = f"sqlite:///{legacy_db}"
    init_database(url)

    with get_db(url) as db:
        migrated = db.fetchall("SELECT * FROM otp_verifications WHERE contact_target = ?", ("+919999999999",))
        # Also verify inserting channel='whatsapp' succeeds without CHECK constraint errors
        db.execute(
            """
            INSERT INTO otp_verifications (contact_target, channel, otp_hash, purpose, provider, delivery_status, expires_at)
            VALUES ('+918888888888', 'whatsapp', 'wahash', 'register', 'meta_whatsapp', 'sent', '2099-01-01T00:00:00+00:00')
            """
        )

    assert len(migrated) == 1
    assert migrated[0]["channel"] == "whatsapp"
    assert migrated[0]["otp_hash"] == "legacyhash"


def test_forgot_and_reset_password_via_whatsapp_and_email_with_security_checks(
    otp_env: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = str(otp_env["db_url"])
    sent_messages: list[dict] = []

    def mock_post(url: str, **kwargs):
        sent_messages.append({"url": url, "kwargs": kwargs})
        if "graph.facebook.com" in url:
            return _MockHTTPResponse(200, '{"messages":[{"id":"wamid.reset1"}]}')
        return _MockHTTPResponse(200, '{"id":"resend.reset1"}')

    monkeypatch.setattr("src.auth.otp_delivery.requests.post", mock_post)

    # Register patient with WhatsApp phone
    request_patient_otp("+919444444444", database_url=db_url)
    reg_code = sent_messages[-1]["kwargs"]["json"]["template"]["components"][0]["parameters"][0]["text"]
    verify_patient_otp("+919444444444", reg_code, database_url=db_url)
    register_patient(
        phone="+919444444444",
        full_name="Reset Tester",
        password="OldPassword123",
        consent_screening=True,
        database_url=db_url,
    )

    # 1. Anti-enumeration: unknown contact returns generic sent=True without sending any real message
    count_before = len(sent_messages)
    with TestClient(app) as client:
        unk = client.post(
            "/api/auth/password-reset/request",
            json={"contact_target": "nonexistent@example.com"},
        )
        assert unk.status_code == 200
        assert unk.json()["sent"] is True
        assert unk.json()["prototype_mode"] is False
        assert "prototype_otp" not in unk.json()
        assert len(sent_messages) == count_before  # zero outbound messages sent

        # 2. Trigger temporary failed-attempt lockout, then reset password via WhatsApp OTP
        for _ in range(5):
            client.post(
                "/api/auth/login",
                json={"identifier": "+919444444444", "password": "WrongPassword1"},
            )

        req_resp = client.post(
            "/api/auth/password-reset/request",
            json={"contact_target": "+919444444444"},
        )
        assert req_resp.status_code == 200
        assert req_resp.json()["channel"] == "whatsapp"
        reset_code = sent_messages[-1]["kwargs"]["json"]["template"]["components"][0]["parameters"][0]["text"]

        # Weak password rejected BEFORE consuming valid OTP
        weak_resp = client.post(
            "/api/auth/password-reset/confirm",
            json={"contact_target": "+919444444444", "otp_code": reset_code, "new_password": "123"},
        )
        assert weak_resp.status_code == 400

        # Same-as-old password rejected
        same_resp = client.post(
            "/api/auth/password-reset/confirm",
            json={"contact_target": "+919444444444", "otp_code": reset_code, "new_password": "OldPassword123"},
        )
        assert same_resp.status_code == 400

        # Valid reset succeeds, clears brute-force lockout, consumes OTP
        ok_resp = client.post(
            "/api/auth/password-reset/confirm",
            json={"contact_target": "+919444444444", "otp_code": reset_code, "new_password": "NewStrongPass456"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["reset"] is True

        # Replaying the same reset OTP fails
        replay_resp = client.post(
            "/api/auth/password-reset/confirm",
            json={"contact_target": "+919444444444", "otp_code": reset_code, "new_password": "AnotherPass789"},
        )
        assert replay_resp.status_code == 401

        # Old password rejected, new password succeeds cleanly
        assert client.post(
            "/api/auth/login",
            json={"identifier": "+919444444444", "password": "OldPassword123"},
        ).status_code == 401
        assert client.post(
            "/api/auth/login",
            json={"identifier": "+919444444444", "password": "NewStrongPass456"},
        ).status_code == 200

    # 3. Expired doctor cannot reset password via OTP
    bootstrap_admin(
        email="verif_reset@bitm.edu",
        full_name="Verif Officer",
        password="AdminPass123",
        admin_subrole="verification_admin",
        database_url=db_url,
    )
    verif_s = authenticate_user("verif_reset@bitm.edu", "AdminPass123", database_url=db_url)
    doc = create_doctor_account(
        verif_s,
        full_name="Dr. Locked",
        council_reg_number="KMC-88990",
        email="doc_locked@hospital.org",
        database_url=db_url,
    )
    with get_db(db_url) as db:
        db.execute(
            "UPDATE users SET is_locked = 1, locked_reason = 'account_expired' WHERE id = ?",
            (doc["doctor_user_id"],),
        )
    before_doc = len(sent_messages)
    doc_reset = request_password_reset_otp("doc_locked@hospital.org", database_url=db_url)
    assert doc_reset["sent"] is True
    assert len(sent_messages) == before_doc  # locked doctor does NOT receive a reset OTP
    with pytest.raises(AuthenticationError):
        reset_password_with_otp("doc_locked@hospital.org", "123456", "BrandNewPass999", database_url=db_url)
