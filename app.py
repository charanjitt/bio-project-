"""Main Streamlit application entrypoint for AI-Based Vitamin Deficiency Screening."""

from __future__ import annotations

import streamlit as st

from src.auth.otp_delivery import OtpDeliveryError, validate_and_normalize_contact
from src.auth.permissions import AuthenticationError, require_authenticated
from src.auth.service import (
    authenticate_user,
    change_password,
    register_patient,
    request_password_reset_otp,
    request_patient_otp,
    reset_password_with_otp,
    verify_patient_otp,
)
from src.chatbot.service import LANGUAGE_NAMES, load_locale
from src.config import get_settings
from src.db.init_db import init_database
from src.ml.config import SCREENING_DISCLAIMER
from src.ui.admin_page import render_admin_page
from src.ui.chatbot_panel import render_chatbot_panel
from src.ui.screening_page import render_doctor_view, render_patient_flow
from src.ui.theme import friendly_error_message, inject_theme_css, render_banner

st.set_page_config(
    page_title="VitaScan — Vitamin Screening Aid",
    page_icon="🩺",
    layout="centered",
)


def _select_language_widget(*, key: str = "ui_lang_select") -> str:
    current = st.session_state.get("ui_language", "en")
    if current not in LANGUAGE_NAMES:
        current = "en"
    lang_codes = list(LANGUAGE_NAMES.keys())
    chosen = st.selectbox(
        "🌐 Language / ಭಾಷೆ / भाषा / భాష",
        options=lang_codes,
        index=lang_codes.index(current),
        format_func=lambda c: LANGUAGE_NAMES[c],
        key=key,
    )
    st.session_state["ui_language"] = chosen
    return chosen


def _render_auth_panel() -> None:
    # Language selector on the VERY FIRST screen
    lang = _select_language_widget(key="first_screen_lang")
    locale = load_locale(lang)
    app_txt = locale.get("app", {})
    settings = get_settings()

    st.title(f"🩺 {app_txt.get('title', 'Vitamin Screening Aid')}")
    st.caption(
        "Public Health Screening Aid — "
        + app_txt.get("subtitle", "Screening aid only — not a medical diagnosis.")
    )
    render_banner(app_txt.get("disclaimer", SCREENING_DISCLAIMER), variant="info", icon="⚠️")

    mode = st.radio(
        "Account Action",
        options=[
            app_txt.get("sign_in", "🔑 Sign In"),
            app_txt.get("create_account", "📝 New Patient Signup (OTP)"),
            "🔐 Forgot Password",
        ],
        horizontal=True,
        label_visibility="collapsed",
    )

    if mode == app_txt.get("sign_in", "🔑 Sign In"):
        with st.form("login_form"):
            identifier = st.text_input("Email or Phone Number")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button(app_txt.get("sign_in", "🔑 Sign In"), type="primary")
        if submitted:
            try:
                session = authenticate_user(identifier, password)
                st.session_state["auth_session"] = session
                st.session_state["patient_screen"] = "home"
                st.rerun()
            except AuthenticationError as exc:
                render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    if mode == "🔐 Forgot Password":
        st.subheader("Reset Forgotten Password")
        rcc_col, rtarget_col = st.columns([1.2, 3])
        r_country = rcc_col.selectbox(
            "Country Code",
            ["+91", "+1", "+44", "+971", "+65", "+61", "+49", "+81"],
            index=0,
            key="reset_country_code",
        )
        raw_reset = rtarget_col.text_input("💬 Registered WhatsApp No. or Email", key="reset_target").strip()
        r_digits = "".join(ch for ch in raw_reset if ch.isdigit())
        if raw_reset and "@" not in raw_reset and not raw_reset.startswith("+") and raw_reset.replace(" ", "").replace("-", "").isdigit():
            reset_target = f"{r_country}{r_digits}"
        else:
            reset_target = raw_reset

        rbtn_lbl = "📧 Send Reset OTP via Email" if "@" in raw_reset else "💬 Send Reset OTP on WhatsApp"
        if st.button(rbtn_lbl, type="secondary"):
            try:
                with st.spinner("Sending password reset verification code..."):
                    info = request_password_reset_otp(reset_target)
                st.success(info["message"])
                if info.get("prototype_mode") and info.get("prototype_otp"):
                    st.warning(
                        f"Local Prototype Mode (simulated Reset OTP — development only): {info['prototype_otp']}"
                    )
            except (OtpDeliveryError, ValueError) as exc:
                render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

        with st.form("reset_password_form"):
            r_otp = st.text_input("6-Digit Reset OTP", max_chars=6)
            r_new_pw = st.text_input("New Password (8+ chars, A-Z, a-z, 0-9)", type="password")
            r_conf_pw = st.text_input("Confirm New Password", type="password")
            r_submit = st.form_submit_button("🔐 Reset Password", type="primary")
        if r_submit:
            if r_new_pw != r_conf_pw:
                render_banner("New password and confirmation do not match.", variant="caution", icon="⚠️")
                return
            try:
                res = reset_password_with_otp(reset_target, r_otp, r_new_pw)
                st.success(res["message"])
            except (AuthenticationError, ValueError) as exc:
                render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    # Patient Self-Registration with OTP + Plain-Language Consent
    st.subheader("Step 1: Verify Email or WhatsApp Number")
    cc_col, target_col = st.columns([1.2, 3])
    country_code = cc_col.selectbox(
        "Country Code",
        ["+91", "+1", "+44", "+971", "+65", "+61", "+49", "+81"],
        index=0,
        key="otp_country_code",
    )
    raw_otp_target = target_col.text_input("💬 WhatsApp No. or Email", key="otp_target")
    cleaned_raw = raw_otp_target.strip()
    digits_only = "".join(ch for ch in cleaned_raw if ch.isdigit())
    if cleaned_raw and "@" not in cleaned_raw and not cleaned_raw.startswith("+") and cleaned_raw.replace(" ", "").replace("-", "").isdigit():
        otp_target = f"{country_code}{digits_only}"
    else:
        otp_target = cleaned_raw

    btn_label = "📧 Send OTP via Email" if "@" in cleaned_raw else "💬 Send OTP on WhatsApp"
    if st.button(btn_label, type="secondary"):
        try:
            with st.spinner("Sending verification code..."):
                info = request_patient_otp(otp_target)
            st.success(info["message"])
            if info.get("prototype_mode") and info.get("prototype_otp"):
                st.warning(
                    f"Local Prototype Mode (simulated OTP — development only): {info['prototype_otp']}"
                )
        except (OtpDeliveryError, ValueError) as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    otp_code = st.text_input("Enter 6-Digit OTP", max_chars=6)
    if st.button("✅ Verify OTP", type="secondary"):
        try:
            with st.spinner("Verifying code..."):
                verify_patient_otp(otp_target, otp_code)
            norm_target, _ = validate_and_normalize_contact(otp_target)
            st.session_state["otp_verified_contact"] = norm_target
            st.success("Verified! Now complete Step 2 below.")
        except (AuthenticationError, ValueError) as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    st.subheader("Step 2: Profile & Plain-Language Consent")
    verified_contact = st.session_state.get("otp_verified_contact", "")
    default_email = verified_contact if "@" in verified_contact else ""
    default_phone = "" if "@" in verified_contact else verified_contact

    with st.form("patient_register_form"):
        full_name = st.text_input("Full Name")
        email = st.text_input("Email (optional if using phone)", value=default_email)
        phone = st.text_input("Phone (optional if using email)", value=default_phone)
        password = st.text_input("Create Password (8+ chars, A-Z, a-z, 0-9)", type="password")
        age = st.number_input("Age", min_value=0, max_value=125, value=25)
        sex = st.selectbox("Sex", ["female", "male", "other"])

        render_banner(
            f"Your photos are encrypted and kept private. Closed cases are deleted after "
            f"{settings.retention_days} days (with a {settings.retention_notice_days}-day notice), "
            "or earlier if you request deletion.",
            variant="info",
            icon="🔒",
        )
        consent_screening = st.checkbox(
            "I understand this is a screening aid only (not a diagnosis) and consent to image screening."
        )
        consent_training = st.checkbox(
            "Optional: I also consent to anonymised image use (with no name/ID) to improve the AI model."
        )
        reg_submit = st.form_submit_button("✅ Create Patient Account", type="primary")

    if reg_submit:
        try:
            res = register_patient(
                full_name=full_name,
                email=email or None,
                phone=phone or None,
                password=password,
                age=int(age),
                sex=sex,
                consent_screening=consent_screening,
                consent_training_images=consent_training,
                preferred_language=lang,
            )
            st.success(f"Account ready! Your Patient ID is {res['patient_code']}. Switch to Sign In.")
        except (AuthenticationError, ValueError) as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


