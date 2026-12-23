"""Mobile-first Screening, Patient Flow, History, Privacy, and Doctor Views."""

from __future__ import annotations

from typing import Any

import streamlit as st

from src.auth.permissions import AuthenticationError, AuthorizationError
from src.auth.security import AuthSession, from_iso, utc_now
from src.chatbot.service import load_locale
from src.config import get_settings
from src.db.connection import get_db
from src.ml.config import (
    DEFAULT_BODY_PART,
    SCREENING_DISCLAIMER,
    SUPPORTED_BODY_PARTS,
    model_path_for_body_part,
)
from src.ml.demo_data import DEMO_WARNING_LABEL
from src.ml.image_validation import (
    ImageValidationError,
    compress_image_bytes,
    validate_uploaded_image,
)
from src.services.admin import add_doctor_note
from src.services.lifecycle import close_case, request_early_deletion
from src.services.screening import (
    ModelNotAvailableError,
    get_decrypted_report,
    get_my_patient_profile,
    list_assigned_patients_for_doctor,
    list_patient_reports,
    run_screening_and_save,
)
from src.ui.chatbot_panel import render_chatbot_panel
from src.ui.theme import (
    friendly_error_message,
    render_banner,
    render_eyelid_photo_guide_svg,
    render_listen_button,
)

LOW_CONFIDENCE_THRESHOLD = 0.60


def _get_doctor_expiry_info(user_id: int) -> dict[str, Any] | None:
    """Fetch doctor's 6-month expiry metadata for the Doctor View banner."""
    settings = get_settings()
    with get_db(settings.database_url) as db:
        row = db.fetchone(
            "SELECT expires_on, verified_on, council_reg_number FROM users WHERE id = ?",
            (user_id,),
        )
    if not row or not row.get("expires_on"):
        return None
    exp_dt = from_iso(row["expires_on"])
    days_left = max((exp_dt - utc_now()).days, 0)
    return {
        "expires_on_date": exp_dt.strftime("%Y-%m-%d"),
        "days_left": days_left,
        "council_reg_number": row.get("council_reg_number") or "",
    }


def _render_result_details(
    result: dict[str, Any],
    *,
    language: str,
    show_gradcam: bool = True,
    show_patient_actions: bool = True,
) -> None:
    """Render screening outcome using calm teal/green/amber palette (never red)."""
    locale = load_locale(language)
    app_txt = locale.get("app", {})
    settings = get_settings()

    if result.get("is_demo") or result.get("model_name") == "DEMO_ONLY_SYNTHETIC":
        render_banner(DEMO_WARNING_LABEL, variant="caution", icon="🧪")

    label = result["prediction_label"]
    conf_score = float(result["confidence_score"])
    conf_pct = conf_score * 100.0
    quality_ok = bool(result.get("quality_passed", True))

    # Low confidence or poor quality -> ask for a retake instead of guessing
    if conf_score < LOW_CONFIDENCE_THRESHOLD or not quality_ok:
        render_banner(
            app_txt.get(
                "low_conf_retake",
                "Photo quality or confidence is too low. Please retake a clear photo in bright light.",
            ),
            variant="caution",
            icon="🔄",
        )

    if label == "likely_deficient":
        render_banner(
            f"Screening Result: Likely Deficient ({result['body_part']}) — Confidence: {conf_pct:.1f}%",
            variant="caution",
            icon="⚠️",
        )
        explanation = app_txt.get(
            "explain_deficient",
            "Visual signs similar to anaemia/pallor were noticed. Only a blood test can confirm this.",
        )
    else:
        render_banner(
            f"Screening Result: Normal ({result['body_part']}) — Confidence: {conf_pct:.1f}%",
            variant="normal",
            icon="✅",
        )
        # Never claim 'normal' means the user is healthy
        explanation = app_txt.get(
            "explain_normal",
            "No strong visual pallor was seen. Note: a 'Normal' result does NOT guarantee you are healthy—consult a doctor if you have symptoms.",
        )

    st.write(explanation)

    # Mandatory screening-aid warning on EVERY result screen
    disclaimer_text = app_txt.get("disclaimer", SCREENING_DISCLAIMER)
    render_banner(disclaimer_text, variant="info", icon="🩺")

    # Visible data retention date/policy
    if result.get("delete_after"):
        st.caption(f"Data retention scheduled deletion date: `{result['delete_after']}`")
    else:
        st.caption(
            f"Privacy & retention: Kept while case is open, then {settings.retention_days} days "
            f"after closure (with a {settings.retention_notice_days}-day advance notice)."
        )

    img_col, cam_col = st.columns(2)
    with img_col:
        st.image(result["image_png_bytes"], caption="Uploaded Photo", use_container_width=True)
    with cam_col:
        if show_gradcam and result.get("gradcam_png_bytes"):
            st.image(
                result["gradcam_png_bytes"],
                caption="Grad-CAM Focus Map",
                use_container_width=True,
            )

    if show_patient_actions:
        speech_text = f"{explanation} {disclaimer_text}"
        render_listen_button(
            speech_text,
            language_code=language,
            button_label=app_txt.get("listen_btn", "🔊 Listen (Read Aloud)"),
        )

        if st.button(app_txt.get("find_doctor_btn", "🏥 Find a Doctor / Lab"), key=f"find_doc_{result.get('report_id', 'latest')}"):
            st.session_state["show_find_doctor"] = not st.session_state.get("show_find_doctor", False)
        if st.session_state.get("show_find_doctor"):
            render_banner(
                app_txt.get(
                    "find_doctor_info",
                    "Visit your nearest PHC, CHC, or lab for a CBC blood test. Helpline: 104 | Emergency: 108.",
                ),
                variant="info",
                icon="🏥",
            )


