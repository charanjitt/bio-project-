"""Phase 8 tests: mobile-first UX theme, translations, image compression, friendly errors."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

from src.chatbot.service import load_locale
from src.ml.image_validation import compress_image_bytes, validate_uploaded_image
from src.ui.theme import COLORS, friendly_error_message


def test_locales_include_mobile_app_strings_and_safe_normal_copy() -> None:
    for code in ("en", "kn", "hi", "te"):
        loc = load_locale(code)
        app_txt = loc["app"]
        for key in (
            "title",
            "nav_new_check",
            "nav_my_results",
            "nav_help",
            "symptom_urgent",
            "find_doctor_btn",
            "retake_btn",
            "listen_btn",
            "low_conf_retake",
            "explain_normal",
            "disclaimer",
            "delete_step2",
        ):
            assert app_txt.get(key), f"Missing app.{key} in {code}.json"

    # Ensure English 'normal' explanation explicitly clarifies it does NOT mean healthy
    en_norm = load_locale("en")["app"]["explain_normal"].lower()
    assert "not mean you are guaranteed to be healthy" in en_norm


def test_theme_uses_calm_teal_green_amber_palette() -> None:
    assert COLORS["caution_border"].lower() == "#b45309"  # Amber, not red
    assert COLORS["normal_border"].lower() == "#15803d"   # Calm green
    assert COLORS["primary"].lower() == "#0f766e"         # Calm teal


def test_compress_image_bytes_downsizes_large_upload() -> None:
    rng = np.random.default_rng(11)
    large_arr = rng.integers(30, 220, size=(1600, 2000, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(large_arr).save(buf, format="JPEG", quality=98)
    raw_jpg = buf.getvalue()

    compressed = compress_image_bytes(raw_jpg, max_edge=1024, jpeg_quality=82)
    assert len(compressed) < len(raw_jpg)
    validated = validate_uploaded_image(compressed, "compressed.jpg")
    assert max(validated.width, validated.height) <= 1024


def test_friendly_error_message_masks_technical_details() -> None:
    msg = friendly_error_message(RuntimeError("Invalid or corrupted image file."))
    assert "could not read" in msg.lower()
    msg2 = friendly_error_message(RuntimeError("Invalid credentials."))
    assert "did not match" in msg2.lower()