def _render_forced_password_change(session) -> None:
    render_banner(
        "First-time doctor sign-in: please set a new personal password before viewing patients.",
        variant="caution",
        icon="🔑",
    )
    with st.form("force_pw_change"):
        cur_pw = st.text_input("Temporary Password", type="password")
        new_pw = st.text_input("New Strong Password", type="password")
        submitted = st.form_submit_button("Update Password", type="primary")
    if submitted:
        try:
            updated = change_password(session, cur_pw, new_pw)
            st.session_state["auth_session"] = updated
            st.success("Password updated.")
            st.rerun()
        except (AuthenticationError, ValueError) as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


def main() -> None:
    inject_theme_css()
    init_database()
    session = st.session_state.get("auth_session")

    if session is None:
        _render_auth_panel()
        return

    try:
        fresh_user = require_authenticated(session, allow_password_change_only=True)
    except AuthenticationError as exc:
        st.session_state.clear()
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        _render_auth_panel()
        return

    # Compact mobile top bar: language selector + sign out
    top_col1, top_col2 = st.columns([2, 1])
    with top_col1:
        lang = _select_language_widget(key="authed_lang_select")
    with top_col2:
        st.write("")
        if st.button("🚪 Sign Out", key="top_sign_out", type="secondary"):
            st.session_state.clear()
            st.rerun()

    st.caption(f"Signed in as **{fresh_user['full_name']}** (`{fresh_user['role']}`)")

    if fresh_user["must_change_password"]:
        _render_forced_password_change(session)
        return

    if fresh_user["role"] == "admin":
        workspace_tab, chat_tab = st.tabs(["🛡️ Admin Portal", "💬 Assistant"])
        with workspace_tab:
            render_admin_page(session)
        with chat_tab:
            render_chatbot_panel(session, default_language=lang)
    elif fresh_user["role"] == "doctor":
        render_doctor_view(session, language=lang)
    else:
        render_patient_flow(session, language=lang)


if __name__ == "__main__":
    main()
