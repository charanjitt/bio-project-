"""Shared ML configuration for per-body-part MobileNetV2 screening models."""

from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
MODELS_DIR = BASE_DIR / "models"

# Standard MobileNetV2 input resolution
IMG_SIZE: tuple[int, int] = (224, 224)
IMG_SHAPE: tuple[int, int, int] = (224, 224, 3)

# Scope: eyelid (conjunctiva/anaemia) built first; others share the same interface
SUPPORTED_BODY_PARTS: tuple[str, ...] = ("eyelid", "tongue", "nails", "skin")
DEFAULT_BODY_PART: str = "eyelid"

# Mandatory screening disclaimer shown on every result
SCREENING_DISCLAIMER = (
    "This is a screening aid only, not a medical diagnosis. "
    "Please confirm with a blood test and consult a doctor."
)

# Binary label mapping (1 = likely_deficient, 0 = normal)
LABEL_TO_INT: dict[str, int] = {
    "normal": 0,
    "likely_deficient": 1,
}
INT_TO_LABEL: dict[int, str] = {
    0: "normal",
    1: "likely_deficient",
}


def model_path_for_body_part(body_part: str, models_dir: Path | None = None) -> Path:
    """Return the dedicated .keras checkpoint path for a given body part."""
    if body_part not in SUPPORTED_BODY_PARTS:
        raise ValueError(
            f"Unsupported body_part '{body_part}'. Choose from: {SUPPORTED_BODY_PARTS}"
        )
    target_dir = models_dir or MODELS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / f"{body_part}_mobilenetv2.keras"
