"""Cryptographic helpers for passwords, OTPs, and signed session tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt


def utc_now() -> datetime:
    """Return current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    """Format a UTC datetime as an ISO-8601 string ending in Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(value: str | datetime) -> datetime:
    """Parse an ISO-8601 string or datetime into a UTC-aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def hash_password(plain_password: str) -> str:
    """Hash a password with bcrypt and a fresh random salt."""
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Ensure passwords meet basic clinical security standards and bcrypt limits."""
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if len(password.encode("utf-8")) > 72:
        return False, "Password must not exceed 72 bytes."
    if not any(ch.isupper() for ch in password):
        return False, "Password must include at least one uppercase letter."
    if not any(ch.islower() for ch in password):
        return False, "Password must include at least one lowercase letter."
    if not any(ch.isdigit() for ch in password):
        return False, "Password must include at least one number."
    return True, "OK"


def generate_temporary_password(length: int = 12) -> str:
    """Generate a random temporary password for admin-created doctor accounts."""
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    symbol = secrets.choice("!@#$%^&*")
    pool = string.ascii_letters + string.digits + "!@#$%^&*"
    rest = [secrets.choice(pool) for _ in range(max(length - 4, 4))]
    chars = [upper, lower, digit, symbol, *rest]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def generate_otp_code() -> str:
    """Generate a 6-digit numeric OTP using a cryptographically secure generator."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(contact_target: str, otp_code: str, secret: str) -> str:
    """Hash an OTP bound to the contact target using HMAC-SHA256."""
    payload = f"{contact_target.strip().lower()}:{otp_code.strip()}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_otp_hash(contact_target: str, otp_code: str, stored_hash: str, secret: str) -> bool:
    """Constant-time comparison of an OTP attempt against its stored hash."""
    candidate = hash_otp(contact_target, otp_code, secret)
    return hmac.compare_digest(candidate, stored_hash)


@dataclass(frozen=True)
class AuthSession:
    """Authenticated session object derived from a signed token and DB check."""

    token: str
    user_id: int
    role: str
    admin_subrole: str | None
    preferred_language: str
    must_change_password: bool
    expires_at: datetime


def create_session_token(
    *,
    user_id: int,
    role: str,
    admin_subrole: str | None,
    secret: str,
    expiry_minutes: int,
) -> tuple[str, datetime]:
    """Create an HMAC-SHA256 signed session token with explicit expiration."""
    expires_dt = utc_now() + timedelta(minutes=expiry_minutes)
    payload = {
        "uid": user_id,
        "role": role,
        "sub": admin_subrole,
        "exp": int(expires_dt.timestamp()),
        "nonce": secrets.token_hex(8),
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw_bytes).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}", expires_dt


def decode_session_token(token: str, secret: str) -> dict[str, object] | None:
    """Verify signature and expiry of a session token; return payload or None."""
    if not token or "." not in token:
        return None
    try:
        b64_payload, provided_sig = token.split(".", 1)
        expected_sig = hmac.new(
            secret.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(b64_payload.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) <= int(utc_now().timestamp()):
            return None
        return payload
    except (ValueError, json.JSONDecodeError):
        return None
