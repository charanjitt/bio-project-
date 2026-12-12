"""Image quality checks, Gray-World normalization, and physiological feature extraction."""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from scipy.ndimage import laplace

from app.config import Settings


@dataclass(frozen=True)
class ProcessedImage:
    """Normalized image tensor and extracted quality/colorimetry metrics."""

    width: int
    height: int
    blur_score: float
    brightness_score: float
    mean_rgb: tuple[float, float, float]
    pallor_index: float
    erythema_index: float
    texture_variance: float
    quality_passed: bool
    model_input: np.ndarray  # Shape (224, 224, 3), float32 in [0, 1]


def _gray_world_normalize(rgb: np.ndarray) -> np.ndarray:
    """Apply Gray-World white balance to reduce ambient lighting color cast."""
    arr = rgb.astype(np.float32)
    channel_means = np.maximum(arr.mean(axis=(0, 1)), 1.0)
    gray_mean = float(channel_means.mean())
    scale = gray_mean / channel_means
    balanced = np.clip(arr * scale[None, None, :], 0.0, 255.0)
    return balanced


def _center_roi_crop(rgb: np.ndarray, fraction: float = 0.70) -> np.ndarray:
    """Extract central region-of-interest crop to suppress peripheral background noise."""
    h, w, _ = rgb.shape
    ch = max(int(h * fraction), 1)
    cw = max(int(w * fraction), 1)
    y0 = max((h - ch) // 2, 0)
    x0 = max((w - cw) // 2, 0)
    return rgb[y0 : y0 + ch, x0 : x0 + cw]


def analyze_image_bytes(raw_bytes: bytes, settings: Settings) -> ProcessedImage:
    """Decode uploaded bytes, compute quality metrics, and prepare normalized 224x224 tensor."""
    if not raw_bytes:
        raise ValueError("Uploaded image file is empty.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            width, height = img.size
            if width < 32 or height < 32:
                raise ValueError(f"Image resolution {width}x{height} is too small (minimum 32x32).")

            rgb_full = np.asarray(img, dtype=np.float32)
            resized = img.resize((224, 224), Image.Resampling.BILINEAR)
            rgb_224 = np.asarray(resized, dtype=np.float32)
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Invalid or unsupported image file.") from exc

    roi = _center_roi_crop(rgb_full, fraction=0.70)
    roi_balanced = _gray_world_normalize(roi)

    # Grayscale luminance for blur and brightness
    gray = 0.299 * roi[:, :, 0] + 0.587 * roi[:, :, 1] + 0.114 * roi[:, :, 2]
    blur_score = float(np.var(laplace(gray)))
    brightness_score = float(np.mean(gray))
    texture_variance = float(np.std(gray))

    r_mean, g_mean, b_mean = (
        float(roi_balanced[:, :, 0].mean()),
        float(roi_balanced[:, :, 1].mean()),
        float(roi_balanced[:, :, 2].mean()),
    )

    # Physiological colorimetry proxies:
    # - erythema_index: excess redness relative to green/blue channels
    # - pallor_index: high luminance combined with low redness contrast
    redness_contrast = (r_mean - 0.5 * (g_mean + b_mean)) / 255.0
    erythema_index = float(np.clip(redness_contrast, -1.0, 1.0))
    pallor_index = float(np.clip((brightness_score / 255.0) - max(redness_contrast, 0.0), 0.0, 1.0))

    quality_passed = bool(
        blur_score >= settings.min_blur_score
        and settings.min_brightness <= brightness_score <= settings.max_brightness
    )

    model_input = (_gray_world_normalize(rgb_224) / 255.0).astype(np.float32)

    return ProcessedImage(
        width=width,
        height=height,
        blur_score=round(blur_score, 3),
        brightness_score=round(brightness_score, 3),
        mean_rgb=(round(r_mean, 2), round(g_mean, 2), round(b_mean, 2)),
        pallor_index=round(pallor_index, 4),
        erythema_index=round(erythema_index, 4),
        texture_variance=round(texture_variance, 3),
        quality_passed=quality_passed,
        model_input=model_input,
    )