def _render_upload_and_analyze_widget(
    session: AuthSession,
    *,
    patient_id: int,
    language: str,
    key_prefix: str,
    on_success_go_to_result: bool = False,
) -> None:
    """Shared compressed capture/upload + instant blur/lighting check + progress indicator."""
    locale = load_locale(language)
    app_txt = locale.get("app", {})

    body_part = st.selectbox(
        "Body Part",
        options=list(SUPPORTED_BODY_PARTS),
        index=list(SUPPORTED_BODY_PARTS).index(DEFAULT_BODY_PART),
        key=f"{key_prefix}_body_part",
        help="Eyelid (conjunctiva) model is primary; tongue, nails, and skin use separate models.",
    )

    ckpt = model_path_for_body_part(body_part)
    demo_mode = False
    if not ckpt.exists():
        render_banner(
            f"No trained AI model is loaded yet for '{body_part}'. You can use Demo Mode below to test the workflow.",
            variant="caution",
            icon="🧪",
        )
        demo_mode = st.checkbox(
            f"Use Synthetic Demo Mode ({DEMO_WARNING_LABEL})",
            value=True,
            key=f"{key_prefix}_demo_mode",
        )

    input_method = st.radio(
        "Choose Photo Method",
        options=["📁 Upload from Phone / Device", "📸 Take Photo with Camera"],
        horizontal=True,
        key=f"{key_prefix}_input_method",
    )

    raw_bytes: bytes | None = None
    filename = "eyelid.jpg"
    if input_method.startswith("📸"):
        cam_file = st.camera_input("Take a clear lower-eyelid photo", key=f"{key_prefix}_cam")
        if cam_file is not None:
            raw_bytes = cam_file.getvalue()
            filename = "camera_capture.jpg"
    else:
        up_file = st.file_uploader(
            "Choose JPG or PNG Photo (max 5 MB)",
            type=["jpg", "jpeg", "png"],
            accept_multiple_files=False,
            key=f"{key_prefix}_uploader",
        )
        if up_file is not None:
            raw_bytes = up_file.getvalue()
            filename = up_file.name

    if raw_bytes is None:
        return

    try:
        preview = validate_uploaded_image(raw_bytes, filename)
    except ImageValidationError as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    st.image(preview.rgb_array, caption=f"Preview ({preview.width}×{preview.height})", use_container_width=True)

    # Instant blur & lighting check: ask for a retake if poor quality
    if not preview.quality_passed:
        render_banner(
            " ".join(preview.quality_warnings) + " Please retake a clearer photo instead of guessing.",
            variant="caution",
            icon="🔄",
        )
        return

    render_banner(
        f"Photo check passed (Sharpness: {preview.blur_score:.0f}, Brightness: {preview.brightness_score:.0f}).",
        variant="normal",
        icon="✅",
    )

    threshold = 0.50
    if session.role == "doctor":
        threshold = st.slider(
            "Sensitivity Threshold (lower = catches more possible deficiencies)",
            min_value=0.20,
            max_value=0.80,
            value=0.50,
            step=0.05,
            key=f"{key_prefix}_thresh",
        )

    if st.button("🔍 Check Photo & Save Report", type="primary", key=f"{key_prefix}_submit"):
        progress = st.progress(10, text="Compressing photo for fast upload...")
        try:
            compressed_bytes = compress_image_bytes(raw_bytes)
            progress.progress(45, text="Encrypting photo and running screening...")
            result = run_screening_and_save(
                session,
                patient_id=patient_id,
                raw_image_bytes=compressed_bytes,
                original_filename="compressed_upload.jpg",
                body_part=body_part,
                threshold=threshold,
                demo_mode=demo_mode,
            )
            progress.progress(100, text="Done! Report encrypted and saved.")
            st.session_state["last_screening_result"] = result
            if on_success_go_to_result:
                st.session_state["patient_screen"] = "result"
                st.rerun()
        except (
            ImageValidationError,
            ModelNotAvailableError,
            AuthenticationError,
            AuthorizationError,
            ValueError,
        ) as exc:
            progress.empty()
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


