"""FastAPI web server powering the 3D glassmorphic HTML frontend.

Delegates all authentication, RBAC, Fernet storage, MobileNetV2/Grad-CAM,
retention lifecycle, and multilingual chatbot logic directly to `src/`.
"""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Cookie, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from src.auth.otp_delivery import OtpDeliveryError
from src.auth.permissions import (
    AuthenticationError,
    AuthorizationError,
    require_authenticated,
    require_role,
)
from src.auth.security import AuthSession, decode_session_token, from_iso, utc_now
from src.auth.service import (
    assign_doctor_to_patient,
    authenticate_supabase_token,
    authenticate_user,
    change_password,
    complete_supabase_oauth_registration,
    create_doctor_account,
    register_patient,
    renew_doctor_account,
    request_password_reset_otp,
    request_patient_otp,
    reset_password_with_otp,
    verify_patient_otp,
)
from src.auth.supabase_auth import is_supabase_configured, supabase_google_oauth_url
from src.chatbot.service import (
    LANGUAGE_NAMES,
    ask_chatbot,
    escalate_to_human,
    get_chat_history,
    get_guided_buttons,
    handle_guided_action,
    load_locale,
)
from src.config import BASE_DIR, get_settings
from src.db.connection import get_db
from src.db.init_db import init_database
from src.ml.config import (
    DEFAULT_BODY_PART,
    SCREENING_DISCLAIMER,
    SUPPORTED_BODY_PARTS,
    model_path_for_body_part,
)
from src.ml.image_validation import (
    MAX_IMAGE_BYTES,
    ImageValidationError,
    compress_image_bytes,
    validate_uploaded_image,
)
from src.services.admin import (
    add_doctor_note,
    get_audit_logs,
    get_six_month_review_summary,
    list_case_lifecycle_summary,
    list_doctor_assignments,
    list_doctors_for_admin,
    list_patients_for_assignment,
    record_admin_review,
    unassign_doctor_from_patient,
)
from src.services.audit import log_audit_event
from src.services.lifecycle import close_case, request_early_deletion, run_daily_cleanup
from src.services.screening import (
    ModelNotAvailableError,
    get_decrypted_report,
    get_my_patient_profile,
    list_assigned_patients_for_doctor,
    list_patient_reports,
    run_screening_and_save,
)
from src.ui.theme import friendly_error_message

FRONTEND_INDEX = BASE_DIR / "frontend" / "index.html"
SESSION_COOKIE_NAME = "vitascan_session"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_database()
    yield


