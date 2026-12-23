"""Application configuration loaded dynamically from environment variables."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    """Runtime settings read from .env / environment variables (never hard-coded)."""

    app_env: str
    auth_provider: str
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    supabase_google_oauth_enabled: bool
    database_url: str
    private_storage_dir: Path
    session_secret: str
    session_expiry_minutes: int
    max_login_attempts: int
    lockout_minutes: int
    otp_expiry_minutes: int
    otp_max_attempts: int
    otp_resend_cooldown_seconds: int
    otp_rate_limit_count: int
    resend_api_key: str
    email_from: str
    whatsapp_provider: str
    whatsapp_access_token: str
    whatsapp_phone_number_id: str
    whatsapp_business_account_id: str
    whatsapp_otp_template_name: str
    whatsapp_otp_template_lang: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_from_number: str
    doctor_validity_days: int
    retention_days: int
    retention_notice_days: int
    anthropic_api_key: str
    anthropic_model: str
    dev_mode: bool


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _clean_secret(value: str | None) -> str:
    raw = (value or "").strip()
    if raw.startswith("replace-with-"):
        return ""
    return raw


# Fallback ephemeral secret only when SESSION_SECRET is unset in local tests/dev.
_EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)


def get_settings() -> Settings:
    """Build current settings from environment variables."""
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    if app_env not in {"development", "production"}:
        app_env = "production"

    # Production strictly disables dev_mode regardless of DEV_MODE flag
    dev_mode = False if app_env == "production" else _parse_bool(os.getenv("DEV_MODE"), default=True)

    db_url = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'screening.db'}")
    storage_raw = os.getenv("PRIVATE_STORAGE_DIR", str(BASE_DIR / "private_storage"))
    storage_dir = Path(storage_raw)
    if not storage_dir.is_absolute():
        storage_dir = BASE_DIR / storage_dir

    session_secret = _clean_secret(os.getenv("SESSION_SECRET"))
    if not session_secret:
        if not dev_mode:
            raise RuntimeError(
                "SESSION_SECRET environment variable must be set in production / when DEV_MODE=false."
            )
        session_secret = _EPHEMERAL_DEV_SECRET

    return Settings(
        app_env=app_env,
        auth_provider=(os.getenv("AUTH_PROVIDER", "supabase").strip().lower() or "supabase"),
        supabase_url=_clean_secret(os.getenv("SUPABASE_URL")).rstrip("/"),
        supabase_anon_key=_clean_secret(os.getenv("SUPABASE_ANON_KEY")),
        supabase_service_role_key=_clean_secret(os.getenv("SUPABASE_SERVICE_ROLE_KEY")),
        supabase_google_oauth_enabled=_parse_bool(os.getenv("SUPABASE_GOOGLE_OAUTH_ENABLED"), default=False),
        database_url=db_url,
        private_storage_dir=storage_dir,
        session_secret=session_secret,
        session_expiry_minutes=int(os.getenv("SESSION_EXPIRY_MINUTES", "60")),
        max_login_attempts=int(os.getenv("MAX_LOGIN_ATTEMPTS", "5")),
        lockout_minutes=int(os.getenv("LOCKOUT_MINUTES", "15")),
        otp_expiry_minutes=int(os.getenv("OTP_EXPIRY_MINUTES", "10")),
        otp_max_attempts=int(os.getenv("OTP_MAX_ATTEMPTS", "3")),
        otp_resend_cooldown_seconds=int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60")),
        otp_rate_limit_count=int(os.getenv("OTP_RATE_LIMIT_COUNT", "5")),
        resend_api_key=_clean_secret(os.getenv("RESEND_API_KEY")),
        email_from=os.getenv("EMAIL_FROM", "").strip(),
        whatsapp_provider=os.getenv("WHATSAPP_PROVIDER", "meta").strip().lower(),
        whatsapp_access_token=_clean_secret(os.getenv("WHATSAPP_ACCESS_TOKEN")),
        whatsapp_phone_number_id=_clean_secret(os.getenv("WHATSAPP_PHONE_NUMBER_ID")),
        whatsapp_business_account_id=_clean_secret(os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID")),
        whatsapp_otp_template_name=_clean_secret(os.getenv("WHATSAPP_OTP_TEMPLATE_NAME")),
        whatsapp_otp_template_lang=os.getenv("WHATSAPP_OTP_TEMPLATE_LANG", "en_US").strip() or "en_US",
        twilio_account_sid=_clean_secret(os.getenv("TWILIO_ACCOUNT_SID")),
        twilio_auth_token=_clean_secret(os.getenv("TWILIO_AUTH_TOKEN")),
        twilio_from_number=_clean_secret(
            os.getenv("TWILIO_WHATSAPP_FROM") or os.getenv("TWILIO_FROM_NUMBER")
        ),
        doctor_validity_days=int(os.getenv("DOCTOR_VALIDITY_DAYS", "180")),
        retention_days=int(os.getenv("RETENTION_DAYS", "180")),
        retention_notice_days=int(os.getenv("RETENTION_NOTICE_DAYS", "30")),
        anthropic_api_key=_clean_secret(os.getenv("ANTHROPIC_API_KEY")),
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "").strip(),
        dev_mode=dev_mode,
    )
