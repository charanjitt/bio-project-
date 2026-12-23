"""Split labels.csv into train/val/test (70/15/15) strictly by person_id.

Splitting by person instead of by image prevents data leakage: multiple photos
from the same patient will never appear in both training and test sets.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
from sklearn.model_selection import train_test_split

from src.ml.config import BASE_DIR, DEFAULT_BODY_PART, LABEL_TO_INT, SUPPORTED_BODY_PARTS

REQUIRED_COLUMNS = {"person_id", "image_path", "body_part", "label", "hb_value"}


def normalize_label(raw_value: object) -> int:
    """Convert text or numeric labels into binary integer (0=normal, 1=likely_deficient)."""
    text = str(raw_value).strip().lower()
    if text in {"1", "likely_deficient", "deficient", "anaemic", "anemic"}:
        return LABEL_TO_INT["likely_deficient"]
    if text in {"0", "normal", "healthy", "non_deficient"}:
        return LABEL_TO_INT["normal"]
    raise ValueError(f"Unrecognized label value: {raw_value!r}")


def split_dataset_by_person(
    labels_csv: Path,
    output_dir: Path,
    *,
    body_part: str = DEFAULT_BODY_PART,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    random_state: int = 42,
) -> dict[str, int]:
    """Read labels.csv and write person-disjoint train.csv, val.csv, test.csv."""
    if body_part not in SUPPORTED_BODY_PARTS:
        raise ValueError(f"Unsupported body_part: {body_part}")
    if abs((train_ratio + val_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("train_ratio + val_ratio + test_ratio must sum to 1.0.")
    if not labels_csv.exists():
        raise FileNotFoundError(f"labels.csv not found at {labels_csv}")

    df = pd.read_csv(labels_csv)
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"labels.csv is missing required columns: {sorted(missing)}")

    # Filter to a single body part (separate model per body part)
    df = df[df["body_part"].astype(str).str.strip().str.lower() == body_part].copy()
    if df.empty:
        raise ValueError(f"No rows found for body_part='{body_part}' in {labels_csv}")

    df["person_id"] = df["person_id"].astype(str).str.strip()
    df["binary_label"] = df["label"].apply(normalize_label)

    # Build one row per unique person_id for person-level splitting
    person_df = (
        df.groupby("person_id", as_index=False)["binary_label"]
        .max()
        .sort_values("person_id")
        .reset_index(drop=True)
    )
    if len(person_df) < 3:
        raise ValueError(
            f"Need at least 3 distinct persons to create train/val/test splits (found {len(person_df)})."
        )

    persons = person_df["person_id"].tolist()
    person_labels = person_df["binary_label"].tolist()

    # Stratify by person label when each class has enough unique persons
    can_stratify_first = person_df["binary_label"].value_counts().min() >= 2
    train_persons, temp_persons, _, temp_labels = train_test_split(
        persons,
        person_labels,
        test_size=(val_ratio + test_ratio),
        random_state=random_state,
        stratify=person_labels if can_stratify_first else None,
    )

    val_share_of_temp = val_ratio / (val_ratio + test_ratio)
    can_stratify_second = (
        len(set(temp_labels)) > 1
        and min(temp_labels.count(lbl) for lbl in set(temp_labels)) >= 2
        and len(temp_persons) >= 2
    )
    val_persons, test_persons = train_test_split(
        temp_persons,
        test_size=(1.0 - val_share_of_temp),
        random_state=random_state,
        stratify=temp_labels if can_stratify_second else None,
    )

    train_set = set(train_persons)
    val_set = set(val_persons)
    test_set = set(test_persons)

    # Hard assertion: guarantee zero person overlap across splits
    assert train_set.isdisjoint(val_set), "Data leakage: person overlap in train/val!"
    assert train_set.isdisjoint(test_set), "Data leakage: person overlap in train/test!"
    assert val_set.isdisjoint(test_set), "Data leakage: person overlap in val/test!"

    train_df = df[df["person_id"].isin(train_set)].copy()
    val_df = df[df["person_id"].isin(val_set)].copy()
    test_df = df[df["person_id"].isin(test_set)].copy()

    output_dir.mkdir(parents=True, exist_ok=True)
    train_df.to_csv(output_dir / "train.csv", index=False)
    val_df.to_csv(output_dir / "val.csv", index=False)
    test_df.to_csv(output_dir / "test.csv", index=False)

    return {
        "train_images": len(train_df),
        "val_images": len(val_df),
        "test_images": len(test_df),
        "train_persons": len(train_set),
        "val_persons": len(val_set),
        "test_persons": len(test_set),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Split labels.csv into person-disjoint train/val/test (70/15/15) CSVs."
    )
    parser.add_argument(
        "--labels-csv",
        type=Path,
        default=BASE_DIR / "data" / "labels.csv",
        help="Path to labels.csv (person_id, image_path, body_part, label, hb_value).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output folder for train.csv, val.csv, test.csv (default: data/splits/<body_part>).",
    )
    parser.add_argument(
        "--body-part",
        choices=SUPPORTED_BODY_PARTS,
        default=DEFAULT_BODY_PART,
        help="Body part model to split data for (default: eyelid).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    args = parser.parse_args()

    out_dir = args.output_dir or (BASE_DIR / "data" / "splits" / args.body_part)
    summary = split_dataset_by_person(
        args.labels_csv, out_dir, body_part=args.body_part, random_state=args.seed
    )
    print(f"Person-level split complete for '{args.body_part}' -> {out_dir}")
    for key, val in summary.items():
        print(f"  {key}: {val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
