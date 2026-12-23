"""Phase 3 tests: person-level split, upload validation, MobileNetV2, eval, Grad-CAM."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from PIL import Image

from src.ml.evaluate import compute_classification_metrics, tune_threshold_for_sensitivity
from src.ml.gradcam import generate_gradcam
from src.ml.image_validation import ImageValidationError, validate_uploaded_image
from src.ml.split_data import split_dataset_by_person
from src.ml.train import build_mobilenetv2_model, unfreeze_for_finetuning


def _make_image_bytes(width: int = 128, height: int = 128, *, noisy: bool = True, fmt: str = "JPEG") -> bytes:
    rng = np.random.default_rng(7)
    if noisy:
        arr = rng.integers(35, 220, size=(height, width, 3), dtype=np.uint8)
    else:
        arr = np.full((height, width, 3), 120, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format=fmt)
    return buf.getvalue()


def test_split_dataset_by_person_has_zero_leakage(tmp_path: Path) -> None:
    rows = []
    for i in range(20):
        pid = f"P{i:03d}"
        lbl = "likely_deficient" if i % 2 == 0 else "normal"
        hb = 9.5 if lbl == "likely_deficient" else 13.8
        # Multiple images per person to verify person-level grouping
        for j in range(3):
            rows.append(
                {
                    "person_id": pid,
                    "image_path": f"imgs/{pid}_{j}.jpg",
                    "body_part": "eyelid",
                    "label": lbl,
                    "hb_value": hb,
                }
            )
    # Add another body_part row that should be filtered out for eyelid
    rows.append(
        {
            "person_id": "P999",
            "image_path": "imgs/P999_0.jpg",
            "body_part": "tongue",
            "label": "normal",
            "hb_value": 14.0,
        }
    )

    labels_csv = tmp_path / "labels.csv"
    pd.DataFrame(rows).to_csv(labels_csv, index=False)

    out_dir = tmp_path / "splits"
    summary = split_dataset_by_person(labels_csv, out_dir, body_part="eyelid")

    train_df = pd.read_csv(out_dir / "train.csv")
    val_df = pd.read_csv(out_dir / "val.csv")
    test_df = pd.read_csv(out_dir / "test.csv")

    train_p = set(train_df["person_id"])
    val_p = set(val_df["person_id"])
    test_p = set(test_df["person_id"])

    assert train_p.isdisjoint(val_p)
    assert train_p.isdisjoint(test_p)
    assert val_p.isdisjoint(test_p)
    assert summary["train_persons"] + summary["val_persons"] + summary["test_persons"] == 20
    assert "P999" not in (train_p | val_p | test_p)


def test_image_validation_checks_type_size_pil_and_blur() -> None:
    valid_jpg = _make_image_bytes(128, 128, noisy=True, fmt="JPEG")
    res = validate_uploaded_image(valid_jpg, "my_eye_photo.jpg")
    assert res.quality_passed is True
    assert res.safe_extension == ".jpg"
    assert len(res.image_uuid) == 32  # Random UUID hex, not original filename

    # Flat uniform image fails OpenCV blur quality check
    blurry_png = _make_image_bytes(128, 128, noisy=False, fmt="PNG")
    blur_res = validate_uploaded_image(blurry_png, "blurry.png")
    assert blur_res.quality_passed is False
    assert blur_res.blur_score == 0.0

    # Reject disallowed extension
    with pytest.raises(ImageValidationError, match="JPG, JPEG, and PNG"):
        validate_uploaded_image(valid_jpg, "photo.gif")

    # Reject disguised non-image bytes with .jpg extension
    with pytest.raises(ImageValidationError):
        validate_uploaded_image(b"not really a jpeg file", "fake.jpg")

    # Reject > 5 MB upload
    oversized = b"x" * (5 * 1024 * 1024 + 1)
    with pytest.raises(ImageValidationError, match="5 MB"):
        validate_uploaded_image(oversized, "huge.jpg")


def test_mobilenetv2_architecture_and_finetuning_layers() -> None:
    model, base_model = build_mobilenetv2_model(weights=None, dropout_rate=0.3)
    assert model.input_shape == (None, 224, 224, 3)
    assert model.output_shape == (None, 1)
    assert base_model.trainable is False

    trainable_after_unfreeze = unfreeze_for_finetuning(
        model, base_model, num_layers_to_unfreeze=30, finetune_lr=1e-5
    )
    assert 0 < trainable_after_unfreeze <= 30
    assert float(model.optimizer.learning_rate.numpy()) == pytest.approx(1e-5)


def test_evaluation_metrics_and_threshold_tuning() -> None:
    y_true = np.array([0, 0, 0, 1, 1, 1])
    y_prob = np.array([0.1, 0.2, 0.6, 0.4, 0.8, 0.9])

    m_default = compute_classification_metrics(y_true, y_prob, threshold=0.50)
    assert m_default["confusion_matrix"]["matrix_2x2"] == [[2, 1], [1, 2]]
    assert m_default["sensitivity"] == pytest.approx(2 / 3, abs=1e-3)
    assert m_default["specificity"] == pytest.approx(2 / 3, abs=1e-3)
    assert m_default["auc"] is not None

    tuned = tune_threshold_for_sensitivity(y_true, y_prob, min_sensitivity=1.0)
    assert tuned["recommended_threshold"] <= 0.40
    assert tuned["recommended_metrics"]["sensitivity"] == 1.0


def test_gradcam_produces_normalized_heatmap_and_overlay() -> None:
    model, _ = build_mobilenetv2_model(weights=None, dropout_rate=0.3)
    sample_rgb = np.random.default_rng(1).integers(0, 255, size=(224, 224, 3), dtype=np.uint8)

    heatmap, overlay, prob = generate_gradcam(model, sample_rgb)
    assert heatmap.shape == (224, 224)
    assert float(heatmap.min()) >= 0.0
    assert float(heatmap.max()) <= 1.0
    assert overlay.shape == (224, 224, 3)
    assert overlay.dtype == np.uint8
    assert 0.0 <= prob <= 1.0
