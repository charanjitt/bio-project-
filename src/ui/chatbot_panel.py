"""Streamlit multilingual hybrid chatbot UI (English, Kannada, Hindi, Telugu)."""

from __future__ import annotations

import uuid

import streamlit as st

from src.auth.permissions import AuthenticationError
from src.auth.security import AuthSession
from src.chatbot.service import (
    LANGUAGE_NAMES,
    ask_chatbot,
    escalate_to_human,
    get_chat_history,
    get_guided_buttons,
    handle_guided_action,
    load_locale,
)
from src.ui.theme import friendly_error_message, render_banner


def render_chatbot_panel(session: AuthSession, *, default_language: str | None = None) -> None:
    """Render the language selector, guided buttons, human escalation, and chat window."""
    if "chat_session_id" not in st.session_state:
        st.session_state["chat_session_id"] = uuid.uuid4().hex
    chat_session_id = st.session_state["chat_session_id"]

    fallback_lang = default_language or session.preferred_language
    if fallback_lang not in LANGUAGE_NAMES:
        fallback_lang = "en"
    lang_options = list(LANGUAGE_NAMES.keys())
    selected_lang = st.selectbox(
        "🌐 Language / ಭಾಷೆ / भाषा / భాష",
        options=lang_options,
        index=lang_options.index(fallback_lang),
        format_func=lambda code: LANGUAGE_NAMES[code],
        key="chatbot_language",
    )

    locale = load_locale(selected_lang)
    ui = locale["ui"]

    st.subheader(f"💬 {ui['title']}")
    st.caption(ui["subtitle"])
    render_banner(ui["warning_banner"], variant="info", icon="🛡️")

    # Role-aware guided buttons (fixed translations from locales/*.json)
    st.markdown(f"**{ui['guided_heading']}**")
    buttons = get_guided_buttons(session.role, selected_lang)
    for btn in buttons:
        if st.button(btn["label"], key=f"guided_{selected_lang}_{btn['key']}", type="secondary"):
            try:
                handle_guided_action(
                    session,
                    topic_key=btn["key"],
                    language=selected_lang,
                    chat_session_id=chat_session_id,
                )
                st.rerun()
            except AuthenticationError as exc:
                render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    if st.button(f"🙋 {ui['talk_to_admin_btn']}", key=f"escalate_{selected_lang}", type="secondary"):
        try:
            escalate_to_human(
                session,
                language=selected_lang,
                chat_session_id=chat_session_id,
            )
            st.rerun()
        except AuthenticationError as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    st.divider()

    try:
        history = get_chat_history(session, chat_session_id=chat_session_id)
    except AuthenticationError as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    for turn in history:
        st_role = "user" if turn["role"] == "user" else "assistant"
        with st.chat_message(st_role):
            st.write(turn["message_text"])

    prompt = st.chat_input(ui["input_placeholder"])
    if prompt:
        try:
            ask_chatbot(
                session,
                user_message=prompt,
                language=selected_lang,
                chat_session_id=chat_session_id,
            )
            st.rerun()
        except AuthenticationError as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
