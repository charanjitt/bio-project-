"""Clinical blood-test reference evaluation and AI-vs-blood concordance analytics."""

from __future__ import annotations

import math
from typing import Any

from scipy.stats import pearsonr

from app.config import BLOOD_REFERENCE_LOWS


def evaluate_blood_panel(panel: dict[str, Any], sex: str) -> tuple[list[str], str]:
    """Identify biomarkers below clinical lower thresholds and derive overall status."""
    deficient_markers: list[str] = []
    measured_count = 0

    hb_key = f"hemoglobin_g_dl_{sex}"
    hb_cutoff = BLOOD_REFERENCE_LOWS.get(hb_key, BLOOD_REFERENCE_LOWS["hemoglobin_g_dl_other"])

    marker_cutoffs: list[tuple[str, float]] = [
        ("hemoglobin_g_dl", hb_cutoff),
        ("ferritin_ng_ml", BLOOD_REFERENCE_LOWS["ferritin_ng_ml"]),
        ("vitamin_b12_pg_ml", BLOOD_REFERENCE_LOWS["vitamin_b12_pg_ml"]),
        ("folate_ng_ml", BLOOD_REFERENCE_LOWS["folate_ng_ml"]),
        ("vitamin_d_ng_ml", BLOOD_REFERENCE_LOWS["vitamin_d_ng_ml"]),
        ("zinc_ug_dl", BLOOD_REFERENCE_LOWS["zinc_ug_dl"]),
        ("biotin_pg_ml", BLOOD_REFERENCE_LOWS["biotin_pg_ml"]),
    ]

    for field, cutoff in marker_cutoffs:
        val = panel.get(field)
        if val is not None:
            measured_count += 1
            if float(val) < cutoff:
                deficient_markers.append(field)

    if measured_count == 0:
        return [], "inconclusive"
    status = "deficient" if deficient_markers else "normal"
    return deficient_markers, status


# Maps screening target/region to specific blood biomarkers
TARGET_TO_MARKERS: dict[str, tuple[str, ...]] = {
    "iron": ("hemoglobin_g_dl", "ferritin_ng_ml"),
    "vitamin_b12": ("vitamin_b12_pg_ml", "folate_ng_ml"),
    "folate": ("folate_ng_ml", "vitamin_b12_pg_ml"),
    "biotin_zinc": ("biotin_pg_ml", "zinc_ug_dl", "ferritin_ng_ml", "hemoglobin_g_dl"),
    "vitamin_d_c": ("vitamin_d_ng_ml",),
}


def derive_ground_truth_label(
    target_vitamin: str,
    deficient_markers: list[str],
    blood_row: dict[str, Any],
) -> str:
    """
    Determine ground truth label ('likely_deficient' or 'normal') from a blood test.

    Prioritizes biomarkers directly linked to the predicted vitamin/region; falls back
    to overall blood panel status if those specific markers were not included.
    """
    relevant_markers = TARGET_TO_MARKERS.get(target_vitamin, ())
    measured_relevant = [m for m in relevant_markers if blood_row.get(m) is not None]

    if measured_relevant:
        is_def = any(m in deficient_markers for m in measured_relevant)
        return "likely_deficient" if is_def else "normal"

    clinical_status = blood_row.get("clinical_status")
    if clinical_status == "deficient":
        return "likely_deficient"
    if clinical_status == "normal":
        return "normal"
    raise ValueError("Blood test is inconclusive and cannot establish ground truth.")


def _safe_div(num: int | float, den: int | float) -> float | None:
    return round(float(num) / float(den), 4) if den > 0 else None


def _safe_pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    r_val, _ = pearsonr(xs, ys)
    if math.isnan(r_val):
        return None
    return round(float(r_val), 4)


def compute_evaluation_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute confusion matrix, clinical screening metrics, and lab correlations."""
    tp = fp = tn = fn = 0
    hb_probs: list[float] = []
    hb_vals: list[float] = []
    b12_probs: list[float] = []
    b12_vals: list[float] = []
    by_region: dict[str, dict[str, int]] = {}

    for row in rows:
        pred = row["predicted_label"]
        truth = row["ground_truth_label"]
        region = row["body_region"]
        prob = float(row["deficiency_probability"])

        bucket = by_region.setdefault(region, {"total": 0, "concordant": 0, "tp": 0, "fp": 0, "tn": 0, "fn": 0})
        bucket["total"] += 1

        if pred == "likely_deficient" and truth == "likely_deficient":
            tp += 1
            bucket["tp"] += 1
            bucket["concordant"] += 1
        elif pred == "likely_deficient" and truth == "normal":
            fp += 1
            bucket["fp"] += 1
        elif pred == "normal" and truth == "normal":
            tn += 1
            bucket["tn"] += 1
            bucket["concordant"] += 1
        else:
            fn += 1
            bucket["fn"] += 1

        if row.get("hemoglobin_g_dl") is not None:
            hb_probs.append(prob)
            hb_vals.append(float(row["hemoglobin_g_dl"]))
        if row.get("vitamin_b12_pg_ml") is not None:
            b12_probs.append(prob)
            b12_vals.append(float(row["vitamin_b12_pg_ml"]))

    total = len(rows)
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = (
        round(2 * precision * recall / (precision + recall), 4)
        if precision is not None and recall is not None and (precision + recall) > 0
        else None
    )

    region_summary: dict[str, dict[str, Any]] = {}
    for region, counts in by_region.items():
        region_summary[region] = {
            **counts,
            "accuracy": _safe_div(counts["concordant"], counts["total"]),
            "sensitivity_recall": _safe_div(counts["tp"], counts["tp"] + counts["fn"]),
            "specificity": _safe_div(counts["tn"], counts["tn"] + counts["fp"]),
        }

    return {
        "total_paired_comparisons": total,
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "accuracy": _safe_div(tp + tn, total),
        "sensitivity_recall": recall,
        "specificity": _safe_div(tn, tn + fp),
        "precision": precision,
        "f1_score": f1,
        "hemoglobin_pearson_r": _safe_pearson(hb_probs, hb_vals),
        "vitamin_b12_pearson_r": _safe_pearson(b12_probs, b12_vals),
        "by_region": region_summary,
    }
