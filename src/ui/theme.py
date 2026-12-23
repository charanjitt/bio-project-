"""Single theme & UX helper module: colours, spacing, Noto Sans typography, and mobile-first widgets.

Design principles:
  - Mobile-first (360 px+ width), one task per screen, 48 px+ touch targets, 16 px+ text.
  - Calm teal/green health palette; amber for caution/likely_deficient (NEVER red for screening results).
  - WCAG AA contrast ratios across all text, badges, and buttons.
  - Noto Sans font stack covering English, Kannada, Devanagari (Hindi), and Telugu.
"""

from __future__ import annotations

import html
import json

import streamlit as st
import streamlit.components.v1 as components

# ---------------------------------------------------------------------------
# Design Tokens (Single Source of Truth)
# ---------------------------------------------------------------------------
COLORS = {
    "primary": "#0F766E",         # Calm clinical teal (contrast > 5.4:1 with white)
    "primary_dark": "#115E59",
    "primary_soft": "#E6F4F1",
    "bg_page": "#F4FAF9",
    "bg_card": "#FFFFFF",
    "border": "#B8DAD5",
    "text_main": "#102A27",       # High-contrast deep slate-teal (> 13:1 on white)
    "text_muted": "#2F4F4B",      # WCAG AA compliant secondary text
    # Screening status colours (NEVER red for screening outcomes)
    "normal_bg": "#DCFCE7",
    "normal_border": "#15803D",
    "normal_text": "#14532D",
    "caution_bg": "#FEF3C7",
    "caution_border": "#B45309",
    "caution_text": "#78350F",
    # Urgent clinical symptom banner (distinct from screening result badges)
    "urgent_bg": "#FFEDD5",
    "urgent_border": "#9A3412",
    "urgent_text": "#7C2D12",
}

SPACING = {
    "xs": "8px",
    "sm": "12px",
    "md": "16px",
    "lg": "24px",
    "radius": "12px",
    "touch_min": "48px",
}

FONT_STACK = (
    "'Noto Sans', 'Noto Sans Kannada', 'Noto Sans Devanagari', "
    "'Noto Sans Telugu', system-ui, -apple-system, sans-serif"
)