# ===========================================================================
# PATIENT MOBILE-FIRST FLOW (One Task Per Screen)
# ===========================================================================
def render_patient_flow(session: AuthSession, *, language: str) -> None:
    """Render mobile-first one-task-per-screen flow for patients."""
    locale = load_locale(language)
    app_txt = locale.get("app", {})
    settings = get_settings()

    try:
        profile = get_my_patient_profile(session)
    except (AuthenticationError, AuthorizationError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    patient_id = int(profile["id"])
    screen = st.session_state.get("patient_screen", "home")

    def _go(target: str) -> None:
        st.session_state["patient_screen"] = target
        st.rerun()

    # Screen 1: HOME
    if screen == "home":
        st.header(app_txt.get("home_heading", "What would you like to do?"))
        st.caption(f"Patient ID: `{profile['patient_code']}`")

        # Show 30-day pending deletion notice immediately if any case is flagged
        reports = list_patient_reports(session, patient_id)
        if any(r.get("deletion_notice_sent") for r in reports):
            render_banner(
                "Retention Notice: One or more closed reports are marked for deletion within 30 days. Check My Results for dates.",
                variant="caution",
                icon="⏳",
            )

        if st.button(app_txt.get("nav_new_check", "📷 New Check"), type="primary", key="home_new"):
            st.session_state.pop("symptom_alert", None)
            _go("photo_guide")
        if st.button(app_txt.get("nav_my_results", "📋 My Results"), type="secondary", key="home_res"):
            _go("history")
        if st.button(app_txt.get("nav_help", "💬 Help"), type="secondary", key="home_help"):
            _go("help")
        if st.button(app_txt.get("nav_privacy", "🔒 Privacy & Delete Data"), type="secondary", key="home_priv"):
            _go("privacy")
        return

    # Screen 2: SEVERE SYMPTOM CHECK + ILLUSTRATED PHOTO GUIDE
    if screen == "photo_guide":
        st.header(app_txt.get("guide_heading", "How to Take a Clear Eyelid Photo"))

        # Severe symptom urgent safety gate
        render_banner(
            app_txt.get(
                "symptom_question",
                "Are you having fainting, breathlessness, chest pain, or heavy bleeding?",
            ),
            variant="info",
            icon="🩺",
        )
        c1, c2 = st.columns(2)
        with c1:
            if st.button(app_txt.get("symptom_yes", "🚨 Yes, I have these symptoms"), key="sym_yes"):
                st.session_state["symptom_alert"] = True
        with c2:
            if st.button(app_txt.get("symptom_no", "✅ No severe symptoms"), key="sym_no"):
                st.session_state["symptom_alert"] = False

        if st.session_state.get("symptom_alert"):
            render_banner(
                app_txt.get(
                    "symptom_urgent",
                    "URGENT: Please see a doctor today or go to the nearest hospital / call 108 or 112 immediately.",
                ),
                variant="urgent",
                icon="🚨",
            )
            if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), key="sym_back"):
                _go("home")
            return

        render_eyelid_photo_guide_svg()
        st.write(
            app_txt.get(
                "guide_steps",
                "1. Stand in bright natural daylight (no flash). 2. Gently pull down your lower eyelid. 3. Hold steady.",
            )
        )
        if st.button(app_txt.get("guide_ready", "📷 Continue to Upload / Camera"), type="primary", key="guide_go"):
            _go("capture_upload")
        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="secondary", key="guide_back"):
            _go("home")
        return

    # Screen 3: CAPTURE / UPLOAD WITH BLUR & LIGHTING CHECK
    if screen == "capture_upload":
        st.header(app_txt.get("capture_heading", "Take or Upload Eyelid Photo"))
        _render_upload_and_analyze_widget(
            session,
            patient_id=patient_id,
            language=language,
            key_prefix="pat",
            on_success_go_to_result=True,
        )
        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="secondary", key="cap_back"):
            _go("home")
        return

    # Screen 4: RESULT SCREEN
    if screen == "result":
        st.header("Your Screening Result")
        res = st.session_state.get("last_screening_result")
        if not res or int(res.get("patient_id", -1)) != patient_id:
            _go("history")
            return

        _render_result_details(res, language=language, show_gradcam=True, show_patient_actions=True)

        c1, c2 = st.columns(2)
        with c1:
            if st.button(app_txt.get("retake_btn", "🔄 Retake Photo"), type="secondary", key="res_retake"):
                _go("capture_upload")
        with c2:
            if st.button(app_txt.get("nav_my_results", "📋 My Results"), type="secondary", key="res_hist"):
                _go("history")
        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="primary", key="res_home"):
            _go("home")
        return

    # Screen 5: PATIENT HISTORY
    if screen == "history":
        st.header(app_txt.get("nav_my_results", "📋 My Results"))
        reports = list_patient_reports(session, patient_id)
        if not reports:
            st.info("You have no screening results yet. Tap New Check to start.")
        else:
            for rep in reports:
                demo_tag = " [DEMO ONLY]" if rep["model_name"] == "DEMO_ONLY_SYNTHETIC" else ""
                badge = "⚠️ Likely Deficient" if rep["prediction_label"] == "likely_deficient" else "✅ Normal"
                title = (
                    f"#{rep['id']}{demo_tag} • {badge} ({rep['confidence_score']*100:.0f}%) • "
                    f"Status: {rep['case_status']}"
                )
                with st.expander(title):
                    st.caption(f"Created: `{rep['created_at']}`")
                    if rep.get("delete_after"):
                        st.caption(f"Scheduled deletion date: `{rep['delete_after']}`")
                    if rep.get("doctor_notes"):
                        render_banner(f"Doctor Note: {rep['doctor_notes']}", variant="info", icon="🩺")

                    if st.button(f"Open Full Result (#{rep['id']})", key=f"open_hist_{rep['id']}"):
                        try:
                            full = get_decrypted_report(session, int(rep["id"]))
                            st.session_state["last_screening_result"] = full
                            _go("result")
                        except (AuthenticationError, AuthorizationError, FileNotFoundError) as exc:
                            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="secondary", key="hist_back"):
            _go("home")
        return

    # Screen 6: PRIVACY & DOUBLE-CONFIRMED DELETE MY DATA
    if screen == "privacy":
        st.header(app_txt.get("privacy_heading", "Privacy & Data Deletion"))
        render_banner(
            f"Consent Status: Screening Consent = Yes | Training Images Consent = "
            f"{'Yes' if profile['consent_training_images'] else 'No'}. "
            f"Closed cases are kept for {settings.retention_days} days with a {settings.retention_notice_days}-day advance notice before deletion.",
            variant="info",
            icon="🔒",
        )

        if st.button(app_txt.get("delete_step1", "🗑️ Request Deletion of My Data"), type="secondary", key="del_s1"):
            st.session_state["confirm_delete_step"] = True

        if st.session_state.get("confirm_delete_step"):
            render_banner(
                "Permanent Action: Deleting your data removes all screening photos, reports, and chat history. Only anonymised total counts are kept.",
                variant="caution",
                icon="⚠️",
            )
            agree = st.checkbox(
                app_txt.get(
                    "delete_confirm_check",
                    "I understand this will permanently delete all my screening photos and reports.",
                ),
                key="del_agree_box",
            )
            if st.button(
                app_txt.get("delete_step2", "⚠️ Confirm Permanent Deletion"),
                type="primary",
                disabled=not agree,
                key="del_s2",
            ):
                try:
                    req = request_early_deletion(session)
                    st.session_state["confirm_delete_step"] = False
                    render_banner(
                        f"Deletion scheduled ({req['deletion_requested_at']}). Your data will be purged in the next cleanup run.",
                        variant="caution",
                        icon="✅",
                    )
                except (AuthenticationError, AuthorizationError) as exc:
                    render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="secondary", key="priv_back"):
            _go("home")
        return

    # Screen 7: MULTILINGUAL HELP CHATBOT
    if screen == "help":
        if st.button(app_txt.get("nav_back_home", "⬅️ Back to Home"), type="secondary", key="help_back"):
            _go("home")
        render_chatbot_panel(session, default_language=language)