app = FastAPI(
    title="VitaScan — AI Vitamin Deficiency Screening Aid",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class OtpRequestBody(BaseModel):
    contact_target: str
    purpose: str = "register"


class OtpVerifyBody(BaseModel):
    contact_target: str
    otp_code: str
    purpose: str = "register"


class PatientRegisterBody(BaseModel):
    full_name: str
    email: str | None = None
    phone: str | None = None
    password: str
    age: int | None = Field(default=None, ge=0, le=125)
    sex: str | None = None
    village_or_city: str | None = None
    consent_screening: bool
    consent_training_images: bool = False
    preferred_language: str = "en"


class LoginBody(BaseModel):
    identifier: str
    password: str


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str


class PasswordResetRequestBody(BaseModel):
    contact_target: str


class PasswordResetConfirmBody(BaseModel):
    contact_target: str
    otp_code: str
    new_password: str


class SupabaseTokenBody(BaseModel):
    access_token: str


class SupabaseOAuthCompleteBody(BaseModel):
    access_token: str
    full_name: str
    age: int | None = Field(default=None, ge=0, le=125)
    sex: str | None = None
    village_or_city: str | None = None
    consent_screening: bool
    consent_training_images: bool = False
    preferred_language: str = "en"


class CreateDoctorBody(BaseModel):
    full_name: str
    council_reg_number: str
    email: str | None = None
    phone: str | None = None
    validity_days: int = Field(default=180, ge=30, le=365)
    preferred_language: str = "en"


class AssignmentBody(BaseModel):
    doctor_user_id: int
    patient_id: int


class DoctorNoteBody(BaseModel):
    note_text: str


class ReviewBody(BaseModel):
    notes: str = ""


class GuidedChatBody(BaseModel):
    topic_key: str
    language: str = "en"
    chat_session_id: str = "web"


class AskChatBody(BaseModel):
    message: str
    language: str = "en"
    chat_session_id: str = "web"


class EscalateChatBody(BaseModel):
    language: str = "en"
    chat_session_id: str = "web"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _session_from_cookie(token: str | None) -> AuthSession | None:
    if not token:
        return None
    settings = get_settings()
    payload = decode_session_token(token, settings.session_secret)
    if payload is None:
        return None
    exp_ts = int(payload.get("exp", 0))
    return AuthSession(
        token=token,
        user_id=int(payload["uid"]),
        role=str(payload["role"]),
        admin_subrole=payload.get("sub"),  # type: ignore[arg-type]
        preferred_language="en",
        must_change_password=False,
        expires_at=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
    )


def _raise_http(exc: Exception) -> None:
    msg = friendly_error_message(exc)
    if isinstance(exc, OtpDeliveryError):
        raise HTTPException(status_code=502, detail=msg)
    if isinstance(exc, AuthenticationError):
        raise HTTPException(status_code=401, detail=msg)
    if isinstance(exc, AuthorizationError):
        raise HTTPException(status_code=403, detail=msg)
    if isinstance(exc, ModelNotAvailableError):
        raise HTTPException(status_code=422, detail=msg)
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Record not found.")
    if isinstance(exc, (ImageValidationError, ValueError)):
        raise HTTPException(status_code=400, detail=msg)
    raise HTTPException(status_code=500, detail="Unexpected error. Please try again.")


def _doctor_expiry_payload(user: dict[str, Any]) -> dict[str, Any] | None:
    if user.get("role") != "doctor" or not user.get("expires_on"):
        return None
    exp_dt = from_iso(user["expires_on"])
    days_left = max((exp_dt - utc_now()).days, 0)
    return {
        "expires_on_date": exp_dt.strftime("%Y-%m-%d"),
        "days_left": days_left,
        "council_reg_number": user.get("council_reg_number") or "",
    }


def _user_summary_payload(user: dict[str, Any], session: AuthSession) -> dict[str, Any]:
    data: dict[str, Any] = {
        "user_id": user["id"],
        "full_name": user["full_name"],
        "role": user["role"],
        "admin_subrole": user.get("admin_subrole"),
        "preferred_language": user["preferred_language"],
        "must_change_password": bool(user["must_change_password"]),
        "doctor_expiry": _doctor_expiry_payload(user),
    }
    if user["role"] == "patient" and not user["must_change_password"]:
        try:
            profile = get_my_patient_profile(session)
            data["patient_profile"] = {
                "patient_id": profile["id"],
                "patient_code": profile["patient_code"],
                "consent_screening": bool(profile["consent_screening"]),
                "consent_training_images": bool(profile["consent_training_images"]),
                "deletion_requested": bool(profile["deletion_requested"]),
            }
        except (AuthenticationError, AuthorizationError):
            pass
    return data


# ---------------------------------------------------------------------------
# Frontend & Config Routes
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def serve_frontend() -> FileResponse:
    if not FRONTEND_INDEX.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(FRONTEND_INDEX)


@app.get("/api/config")
def get_public_config() -> dict[str, Any]:
    settings = get_settings()
    trained = {bp: model_path_for_body_part(bp).exists() for bp in SUPPORTED_BODY_PARTS}
    return {
        "project": "AI-Based Vitamin Deficiency Detection System",
        "audience": "General Public & Community Health Screening",
        "disclaimer": SCREENING_DISCLAIMER,
        "supported_body_parts": list(SUPPORTED_BODY_PARTS),
        "default_body_part": DEFAULT_BODY_PART,
        "trained_models": trained,
        "retention_days": settings.retention_days,
        "retention_notice_days": settings.retention_notice_days,
        "dev_mode": settings.dev_mode,
        "auth_mode": "supabase" if is_supabase_configured(settings) else "local_fallback",
        "supabase_google_oauth_enabled": bool(
            is_supabase_configured(settings) and settings.supabase_google_oauth_enabled
        ),
        "languages": LANGUAGE_NAMES,
    }


@app.get("/api/locales/{lang}")
def get_locale_bundle(lang: str) -> dict[str, Any]:
    return load_locale(lang)


# ---------------------------------------------------------------------------
# Authentication & OTP Routes
# ---------------------------------------------------------------------------
@app.post("/api/auth/otp/request")
def api_request_otp(body: OtpRequestBody) -> dict[str, Any]:
    try:
        return request_patient_otp(body.contact_target, purpose=body.purpose)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/otp/verify")
def api_verify_otp(body: OtpVerifyBody) -> dict[str, bool]:
    try:
        verified = verify_patient_otp(body.contact_target, body.otp_code, purpose=body.purpose)
        return {"verified": verified}
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/register")
def api_register_patient(body: PatientRegisterBody) -> dict[str, Any]:
    try:
        return register_patient(
            full_name=body.full_name,
            email=body.email,
            phone=body.phone,
            password=body.password,
            age=body.age,
            sex=body.sex,
            village_or_city=body.village_or_city,
            consent_screening=body.consent_screening,
            consent_training_images=body.consent_training_images,
            preferred_language=body.preferred_language,
        )
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/login")
def api_login(body: LoginBody, response: Response) -> dict[str, Any]:
    try:
        session = authenticate_user(body.identifier, body.password)
        user = require_authenticated(session, allow_password_change_only=True)
        settings = get_settings()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session.token,
            httponly=True,
            secure=not settings.dev_mode,
            samesite="lax",
            max_age=settings.session_expiry_minutes * 60,
        )
        return _user_summary_payload(user, session)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/logout")
