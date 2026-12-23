"""Upload image validation (type, size, PIL verification, OpenCV blur/quality, UUIDs)."""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_EXTENSIONS: set[str] = {".jpg", ".jpeg", ".png"}
ALLOWED_PIL_FORMATS: set[str] = {"JPEG", "PNG"}
MAX_IMAGE_BYTES: int = 5 * 1024 * 1024  # 5 MB strict upload limit

DEFAULT_MIN_BLUR_SCORE: float = 20.0
DEFAULT_MIN_BRIGHTNESS: float = 30.0
DEFAULT_MAX_BRIGHTNESS: float = 235.0
MIN_IMAGE_DIMENSION: int = 64


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails security or file-format checks."""


@dataclass(frozen=True)
class ValidatedImage:
    """Verified RGB image array and quality telemetry (never stores user filename)."""

    image_uuid: str
    safe_extension: str
    rgb_array: np.ndarray
    width: int
    height: int
    blur_score: float
    brightness_score: float
    quality_passed: bool
    quality_warnings: list[str]


def validate_uploaded_image(
    raw_bytes: bytes,
    original_filename: str,
    *,
    min_blur_score: float = DEFAULT_MIN_BLUR_SCORE,
    min_brightness: float = DEFAULT_MIN_BRIGHTNESS,
    max_brightness: float = DEFAULT_MAX_BRIGHTNESS,
) -> ValidatedImage:
    """Validate file size, extension, PIL integrity, and OpenCV blur/lighting.

    Security notes:
      - Never uses the original filename for storage; generates a random UUID.
      - Uses PIL Image.verify() before decoding pixels to reject disguised files.
    """
    if not raw_bytes:
        raise ImageValidationError("Uploaded file is empty.")

    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ImageValidationError("Image exceeds the maximum allowed size of 5 MB.")

    ext = Path(original_filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ImageValidationError("Only JPG, JPEG, and PNG images are allowed.")

    # Step 1: Verify image headers/structure with PIL
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_check:
            img_format = (img_check.format or "").upper()
            if img_format not in ALLOWED_PIL_FORMATS:
                raise ImageValidationError("File content does not match a valid JPG or PNG image.")
            img_check.verify()
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError("Invalid or corrupted image file.") from exc

    # Step 2: Re-open after verify() (PIL closes stream on verify) and normalize to RGB
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            rgb_img = img.convert("RGB")
            rgb_array = np.asarray(rgb_img, dtype=np.uint8)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError("Could not decode image pixels.") from exc

    height, width = rgb_array.shape[:2]
    if width < MIN_IMAGE_DIMENSION or height < MIN_IMAGE_DIMENSION:
        raise ImageValidationError(
            f"Image resolution is too small ({width}x{height}). Minimum is {MIN_IMAGE_DIMENSION}x{MIN_IMAGE_DIMENSION}."
        )

    # Step 3: OpenCV blur & brightness quality check
    gray = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2GRAY)
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness_score = float(np.mean(gray))

    warnings: list[str] = []
    if blur_score < min_blur_score:
        warnings.append(
            "Image appears blurry. Hold the camera steady in good light and try again."
        )
    if brightness_score < min_brightness:
        warnings.append("Image is too dark. Move to brighter natural light.")
    elif brightness_score > max_brightness:
        warnings.append("Image is overexposed. Avoid direct flash glare.")

    safe_ext = ".jpg" if img_format == "JPEG" else ".png"
    return ValidatedImage(
        image_uuid=uuid.uuid4().hex,
        safe_extension=safe_ext,
        rgb_array=rgb_array,
        width=width,
        height=height,
        blur_score=round(blur_score, 2),
        brightness_score=round(brightness_score, 2),
        quality_passed=len(warnings) == 0,
        quality_warnings=warnings,
    )


def compress_image_bytes(
    raw_bytes: bytes,
    *,
    max_edge: int = 1024,
    jpeg_quality: int = 85,
) -> bytes:
    """Compress a verified upload for low-bandwidth storage while keeping crisp detail."""
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ImageValidationError("Image exceeds the maximum allowed size of 5 MB.")
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        if max(img.size) > max_edge:
            img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=jpeg_quality, optimize=True)
        return out.getvalue()
