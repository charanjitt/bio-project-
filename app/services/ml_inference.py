"""ML inference service for vitamin deficiency screening."""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.config import DEFAULT_TARGET_BY_REGION, Settings
from app.services.image_analysis import ProcessedImage


@dataclass(frozen=True)
class InferenceResult:
    """Normalized prediction output returned by the screening inference engine."""

    model_name: str
    model_version: str
    model_mode: str
    target_vitamin: str
    predicted_label: str
    deficiency_probability: float
    confidence_score: float
    feature_summary: dict[str, Any]


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


@lru_cache(maxsize=8)
def _load_keras_checkpoint(model_path_str: str):
    """Load and cache a trained Keras .keras model checkpoint from disk."""
    import tensorflow as tf

    return tf.keras.models.load_model(model_path_str)


def _checkpoint_path(settings: Settings, body_region: str, backbone: str) -> Path:
    return settings.model_dir / f"{body_region}_{backbone}.keras"


def _score_physiological_baseline(
    processed: ProcessedImage,
    body_region: str,
) -> tuple[float, dict[str, Any]]:
    """
    Deterministic, calibrated physiological colorimetry & texture scorer.

    Used automatically as a fallback when no fine-tuned .keras weights exist for
    the requested (body_region, backbone) pair.
    """
    pallor = processed.pallor_index
    erythema = processed.erythema_index
    tex_norm = min(processed.texture_variance / 64.0, 1.5)

    if body_region == "eyes":
        # Pale lower conjunctiva -> higher pallor_index, lower redness
        logit = 3.2 * (pallor - 0.55) - 1.8 * erythema
        signal_driver = "conjunctival_pallor"
    elif body_region == "tongue":
        # B12/folate glossitis -> smooth (lower texture variance) + beefy redness
        logit = 2.6 * (erythema - 0.12) + 1.4 * (0.45 - tex_norm)
        signal_driver = "glossitis_erythema_and_smoothness"
    elif body_region == "nails":
        # Nail pallor + ridging/brittleness texture variance
        logit = 2.4 * (pallor - 0.52) + 1.1 * (tex_norm - 0.50)
        signal_driver = "nail_bed_pallor_and_ridging"
    else:  # skin
        # Skin pallor / dullness
        logit = 2.2 * (pallor - 0.58) - 0.9 * erythema
        signal_driver = "dermal_pallor_tone"

    prob = float(np.clip(_sigmoid(logit), 0.01, 0.99))
    summary = {
        "signal_driver": signal_driver,
        "pallor_index": processed.pallor_index,
        "erythema_index": processed.erythema_index,
        "texture_variance": processed.texture_variance,
        "blur_score": processed.blur_score,
        "brightness_score": processed.brightness_score,
    }
    return prob, summary


def run_deficiency_inference(
    processed: ProcessedImage,
    body_region: str,
    backbone: str,
    settings: Settings,
    target_vitamin: str | None = None,
) -> InferenceResult:
    """Run trained CNN checkpoint if present, otherwise calibrated colorimetry baseline."""
    resolved_target = target_vitamin or DEFAULT_TARGET_BY_REGION[body_region]
    ckpt_path = _checkpoint_path(settings, body_region, backbone)

    if ckpt_path.exists():
        model = _load_keras_checkpoint(str(ckpt_path))
        batch = np.expand_dims(processed.model_input, axis=0)
        raw_prob = float(model.predict(batch, verbose=0)[0][0])
        prob = float(np.clip(raw_prob, 0.0, 1.0))
        model_mode = "trained_cnn_weights"
        model_version = "1.0.0"
        feature_summary: dict[str, Any] = {
            "checkpoint": ckpt_path.name,
            "pallor_index": processed.pallor_index,
            "erythema_index": processed.erythema_index,
            "texture_variance": processed.texture_variance,
        }
    else:
        prob, feature_summary = _score_physiological_baseline(processed, body_region)
        model_mode = "physiological_baseline_fallback"
        model_version = "0.1.0-baseline"
        feature_summary["expected_cnn_checkpoint"] = ckpt_path.name

    predicted_label = (
        "likely_deficient" if prob >= settings.deficiency_threshold else "normal"
    )
    confidence = round(max(prob, 1.0 - prob), 4)

    return InferenceResult(
        model_name=backbone,
        model_version=model_version,
        model_mode=model_mode,
        target_vitamin=resolved_target,
        predicted_label=predicted_label,
        deficiency_probability=round(prob, 4),
        confidence_score=confidence,
        feature_summary=feature_summary,
    )