def api_logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(vitascan_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        user = require_authenticated(session, allow_password_change_only=True)
        assert session is not None
        return _user_summary_payload(user, session)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/change-password")
def api_change_password(
    body: ChangePasswordBody,
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        updated = change_password(session, body.current_password, body.new_password)
        user = require_authenticated(updated)
        return _user_summary_payload(user, updated)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/password-reset/request")
def api_request_password_reset(body: PasswordResetRequestBody) -> dict[str, Any]:
    try:
        return request_password_reset_otp(body.contact_target)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/password-reset/confirm")
def api_confirm_password_reset(body: PasswordResetConfirmBody) -> dict[str, Any]:
    try:
        return reset_password_with_otp(body.contact_target, body.otp_code, body.new_password)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/auth/supabase/google-url")
def api_supabase_google_url(redirect_to: str = "http://127.0.0.1:8000/") -> dict[str, str]:
    try:
        settings = get_settings()
        return {"url": supabase_google_oauth_url(redirect_to=redirect_to, settings=settings)}
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/supabase/session")
def api_supabase_session(body: SupabaseTokenBody, response: Response) -> dict[str, Any]:
    try:
        result = authenticate_supabase_token(body.access_token)
        if result["status"] == "needs_consent":
            return result
        session = result["session"]
        user = require_authenticated(session, allow_password_change_only=True)
        settings = get_settings()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session.token,
            httponly=True,
            secure=not settings.dev_mode,
            samesite="lax",
            max_age=settings.session_expiry_minutes * 60,
        )
        return {"status": "authenticated", "user": _user_summary_payload(user, session)}
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/auth/supabase/complete-oauth")
def api_supabase_complete_oauth(
    body: SupabaseOAuthCompleteBody, response: Response
) -> dict[str, Any]:
    try:
        session = complete_supabase_oauth_registration(
            body.access_token,
            full_name=body.full_name,
            consent_screening=body.consent_screening,
            consent_training_images=body.consent_training_images,
            age=body.age,
            sex=body.sex,
            village_or_city=body.village_or_city,
            preferred_language=body.preferred_language,
        )
        user = require_authenticated(session, allow_password_change_only=True)
        settings = get_settings()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session.token,
            httponly=True,
            secure=not settings.dev_mode,
            samesite="lax",
            max_age=settings.session_expiry_minutes * 60,
        )
        return _user_summary_payload(user, session)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Screening, History & Doctor Routes
