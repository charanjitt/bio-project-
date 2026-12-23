"""Synthetic dataset & pipeline demo helper (DEMO ONLY, not real predictions).

Allows developers to test split_data.py -> train.py -> evaluate.py -> gradcam.py
and the Streamlit upload workflow before real clinical eyelid photos are collected.
Never use synthetic demo outputs for clinical claims or evaluation report tables.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
from PIL import Image

from src.ml.config import BASE_DIR, DEFAULT_BODY_PART, IMG_SIZE

DEMO_WARNING_LABEL = "DEMO ONLY, not real predictions"


def generate_synthetic_dataset(
    output_dir: Path | None = None,
    *,
    num_persons: int = 12,
    images_per_person: int = 2,
    body_part: str = DEFAULT_BODY_PART,
    seed: int = 42,
) -> Path:
    """Create tiny synthetic RGB images and labels.csv for pipeline verification."""
    target_dir = output_dir or (BASE_DIR / "data" / "demo_synthetic")
    img_dir = target_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(seed)
    rows: list[dict[str, object]] = []

    for i in range(num_persons):
        person_id = f"DEMO_P{i:03d}"
        is_deficient = (i % 2 == 0)
        label = "likely_deficient" if is_deficient else "normal"
        hb_value = round(float(rng.uniform(8.2, 10.8) if is_deficient else rng.uniform(12.5, 14.8)), 1)

        for j in range(images_per_person):
            # Generate textured RGB patch (paler for synthetic 'likely_deficient', rosier for 'normal')
            base_color = np.array([215, 175, 175] if is_deficient else [215, 105, 115], dtype=np.int16)
            noise = rng.integers(-28, 29, size=(IMG_SIZE[1], IMG_SIZE[0], 3), dtype=np.int16)
            arr = np.clip(base_color + noise, 20, 240).astype(np.uint8)

            img_path = img_dir / f"{person_id}_{j}.png"
            Image.fromarray(arr).save(img_path, format="PNG")
            rows.append(
                {
                    "person_id": person_id,
                    "image_path": str(img_path),
                    "body_part": body_part,
                    "label": label,
                    "hb_value": hb_value,
                }
            )

    labels_csv = target_dir / "labels.csv"
    pd.DataFrame(rows).to_csv(labels_csv, index=False)
    return labels_csv


def synthetic_demo_predict(rgb_array: np.ndarray) -> tuple[float, np.ndarray]:
    """Generate a deterministic DEMO-ONLY probability and heatmap overlay (not real ML).

    Uses simple R/(R+G+B) redness ratio + OpenCV JET heatmap strictly so the UI
    can demonstrate upload -> encryption -> DB save -> history before training.
    """
    resized = cv2.resize(rgb_array, IMG_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
    r = resized[:, :, 0]
    total = np.maximum(resized.sum(axis=2), 1.0)
    redness = float(np.mean(r / total))
    # Lower redness -> higher synthetic pallor score in [0.15, 0.85]
    prob = float(np.clip(0.50 + (0.40 - redness) * 3.0, 0.15, 0.85))

    # Highlight paler regions as a synthetic visual demo heatmap
    pallor_map = 1.0 - np.clip(r / 255.0, 0.0, 1.0)
    if float(pallor_map.max()) > 0:
        pallor_map = pallor_map / float(pallor_map.max())
    colored_bgr = cv2.applyColorMap(np.uint8(255 * pallor_map), cv2.COLORMAP_JET)
    colored_rgb = cv2.cvtColor(colored_bgr, cv2.COLOR_BGR2RGB)
    overlay = np.uint8(np.clip(0.65 * resized + 0.35 * colored_rgb, 0, 255))
    return prob, overlay


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate tiny synthetic images + labels.csv (DEMO ONLY, not real clinical data)."
    )
    parser.add_argument("--output-dir", type=Path, default=BASE_DIR / "data" / "demo_synthetic")
    parser.add_argument("--persons", type=int, default=12)
    parser.add_argument("--images-per-person", type=int, default=2)
    args = parser.parse_args()

    csv_path = generate_synthetic_dataset(
        args.output_dir, num_persons=args.persons, images_per_person=args.images_per_person
    )
    print(f"[{DEMO_WARNING_LABEL}] Synthetic dataset created at: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
