"""Test-set evaluation, Table 1/Table 2 metrics, and sensitivity-focused threshold tuning.

All metrics are computed strictly from real predictions—never invented or hardcoded.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import tensorflow as tf
from sklearn.metrics import accuracy_score, confusion_matrix, roc_auc_score

from src.ml.config import BASE_DIR, DEFAULT_BODY_PART, SUPPORTED_BODY_PARTS, model_path_for_body_part
from src.ml.train import load_images_from_split_csv


def compute_classification_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    threshold: float = 0.50,
) -> dict[str, Any]:
    """Compute accuracy, sensitivity, specificity, ROC-AUC, and confusion matrix."""
    y_true_arr = np.asarray(y_true, dtype=int).ravel()
    y_prob_arr = np.asarray(y_prob, dtype=float).ravel()
    y_pred = (y_prob_arr >= threshold).astype(int)

    # Force 2x2 matrix layout [[TN, FP], [FN, TP]] even on small/imbalanced test sets
    cm = confusion_matrix(y_true_arr, y_pred, labels=[0, 1])
    tn, fp, fn, tp = (int(cm[0, 0]), int(cm[0, 1]), int(cm[1, 0]), int(cm[1, 1]))

    accuracy = float(accuracy_score(y_true_arr, y_pred))
    sensitivity = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0
    specificity = float(tn / (tn + fp)) if (tn + fp) > 0 else 0.0
    auc = float(roc_auc_score(y_true_arr, y_prob_arr)) if len(np.unique(y_true_arr)) == 2 else None

    return {
        "threshold": round(float(threshold), 3),
        "samples": int(len(y_true_arr)),
        "accuracy": round(accuracy, 4),
        "sensitivity": round(sensitivity, 4),
        "specificity": round(specificity, 4),
        "auc": round(auc, 4) if auc is not None else None,
        "confusion_matrix": {
            "tn": tn,
            "fp": fp,
            "fn": fn,
            "tp": tp,
            "matrix_2x2": [[tn, fp], [fn, tp]],
        },
    }


def tune_threshold_for_sensitivity(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    min_sensitivity: float = 0.85,
) -> dict[str, Any]:
    """Sweep probability thresholds to favour sensitivity for screening safety.

    In medical screening, missing a likely deficient case (false negative) is costlier
    than advising a confirmatory blood test (false positive). This picks the highest
    threshold that meets `min_sensitivity` while maximizing specificity.
    """
    candidates = [round(t, 2) for t in np.arange(0.10, 0.91, 0.05)]
    sweep = [compute_classification_metrics(y_true, y_prob, threshold=t) for t in candidates]

    passing = [row for row in sweep if row["sensitivity"] >= min_sensitivity]
    if passing:
        best = max(passing, key=lambda r: (r["specificity"], r["accuracy"], -r["threshold"]))
    else:
        best = max(sweep, key=lambda r: (r["sensitivity"], r["specificity"]))

    return {
        "recommended_threshold": best["threshold"],
        "recommended_metrics": best,
        "threshold_sweep": sweep,
    }


def evaluate_saved_model(
    *,
    model_path: Path,
    test_csv: Path,
    data_root: Path | None = None,
    threshold: float = 0.50,
    min_sensitivity: float | None = None,
) -> dict[str, Any]:
    """Load a trained .keras model and compute real metrics on test.csv."""
    if not model_path.exists():
        raise FileNotFoundError(
            f"Trained model not found at {model_path}. Train a model first before evaluating."
        )

    x_test, y_test = load_images_from_split_csv(test_csv, data_root=data_root)
    model = tf.keras.models.load_model(model_path)
    y_prob = model.predict(x_test, verbose=0).ravel()

    report: dict[str, Any] = {
        "model_path": str(model_path),
        "test_csv": str(test_csv),
        "table_1_metrics": compute_classification_metrics(y_test, y_prob, threshold=threshold),
    }
    report["table_2_confusion_matrix"] = report["table_1_metrics"]["confusion_matrix"]

    if min_sensitivity is not None:
        report["sensitivity_tuning"] = tune_threshold_for_sensitivity(
            y_test, y_prob, min_sensitivity=min_sensitivity
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate MobileNetV2 screening model on test.csv.")
    parser.add_argument("--body-part", choices=SUPPORTED_BODY_PARTS, default=DEFAULT_BODY_PART)
    parser.add_argument("--model-path", type=Path, default=None)
    parser.add_argument("--test-csv", type=Path, default=None)
    parser.add_argument("--data-root", type=Path, default=BASE_DIR)
    parser.add_argument("--threshold", type=float, default=0.50)
    parser.add_argument(
        "--target-sensitivity",
        type=float,
        default=0.85,
        help="Minimum sensitivity for threshold tuning sweep.",
    )
    args = parser.parse_args()

    model_path = args.model_path or model_path_for_body_part(args.body_part)
    test_csv = args.test_csv or (BASE_DIR / "data" / "splits" / args.body_part / "test.csv")

    results = evaluate_saved_model(
        model_path=model_path,
        test_csv=test_csv,
        data_root=args.data_root,
        threshold=args.threshold,
        min_sensitivity=args.target_sensitivity,
    )
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