def inject_theme_css() -> None:
    """Inject Noto Sans fonts, 360px mobile-first layout, 48px touch targets, and WCAG AA colours."""
    st.markdown(
        f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Noto+Sans:wght@400;600;700&family=Noto+Sans+Devanagari:wght@400;600;700&family=Noto+Sans+Kannada:wght@400;600;700&family=Noto+Sans+Telugu:wght@400;600;700&display=swap');

        html, body, [class*="css"], .stApp {{
            font-family: {FONT_STACK};
            font-size: 16px;
            line-height: 1.55;
            color: {COLORS["text_main"]};
            background-color: {COLORS["bg_page"]};
        }}

        .main .block-container {{
            max-width: 480px;
            min-width: 320px;
            padding: {SPACING["md"]} {SPACING["sm"]} {SPACING["lg"]} {SPACING["sm"]};
            margin: 0 auto;
        }}

        h1 {{
            font-size: 1.55rem !important;
            color: {COLORS["primary_dark"]} !important;
            line-height: 1.3 !important;
        }}
        h2, h3 {{
            font-size: 1.25rem !important;
            color: {COLORS["text_main"]} !important;
        }}
        p, li, label, .stMarkdown, .stCaption {{
            font-size: 1rem !important;
            color: {COLORS["text_main"]};
        }}

        /* Minimum 48px touch targets on buttons, inputs, selectboxes, checkboxes */
        .stButton > button,
        .stDownloadButton > button,
        .stFormSubmitButton > button {{
            min-height: {SPACING["touch_min"]} !important;
            font-size: 1rem !important;
            font-weight: 600 !important;
            border-radius: {SPACING["radius"]} !important;
            padding: 10px 16px !important;
            border: 2px solid {COLORS["primary"]} !important;
            width: 100%;
        }}

        .stButton > button[kind="primary"],
        .stFormSubmitButton > button[kind="primary"] {{
            background-color: {COLORS["primary"]} !important;
            color: #FFFFFF !important;
        }}
        .stButton > button[kind="primary"]:hover,
        .stFormSubmitButton > button[kind="primary"]:hover {{
            background-color: {COLORS["primary_dark"]} !important;
        }}

        .stButton > button[kind="secondary"],
        .stFormSubmitButton > button[kind="secondary"] {{
            background-color: {COLORS["bg_card"]} !important;
            color: {COLORS["primary_dark"]} !important;
        }}

        input, textarea, select, [data-baseweb="select"] > div {{
            min-height: {SPACING["touch_min"]} !important;
            font-size: 1rem !important;
            border-radius: {SPACING["radius"]} !important;
        }}

        [data-baseweb="checkbox"] {{
            min-height: {SPACING["touch_min"]};
            display: flex;
            align-items: center;
        }}

        .vs-card {{
            background: {COLORS["bg_card"]};
            border: 1.5px solid {COLORS["border"]};
            border-radius: {SPACING["radius"]};
            padding: {SPACING["md"]};
            margin-bottom: {SPACING["sm"]};
        }}

        .vs-banner {{
            border-radius: {SPACING["radius"]};
            padding: {SPACING["md"]};
            margin: {SPACING["sm"]} 0;
            font-size: 1rem;
            font-weight: 600;
            border-left: 6px solid;
        }}
        .vs-banner-normal {{
            background: {COLORS["normal_bg"]};
            border-color: {COLORS["normal_border"]};
            color: {COLORS["normal_text"]};
        }}
        .vs-banner-caution {{
            background: {COLORS["caution_bg"]};
            border-color: {COLORS["caution_border"]};
            color: {COLORS["caution_text"]};
        }}
        .vs-banner-info {{
            background: {COLORS["primary_soft"]};
            border-color: {COLORS["primary"]};
            color: {COLORS["text_main"]};
        }}
        .vs-banner-urgent {{
            background: {COLORS["urgent_bg"]};
            border-color: {COLORS["urgent_border"]};
            color: {COLORS["urgent_text"]};
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_banner(message: str, *, variant: str = "info", icon: str = "") -> None:
    """Render a WCAG AA calm health banner (never red for screening results)."""
    allowed = {"normal", "caution", "info", "urgent"}
    tone = variant if variant in allowed else "info"
    safe_msg = html.escape(message)
    safe_icon = f"{html.escape(icon)} " if icon else ""
    st.markdown(
        f'<div class="vs-banner vs-banner-{tone}">{safe_icon}{safe_msg}</div>',
        unsafe_allow_html=True,
    )


def render_eyelid_photo_guide_svg() -> None:
    """Render an offline-safe illustrated visual guide for rural health workers."""
    st.markdown(
        f"""
        <div class="vs-card" style="text-align:center;">
          <svg viewBox="0 0 320 170" width="100%" style="max-width:300px;" role="img"
               aria-label="Illustration showing how to gently pull down the lower eyelid in natural daylight">
            <rect x="4" y="4" width="312" height="162" rx="14" fill="{COLORS["primary_soft"]}" stroke="{COLORS["border"]}" stroke-width="2"/>
            <!-- Sun / daylight icon -->
            <circle cx="42" cy="36" r="12" fill="#F59E0B"/>
            <text x="62" y="41" font-size="13" font-weight="700" fill="{COLORS["text_main"]}">1. Bright Daylight (No Flash)</text>
            <!-- Eye outline -->
            <path d="M85,95 Q160,55 235,95 Q160,138 85,95 Z" fill="#FFFFFF" stroke="{COLORS["text_main"]}" stroke-width="3"/>
            <circle cx="160" cy="92" r="20" fill="#1F2937"/>
            <circle cx="166" cy="86" r="5" fill="#FFFFFF"/>
            <!-- Lower inner eyelid (conjunctiva) gently pulled down -->
            <path d="M108,108 Q160,132 212,108 Q160,122 108,108 Z" fill="#F59E8B" stroke="{COLORS["caution_border"]}" stroke-width="1.5"/>
            <!-- Finger gently pulling down -->
            <path d="M160,132 L160,156" stroke="{COLORS["primary_dark"]}" stroke-width="6" stroke-linecap="round"/>
            <polygon points="160,138 153,128 167,128" fill="{COLORS["primary_dark"]}"/>
            <text x="160" y="158" text-anchor="middle" font-size="12" font-weight="600" fill="{COLORS["primary_dark"]}">
              2. Gently pull lower eyelid down &amp; hold steady
            </text>
          </svg>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_listen_button(text_to_speak: str, *, language_code: str, button_label: str) -> None:
    """Render a 48px accessible Listen (text-to-speech) button via Web Speech API."""
    lang_map = {
        "en": "en-IN",
        "kn": "kn-IN",
        "hi": "hi-IN",
        "te": "te-IN",
    }
    bcp47 = lang_map.get(language_code, "en-IN")
    payload_text = json.dumps(text_to_speak)
    payload_lang = json.dumps(bcp47)
    safe_label = html.escape(button_label)

    components.html(
        f"""
        <div style="font-family: {FONT_STACK};">
          <button id="vs-tts-btn"
            style="width:100%; min-height:48px; border-radius:12px; border:2px solid {COLORS["primary"]};
                   background:{COLORS["bg_card"]}; color:{COLORS["primary_dark"]};
                   font-size:16px; font-weight:600; cursor:pointer; padding:10px 14px;">
            {safe_label}
          </button>
          <div id="vs-tts-note" style="font-size:13px; color:{COLORS["text_muted"]}; margin-top:4px;"></div>
        </div>
        <script>
          const btn = document.getElementById("vs-tts-btn");
          const note = document.getElementById("vs-tts-note");
          btn.addEventListener("click", () => {{
            if (!("speechSynthesis" in window)) {{
              note.textContent = "Audio playback is not supported on this browser.";
              return;
            }}
            window.speechSynthesis.cancel();
            const utter = new SpeechSynthesisUtterance({payload_text});
            utter.lang = {payload_lang};
            utter.rate = 0.92;
            window.speechSynthesis.speak(utter);
            note.textContent = "Playing audio...";
          }});
        </script>
        """,
        height=78,
    )


def friendly_error_message(exc: Exception) -> str:
    """Translate technical exceptions into calm, non-technical messages that leak nothing."""
    msg = str(exc).strip()
    lower = msg.lower()
    if "no trained mobilenetv2 checkpoint" in lower:
        return (
            "The AI model is not trained yet. You can turn on Demo Mode below to test the workflow, "
            "or ask your administrator to load the trained model."
        )
    if "exceeds the maximum allowed size" in lower or "5 mb" in lower:
        return "This photo is larger than 5 MB. Please choose a smaller JPG or PNG photo."
    if "blurry" in lower or "too dark" in lower or "overexposed" in lower:
        return msg  # Already written in friendly plain language
    if "invalid or corrupted" in lower or "could not decode" in lower or "only jpg" in lower:
        return "We could not read that file as a clear JPG or PNG photo. Please take another photo."
    if "permission" in lower or "not found or access denied" in lower:
        return "You do not have access to open this record."
    if "expired" in lower and "doctor" in lower:
        return "Your 6-month doctor access period has ended. Please visit the Verification Admin office to renew."
    if "temporarily locked" in lower:
        return "Too many wrong tries. For your safety, please wait 15 minutes before trying again."
    if "invalid credentials" in lower:
        return "The email/phone or password did not match. Please check and try again."
    return msg or "Something went wrong. Please try again."
