"""Transactional Email (Resend) & Official WhatsApp Business OTP delivery service."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from pathlib import Path

import requests

from src.config import Settings

logger = logging.getLogger("vitascan.otp")

# Strict email format (no whitespace/control characters to prevent header injection)
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
# E.164 international phone format: '+' followed by country code (1-9) and 7-14 digits
_E164_PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")

EmailSenderFn = Callable[[str, str, int], None]
WhatsappSenderFn = Callable[[str, str, int], None]


class OtpDeliveryError(Exception):
    """Raised when the email or WhatsApp provider fails or is misconfigured."""


def validate_and_normalize_contact(raw_target: str | None) -> tuple[str, str]:
    """Validate an email address or E.164 mobile/WhatsApp number with country code.

    Returns:
        (normalized_contact, channel) where channel is 'email' or 'whatsapp'.
    """
    cleaned = (raw_target or "").strip()
    if not cleaned:
        raise ValueError("Please enter an email address or WhatsApp number with country code.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError("Invalid characters in contact details.")

    if "@" in cleaned:
        email = cleaned.lower()
        if len(email) > 254 or not _EMAIL_RE.match(email):
            raise ValueError("Please enter a valid email address (e.g. name@example.com).")
        return email, "email"

    # Normalize common formatting characters (spaces, hyphens, parentheses)
    phone = re.sub(r"[\s\-()]+", "", cleaned)
    if not _E164_PHONE_RE.match(phone):
        raise ValueError(
            "Please enter a valid WhatsApp mobile number including country code (e.g. +919876543210)."
        )
    return phone, "whatsapp"


def format_whatsapp_otp_message(otp_code: str, expires_minutes: int) -> str:
    """Format the standard WhatsApp OTP verification message."""
    return (
        f"Your verification OTP is {otp_code}.\n\n"
        f"This code is valid for {expires_minutes} minutes.\n\n"
        "Do not share this code with anyone."
    )


def send_email_otp_resend(
    to_email: str,
    otp_code: str,
    *,
    expires_minutes: int,
    api_key: str,
    email_from: str,
) -> None:
    """Send a 6-digit OTP email via Resend transactional API."""
    if not api_key or not email_from:
        raise OtpDeliveryError("Email delivery provider is not configured.")

    payload = {
        "from": email_from,
        "to": [to_email],
        "subject": "Your Vitamin Screening Verification Code",
        "text": (
            f"Your verification code is {otp_code}. "
            f"It expires in {expires_minutes} minutes. Do not share this code with anyone."
        ),
        "html": (
            "<p>Your verification code for the <strong>Vitamin Screening Aid</strong> is:</p>"
            f"<p style='font-size:24px;font-weight:bold;letter-spacing:4px;'>{otp_code}</p>"
            f"<p>This code is valid for {expires_minutes} minutes. Never share it with anyone.</p>"
        ),
    }

    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Resend email request failed: %s", type(exc).__name__)
        raise OtpDeliveryError("Unable to reach email service. Please try again shortly.") from exc

    if resp.status_code not in (200, 201):
        logger.warning("Resend API returned status %s", resp.status_code)
        raise OtpDeliveryError("Could not send verification email. Please verify your email address.")

    try:
        data = resp.json()
    except ValueError as exc:
        raise OtpDeliveryError("Invalid response from email service.") from exc

    if not isinstance(data, dict) or not data.get("id"):
        raise OtpDeliveryError("Email service did not confirm delivery.")


def send_whatsapp_otp_meta(
    to_phone: str,
    otp_code: str,
    *,
    expires_minutes: int,
    access_token: str,
    phone_number_id: str,
    template_name: str = "",
    template_lang: str = "en_US",
) -> None:
    """Send a 6-digit OTP via Meta WhatsApp Business Cloud API.

    Uses an approved authentication message template when configured via
    WHATSAPP_OTP_TEMPLATE_NAME, or formatted session text otherwise.
    """
    if not access_token or not phone_number_id:
        raise OtpDeliveryError("WhatsApp Cloud API credentials are not configured.")

    wa_recipient = to_phone.lstrip("+")
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"

    if template_name:
        payload: dict = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": wa_recipient,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": template_lang or "en_US"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": otp_code}],
                    }
                ],
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": wa_recipient,
            "type": "text",
            "text": {
                "preview_url": False,
                "body": format_whatsapp_otp_message(otp_code, expires_minutes),
            },
        }

    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Meta WhatsApp API request failed: %s", type(exc).__name__)
        raise OtpDeliveryError(
            "Unable to reach WhatsApp service. Please try again shortly."
        ) from exc

    if resp.status_code not in (200, 201):
        logger.warning("Meta WhatsApp API returned status %s", resp.status_code)
        raise OtpDeliveryError(
            "Could not send WhatsApp OTP. Please check the WhatsApp number and provider configuration."
        )

    try:
        data = resp.json()
    except ValueError as exc:
        raise OtpDeliveryError("Invalid response from WhatsApp service.") from exc

    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not messages or not messages[0].get("id"):
        raise OtpDeliveryError("WhatsApp service did not accept the message request.")


def send_whatsapp_otp_twilio(
    to_phone: str,
    otp_code: str,
    *,
    expires_minutes: int,
    account_sid: str,
    auth_token: str,
    from_whatsapp_number: str,
) -> None:
    """Alternative: send a 6-digit OTP via Twilio WhatsApp Business API."""
    if not account_sid or not auth_token or not from_whatsapp_number:
        raise OtpDeliveryError("Twilio WhatsApp credentials are not configured.")

    clean_from = from_whatsapp_number.replace("whatsapp:", "").strip()
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    body = format_whatsapp_otp_message(otp_code, expires_minutes)

    try:
        resp = requests.post(
            url,
            auth=(account_sid, auth_token),
            data={
                "To": f"whatsapp:{to_phone}",
                "From": f"whatsapp:{clean_from}",
                "Body": body,
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning("Twilio WhatsApp request failed: %s", type(exc).__name__)
        raise OtpDeliveryError(
            "Unable to reach Twilio WhatsApp service. Please try again shortly."
        ) from exc

    if resp.status_code not in (200, 201):
        logger.warning("Twilio WhatsApp API returned status %s", resp.status_code)
        raise OtpDeliveryError(
            "Could not send WhatsApp OTP. Please check the WhatsApp number and Twilio configuration."
        )

    try:
        data = resp.json()
    except ValueError as exc:
        raise OtpDeliveryError("Invalid response from Twilio WhatsApp service.") from exc

    if not isinstance(data, dict) or not data.get("sid"):
        raise OtpDeliveryError("Twilio WhatsApp service did not accept the message request.")


def _write_local_dev_otp_sink(settings: Settings, channel: str, target: str, otp_code: str) -> None:
    """Store local-only test OTP in private_storage/.dev_otp.txt (ONLY in development mode).

    Never called in production, never logged to stdout, and never returned over HTTP
    when real delivery providers are used.
    """
    settings.private_storage_dir.mkdir(parents=True, exist_ok=True)
    sink: Path = settings.private_storage_dir / ".dev_otp.txt"
    sink.write_text(f"channel={channel} target={target} otp={otp_code}\n", encoding="utf-8")
    try:
        os.chmod(sink, 0o600)
    except OSError:
        pass


def deliver_otp(
    *,
    contact_target: str,
    channel: str,
    otp_code: str,
    expires_minutes: int,
    settings: Settings,
    email_sender: EmailSenderFn | None = None,
    whatsapp_sender: WhatsappSenderFn | None = None,
) -> tuple[str, str]:
    """Dispatch an OTP through the appropriate provider (Email or Official WhatsApp API).

    Never silently falls back to local prototype mode when real credentials are configured
    and the provider call fails.

    Returns:
        (provider_name, delivery_status)
    """
    if channel == "email":
        if email_sender is not None:
            email_sender(contact_target, otp_code, expires_minutes)
            return "custom_email", "sent"
        if settings.resend_api_key and settings.email_from:
            send_email_otp_resend(
                contact_target,
                otp_code,
                expires_minutes=expires_minutes,
                api_key=settings.resend_api_key,
                email_from=settings.email_from,
            )
            return "resend", "sent"
        if settings.app_env == "development" and settings.dev_mode:
            _write_local_dev_otp_sink(settings, channel, contact_target, otp_code)
            return "local_prototype", "dev_only"
        raise OtpDeliveryError(
            "Email OTP service is not configured. Set RESEND_API_KEY and EMAIL_FROM."
        )

    if channel == "whatsapp":
        if whatsapp_sender is not None:
            whatsapp_sender(contact_target, otp_code, expires_minutes)
            return "custom_whatsapp", "sent"

        if settings.whatsapp_provider == "twilio":
            if (
                settings.twilio_account_sid
                and settings.twilio_auth_token
                and settings.twilio_from_number
            ):
                send_whatsapp_otp_twilio(
                    contact_target,
                    otp_code,
                    expires_minutes=expires_minutes,
                    account_sid=settings.twilio_account_sid,
                    auth_token=settings.twilio_auth_token,
                    from_whatsapp_number=settings.twilio_from_number,
                )
                return "twilio_whatsapp", "sent"
        else:
            if settings.whatsapp_access_token and settings.whatsapp_phone_number_id:
                send_whatsapp_otp_meta(
                    contact_target,
                    otp_code,
                    expires_minutes=expires_minutes,
                    access_token=settings.whatsapp_access_token,
                    phone_number_id=settings.whatsapp_phone_number_id,
                    template_name=settings.whatsapp_otp_template_name,
                    template_lang=settings.whatsapp_otp_template_lang,
                )
                return "meta_whatsapp", "sent"

        # Local Prototype Mode ONLY when credentials are not configured in development
        if settings.app_env == "development" and settings.dev_mode:
            _write_local_dev_otp_sink(settings, channel, contact_target, otp_code)
            return "local_prototype", "dev_only"

        raise OtpDeliveryError(
            "WhatsApp OTP service is not configured. Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID."
        )

    raise ValueError(f"Unsupported OTP channel: {channel}")