# ---------------------------------------------------------------------------
@app.post("/api/screenings/validate-preview")
async def api_validate_preview(
    file: UploadFile = File(...),
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        require_authenticated(session)
        raw_bytes = await file.read(MAX_IMAGE_BYTES + 1)
        validated = validate_uploaded_image(raw_bytes, file.filename or "upload.jpg")
        return {
            "width": validated.width,
            "height": validated.height,
            "blur_score": validated.blur_score,
            "brightness_score": validated.brightness_score,
            "quality_passed": validated.quality_passed,
            "quality_warnings": validated.quality_warnings,
        }
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/screenings/analyze")
async def api_run_screening(
    file: UploadFile = File(...),
    body_part: str = Form(DEFAULT_BODY_PART),
    patient_id: int | None = Form(None),
    threshold: float = Form(0.50),
    demo_mode: bool = Form(False),
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        user = require_authenticated(session)
        resolved_patient_id = patient_id
        if user["role"] == "patient":
            resolved_patient_id = int(get_my_patient_profile(session)["id"])
        elif resolved_patient_id is None:
            raise ValueError("Please select an assigned patient.")

        raw_bytes = await file.read(MAX_IMAGE_BYTES + 1)
        # Validate raw upload first (type, size, PIL, OpenCV blur/lighting)
        validated = validate_uploaded_image(raw_bytes, file.filename or "upload.jpg")
        if not validated.quality_passed:
            raise ImageValidationError(" ".join(validated.quality_warnings))

        compressed = compress_image_bytes(raw_bytes)
        res = run_screening_and_save(
            session,
            patient_id=resolved_patient_id,
            raw_image_bytes=compressed,
            original_filename="compressed_upload.jpg",
            body_part=body_part,
            threshold=threshold,
            demo_mode=demo_mode,
        )
        return {
            "report_id": res["report_id"],
            "patient_id": res["patient_id"],
            "body_part": res["body_part"],
            "model_name": res["model_name"],
            "is_demo": res["is_demo"],
            "demo_banner": res["demo_banner"],
            "prediction_label": res["prediction_label"],
            "deficiency_probability": res["deficiency_probability"],
            "confidence_score": res["confidence_score"],
            "threshold_used": res["threshold_used"],
            "blur_score": res["blur_score"],
            "brightness_score": res["brightness_score"],
            "quality_passed": res["quality_passed"],
            "disclaimer": res["disclaimer"],
            "created_at": res["created_at"],
            "image_data_url": "data:image/png;base64," + base64.b64encode(res["image_png_bytes"]).decode("ascii"),
            "gradcam_data_url": "data:image/png;base64," + base64.b64encode(res["gradcam_png_bytes"]).decode("ascii"),
        }
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/patients/me/reports")
def api_my_reports(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        profile = get_my_patient_profile(session)
        return list_patient_reports(session, int(profile["id"]))
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/patients/me/request-deletion")
def api_request_my_deletion(vitascan_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return request_early_deletion(session)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/doctor/patients")
def api_doctor_patients(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return list_assigned_patients_for_doctor(session)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/doctor/patients/{patient_id}/reports")
def api_doctor_patient_reports(
    patient_id: int, vitascan_session: str | None = Cookie(default=None)
) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        require_role(session, {"doctor"})
        return list_patient_reports(session, patient_id)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/reports/{report_id}")
def api_get_report(
    report_id: int, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        rep = get_decrypted_report(session, report_id)
        return {
            "report_id": rep["report_id"],
            "patient_id": rep["patient_id"],
            "body_part": rep["body_part"],
            "model_name": rep["model_name"],
            "is_demo": rep["is_demo"],
            "demo_banner": rep["demo_banner"],
            "threshold_used": rep["threshold_used"],
            "prediction_label": rep["prediction_label"],
            "deficiency_probability": rep["deficiency_probability"],
            "confidence_score": rep["confidence_score"],
            "blur_score": rep["blur_score"],
            "quality_passed": rep["quality_passed"],
            "case_status": rep["case_status"],
            "deletion_notice_sent": rep["deletion_notice_sent"],
            "delete_after": rep["delete_after"],
            "disclaimer": rep["disclaimer"],
            "doctor_notes": rep["doctor_notes"],
            "created_at": rep["created_at"],
            "image_data_url": "data:image/png;base64," + base64.b64encode(rep["image_png_bytes"]).decode("ascii"),
            "gradcam_data_url": (
                "data:image/png;base64," + base64.b64encode(rep["gradcam_png_bytes"]).decode("ascii")
                if rep.get("gradcam_png_bytes")
                else None
            ),
        }
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/doctor/reports/{report_id}/note")
def api_add_doctor_note(
    report_id: int,
    body: DoctorNoteBody,
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, bool]:
    session = _session_from_cookie(vitascan_session)
    try:
        add_doctor_note(session, report_id, body.note_text)
        return {"ok": True}
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/cases/{report_id}/close")
def api_close_case(
    report_id: int, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return close_case(session, report_id)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Admin Portal Routes (Counts & Metadata Only — No Medical Images)
# ---------------------------------------------------------------------------
@app.get("/api/admin/overview")
def api_admin_overview(vitascan_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        summary = get_six_month_review_summary(session)
        patients = list_patients_for_assignment(session)
        return {**summary, "registered_patients_count": len(patients)}
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/admin/doctors")
def api_admin_doctors(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return list_doctors_for_admin(session)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/admin/doctors")
def api_admin_create_doctor(
    body: CreateDoctorBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return create_doctor_account(
            session,
            full_name=body.full_name,
            council_reg_number=body.council_reg_number,
            email=body.email,
            phone=body.phone,
            validity_days=body.validity_days,
            preferred_language=body.preferred_language,
        )
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/admin/doctors/{doctor_user_id}/renew")
def api_admin_renew_doctor(
    doctor_user_id: int, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return renew_doctor_account(session, doctor_user_id)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/admin/patients")
def api_admin_patients(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return list_patients_for_assignment(session)
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/admin/assignments")
def api_admin_assignments(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return list_doctor_assignments(session)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/admin/assignments")
def api_admin_assign(
    body: AssignmentBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, bool]:
    session = _session_from_cookie(vitascan_session)
    try:
        assign_doctor_to_patient(
            session, doctor_user_id=body.doctor_user_id, patient_id=body.patient_id
        )
        return {"ok": True}
    except Exception as exc:
        _raise_http(exc)


@app.delete("/api/admin/assignments")
def api_admin_unassign(
    doctor_user_id: int,
    patient_id: int,
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, bool]:
    session = _session_from_cookie(vitascan_session)
    try:
        unassign_doctor_from_patient(
            session, doctor_user_id=doctor_user_id, patient_id=patient_id
        )
        return {"ok": True}
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/admin/review")
def api_admin_record_review(
    body: ReviewBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, int]:
    session = _session_from_cookie(vitascan_session)
    try:
        return {"review_id": record_admin_review(session, notes=body.notes)}
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/admin/cases")
def api_admin_cases(vitascan_session: str | None = Cookie(default=None)) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return list_case_lifecycle_summary(session)
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/admin/cleanup")
def api_admin_cleanup(vitascan_session: str | None = Cookie(default=None)) -> dict[str, int]:
    session = _session_from_cookie(vitascan_session)
    try:
        admin_user = require_role(session, {"admin"}, allowed_admin_subroles={"system_admin"})
        summary = run_daily_cleanup()
        with get_db(get_settings().database_url) as db:
            log_audit_event(
                db,
                actor_user_id=int(admin_user["id"]),
                actor_role="system_admin",
                action="ADMIN_MANUAL_CLEANUP_TRIGGERED",
                details=summary,
            )
        return summary
    except Exception as exc:
        _raise_http(exc)


@app.get("/api/admin/audit-logs")
def api_admin_audit_logs(
    action: str = "ALL",
    role: str = "ALL",
    limit: int = 100,
    vitascan_session: str | None = Cookie(default=None),
) -> list[dict[str, Any]]:
    session = _session_from_cookie(vitascan_session)
    try:
        return get_audit_logs(session, action_filter=action, role_filter=role, limit=limit)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Multilingual Chatbot Routes
# ---------------------------------------------------------------------------
@app.get("/api/chatbot/history")
def api_chatbot_history(
    language: str = "en",
    chat_session_id: str = "web",
    vitascan_session: str | None = Cookie(default=None),
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        user = require_authenticated(session)
        return {
            "guided_buttons": get_guided_buttons(user["role"], language),
            "history": get_chat_history(session, chat_session_id=chat_session_id),
        }
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/chatbot/guided")
def api_chatbot_guided(
    body: GuidedChatBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return handle_guided_action(
            session,
            topic_key=body.topic_key,
            language=body.language,
            chat_session_id=body.chat_session_id,
        )
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/chatbot/ask")
def api_chatbot_ask(
    body: AskChatBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return ask_chatbot(
            session,
            user_message=body.message,
            language=body.language,
            chat_session_id=body.chat_session_id,
        )
    except Exception as exc:
        _raise_http(exc)


@app.post("/api/chatbot/escalate")
def api_chatbot_escalate(
    body: EscalateChatBody, vitascan_session: str | None = Cookie(default=None)
) -> dict[str, Any]:
    session = _session_from_cookie(vitascan_session)
    try:
        return escalate_to_human(
            session,
            language=body.language,
            chat_session_id=body.chat_session_id,
        )
    except Exception as exc:
        _raise_http(exc)