# ===========================================================================
# DOCTOR VIEW (Assigned Patients, Grad-CAM Toggle, Account-Expiry Banner)
# ===========================================================================
def render_doctor_view(session: AuthSession, *, language: str) -> None:
    """Render Doctor workspace with 6-month expiry banner and Grad-CAM toggle."""
    st.header("🩺 Doctor Workspace")

    expiry = _get_doctor_expiry_info(session.user_id)
    if expiry:
        if expiry["days_left"] <= 30:
            render_banner(
                f"Account Expiry Reminder: Your doctor account ({expiry['council_reg_number']}) "
                f"expires in {expiry['days_left']} day(s) on {expiry['expires_on_date']}. "
                "Please visit Verification Admin in person to renew.",
                variant="caution",
                icon="⏳",
            )
        else:
            render_banner(
                f"Verified Doctor ({expiry['council_reg_number']}) — Account valid until "
                f"{expiry['expires_on_date']} ({expiry['days_left']} days remaining).",
                variant="info",
                icon="✅",
            )

    tab_patients, tab_screen, tab_help = st.tabs(
        ["📋 Assigned Patients", "📷 New Screening", "💬 Assistant"]
    )

    try:
        assigned = list_assigned_patients_for_doctor(session)
    except (AuthenticationError, AuthorizationError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    with tab_patients:
        if not assigned:
            st.info("No patients are currently assigned to your account.")
        else:
            options = {
                f"{row['full_name']} ({row['patient_code']})": int(row["patient_id"])
                for row in assigned
            }
            sel = st.selectbox("Select Assigned Patient", list(options.keys()), key="doc_view_pat")
            patient_id = options[sel]

            reports = list_patient_reports(session, patient_id)
            if not reports:
                st.caption("No screening reports for this patient yet.")
            else:
                show_gradcam = st.toggle("Show Grad-CAM Focus Map", value=True, key="doc_gradcam_toggle")
                for rep in reports:
                    demo_tag = " [DEMO ONLY]" if rep["model_name"] == "DEMO_ONLY_SYNTHETIC" else ""
                    title = (
                        f"Report #{rep['id']}{demo_tag} • {rep['body_part'].upper()} • "
                        f"{rep['prediction_label']} ({rep['confidence_score']*100:.0f}%) • {rep['case_status']}"
                    )
                    with st.expander(title):
                        if rep.get("delete_after"):
                            st.caption(f"Scheduled deletion date: `{rep['delete_after']}`")
                        if rep.get("doctor_notes"):
                            render_banner(f"Saved Note: {rep['doctor_notes']}", variant="info", icon="📝")

                        if st.button(f"Load Encrypted Report (#{rep['id']})", key=f"doc_load_{rep['id']}"):
                            st.session_state[f"doc_loaded_{rep['id']}"] = get_decrypted_report(
                                session, int(rep["id"])
                            )

                        loaded = st.session_state.get(f"doc_loaded_{rep['id']}")
                        if loaded:
                            _render_result_details(
                                loaded,
                                language=language,
                                show_gradcam=show_gradcam,
                                show_patient_actions=False,
                            )

                        note_val = st.text_input(
                            "Clinical Follow-Up Note (e.g. order CBC blood test)",
                            key=f"doc_note_{rep['id']}",
                        )
                        if st.button("Save Note", key=f"doc_save_note_{rep['id']}"):
                            try:
                                add_doctor_note(session, int(rep["id"]), note_val)
                                st.success("Clinical note saved.")
                                st.rerun()
                            except (AuthenticationError, AuthorizationError, ValueError) as exc:
                                render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

                        if rep["case_status"] == "open":
                            confirm_close = st.checkbox(
                                f"Confirm closing case (starts {get_settings().retention_days}-day retention timer)",
                                key=f"doc_confirm_close_{rep['id']}",
                            )
                            if st.button(
                                "Close Case",
                                disabled=not confirm_close,
                                key=f"doc_close_btn_{rep['id']}",
                            ):
                                try:
                                    closed = close_case(session, int(rep["id"]))
                                    st.success(f"Case closed. Delete after: `{closed['delete_after']}`")
                                    st.rerun()
                                except (AuthenticationError, AuthorizationError, ValueError) as exc:
                                    render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    with tab_screen:
        if not assigned:
            st.info("Assign a patient first before running screening.")
        else:
            options = {
                f"{row['full_name']} ({row['patient_code']})": int(row["patient_id"])
                for row in assigned
            }
            sel = st.selectbox("Patient for Screening", list(options.keys()), key="doc_scr_pat")
            _render_upload_and_analyze_widget(
                session,
                patient_id=options[sel],
                language=language,
                key_prefix="doc",
                on_success_go_to_result=False,
            )
            last_res = st.session_state.get("last_screening_result")
            if last_res and int(last_res.get("patient_id", -1)) == options[sel]:
                _render_result_details(
                    last_res,
                    language=language,
                    show_gradcam=True,
                    show_patient_actions=False,
                )

    with tab_help:
        render_chatbot_panel(session, default_language=language)
