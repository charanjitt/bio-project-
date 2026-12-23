"""Supabase Authentication (GoTrue REST API) integration with zero-trust RBAC linking."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

import requests

from src.config import Settings

logger = logging.getLogger("vitascan.supabase_auth")


class SupabaseAuthError(Exception):
    """Raised when Supabase Auth rejects credentials or is unreachable."""


def is_supabase_configured(settings: Settings) -> bool:
    """Return True when Supabase Auth should handle authentication requests."""
    if settings.auth_provider == "local":
        return False
    return bool(settings.supabase_url and settings.supabase_anon_key)


def _headers(api_key: str, bearer: str | None = None) -> dict[str, str]:
    hdrs = {
        "apikey": api_key,
        "Content-Type": "application/json",
    }
    if bearer:
        hdrs["Authorization"] = f"Bearer {bearer}"
    return hdrs


def _extract_error_message(resp: requests.Response, fallback: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            msg = data.get("msg") or data.get("error_description") or data.get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
    except ValueError:
        pass
    return fallback


def supabase_sign_up_user(
    *,
    email: str | None,
    phone: str | None,
    password: str,
    full_name: str,
    settings: Settings,
) -> str:
    """Register or provision a verified user in Supabase Auth and return their UUID.

    When SUPABASE_SERVICE_ROLE_KEY is configured, uses the Admin API with
    email_confirm/phone_confirm=True because the patient already verified their OTP
    (or the doctor was physically verified by Verification Admin).
    """
    base = settings.supabase_url.rstrip("/")
    metadata = {"full_name": full_name.strip()}

    if settings.supabase_service_role_key:
        payload: dict[str, Any] = {
            "password": password,
            "user_metadata": metadata,
        }
        if email:
            payload["email"] = email
            payload["email_confirm"] = True
        if phone:
            payload["phone"] = phone
            payload["phone_confirm"] = True
        try:
            resp = requests.post(
                f"{base}/auth/v1/admin/users",
                headers=_headers(
                    settings.supabase_service_role_key,
                    bearer=settings.supabase_service_role_key,
                ),
                json=payload,
                timeout=10,
            )
        except requests.RequestException as exc:
            logger.warning("Supabase admin signup request failed: %s", type(exc).__name__)
            raise SupabaseAuthError("Unable to reach Supabase authentication service.") from exc

        if resp.status_code not in (200, 201):
            detail = _extract_error_message(resp, "Could not register account with Supabase.")
            raise SupabaseAuthError(detail)

        data = resp.json()
        uid = data.get("id")
        if not uid:
            raise SupabaseAuthError("Supabase did not return a user ID.")
        return str(uid)

    # Public signup fallback when only SUPABASE_ANON_KEY is provided
    signup_payload: dict[str, Any] = {
        "password": password,
        "data": metadata,
    }
    if email:
        signup_payload["email"] = email
    elif phone:
        signup_payload["phone"] = phone
    else:
        raise ValueError("Email or phone is required for Supabase signup.")

    try:
        resp = requests.post(
            f"{base}/auth/v1/signup",
            headers=_headers(settings.supabase_anon_key),
            json=signup_payload,
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Supabase signup request failed: %s", type(exc).__name__)
        raise SupabaseAuthError("Unable to reach Supabase authentication service.") from exc

    if resp.status_code not in (200, 201):
        detail = _extract_error_message(resp, "Could not register account with Supabase.")
        raise SupabaseAuthError(detail)

    data = resp.json()
    uid = (data.get("user") or {}).get("id") or data.get("id")
    if not uid:
        raise SupabaseAuthError("Supabase did not return a user ID.")
    return str(uid)


def supabase_sign_in_password(
    *,
    email: str | None = None,
    phone: str | None = None,
    password: str,
    settings: Settings,
) -> dict[str, Any]:
    """Verify email/phone + password with Supabase Auth token endpoint."""
    base = settings.supabase_url.rstrip("/")
    payload: dict[str, str] = {"password": password}
    if email:
        payload["email"] = email
    elif phone:
        payload["phone"] = phone
    else:
        raise SupabaseAuthError("Email or phone is required.")

    try:
        resp = requests.post(
            f"{base}/auth/v1/token?grant_type=password",
            headers=_headers(settings.supabase_anon_key),
            json=payload,
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Supabase password login failed: %s", type(exc).__name__)
        raise SupabaseAuthError("Unable to reach Supabase authentication service.") from exc

    if resp.status_code != 200:
        raise SupabaseAuthError("Invalid credentials.")

    data = resp.json()
    if not isinstance(data, dict) or not data.get("access_token") or not (data.get("user") or {}).get("id"):
        raise SupabaseAuthError("Invalid response from Supabase authentication service.")
    return data


def supabase_verify_access_token(access_token: str, settings: Settings) -> dict[str, Any]:
    """Verify a Supabase JWT/access token server-side via /auth/v1/user."""
    cleaned = (access_token or "").strip()
    if not cleaned:
        raise SupabaseAuthError("Missing Supabase access token.")

    base = settings.supabase_url.rstrip("/")
    try:
        resp = requests.get(
            f"{base}/auth/v1/user",
            headers=_headers(settings.supabase_anon_key, bearer=cleaned),
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Supabase token verification failed: %s", type(exc).__name__)
        raise SupabaseAuthError("Unable to verify Supabase session.") from exc

    if resp.status_code != 200:
        raise SupabaseAuthError("Invalid or expired Supabase session token.")

    data = resp.json()
    if not isinstance(data, dict) or not data.get("id"):
        raise SupabaseAuthError("Invalid Supabase user payload.")
    return data


def supabase_admin_update_password(
    *,
    supabase_uid: str,
    new_password: str,
    settings: Settings,
) -> None:
    """Sync a password change or reset into Supabase Auth (requires service role key)."""
    if not settings.supabase_service_role_key or not supabase_uid:
        return
    base = settings.supabase_url.rstrip("/")
    try:
        resp = requests.put(
            f"{base}/auth/v1/admin/users/{supabase_uid}",
            headers=_headers(
                settings.supabase_service_role_key,
                bearer=settings.supabase_service_role_key,
            ),
            json={"password": new_password},
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Supabase password sync failed: %s", type(exc).__name__)
        raise SupabaseAuthError("Unable to sync password update with Supabase.") from exc

    if resp.status_code not in (200, 201):
        raise SupabaseAuthError("Could not update password in Supabase Auth.")


def supabase_google_oauth_url(*, redirect_to: str, settings: Settings) -> str:
    """Return the Supabase Google OAuth authorize URL for browser redirects."""
    if not is_supabase_configured(settings) or not settings.supabase_google_oauth_enabled:
        raise SupabaseAuthError("Google Sign-In via Supabase is not enabled.")
    base = settings.supabase_url.rstrip("/")
    qs = urlencode({"provider": "google", "redirect_to": redirect_to})
    return f"{base}/auth/v1/authorize?{qs}"
