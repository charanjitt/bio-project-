"""Two-stage MobileNetV2 transfer-learning trainer (frozen base -> fine-tune last 30 layers)."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import tensorflow as tf
from PIL import Image, ImageOps
from sklearn.utils.class_weight import compute_class_weight

from src.ml.config import (
    BASE_DIR,
    DEFAULT_BODY_PART,
    IMG_SHAPE,
    IMG_SIZE,
    SUPPORTED_BODY_PARTS,
    model_path_for_body_part,
)
from src.ml.split_data import normalize_label


def build_mobilenetv2_model(
    *,
    weights: str | None = "imagenet",
    dropout_rate: float = 0.3,
    stage1_lr: float = 1e-3,
) -> tuple[tf.keras.Model, tf.keras.Model]:
    """Build MobileNetV2 binary classifier with data augmentation and frozen base.

    Returns (full_model, base_model) so Stage 2 can unfreeze the last ~30 layers.
    """
    inputs = tf.keras.Input(shape=IMG_SHAPE, name="rgb_input")

    # Data augmentation active only during training=True
    x = tf.keras.layers.RandomFlip("horizontal", name="aug_flip")(inputs)
    x = tf.keras.layers.RandomRotation(0.08, name="aug_rotation")(x)
    x = tf.keras.layers.RandomBrightness(0.15, name="aug_brightness")(x)

    # Scale [0, 255] RGB pixels into [-1, 1] expected by MobileNetV2 (safe native layer)
    x = tf.keras.layers.Rescaling(
        scale=1.0 / 127.5,
        offset=-1.0,
        name="mobilenet_rescale",
    )(x)

    base_model = tf.keras.applications.MobileNetV2(
        input_shape=IMG_SHAPE,
        include_top=False,
        weights=weights,
    )
    base_model.trainable = False  # Stage 1: train only the classification head

    x = base_model(x, training=False)
    x = tf.keras.layers.GlobalAveragePooling2D(name="global_avg_pool")(x)
    x = tf.keras.layers.Dropout(dropout_rate, name="head_dropout")(x)
    outputs = tf.keras.layers.Dense(1, activation="sigmoid", name="deficiency_prob")(x)

    model = tf.keras.Model(inputs=inputs, outputs=outputs, name="mobilenetv2_screening")
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=stage1_lr),
        loss="binary_crossentropy",
        metrics=["accuracy", tf.keras.metrics.AUC(name="auc")],
    )
    return model, base_model


def unfreeze_for_finetuning(
    model: tf.keras.Model,
    base_model: tf.keras.Model,
    *,
    num_layers_to_unfreeze: int = 30,
    finetune_lr: float = 1e-5,
) -> int:
    """Unfreeze the last ~30 MobileNetV2 layers (keeping BatchNorm frozen) at lr=1e-5."""
    base_model.trainable = True
    cutoff = max(len(base_model.layers) - num_layers_to_unfreeze, 0)

    trainable_base_layers = 0
    for idx, layer in enumerate(base_model.layers):
        if idx < cutoff or isinstance(layer, tf.keras.layers.BatchNormalization):
            layer.trainable = False
        else:
            layer.trainable = True
            trainable_base_layers += 1

    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=finetune_lr),
        loss="binary_crossentropy",
        metrics=["accuracy", tf.keras.metrics.AUC(name="auc")],
    )
    return trainable_base_layers


def compute_balanced_class_weights(labels: np.ndarray) -> dict[int, float] | None:
    """Compute class weights to handle imbalance between normal and deficient samples."""
    unique = np.unique(labels)
    if len(unique) < 2:
        return None
    weights = compute_class_weight(class_weight="balanced", classes=unique, y=labels)
    return {int(cls): float(w) for cls, w in zip(unique, weights)}


def load_images_from_split_csv(csv_path: Path, data_root: Path | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Load 224x224 RGB image arrays and binary labels from train.csv / val.csv / test.csv."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Split CSV not found: {csv_path}")

    df = pd.read_csv(csv_path)
    if df.empty:
        raise ValueError(f"Split CSV is empty: {csv_path}")

    images: list[np.ndarray] = []
    labels: list[int] = []

    for _, row in df.iterrows():
        raw_path = Path(str(row["image_path"]))
        img_path = raw_path if raw_path.is_absolute() else (data_root or BASE_DIR) / raw_path
        if not img_path.exists():
            raise FileNotFoundError(f"Image listed in {csv_path} not found: {img_path}")

        with Image.open(img_path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB").resize(IMG_SIZE)
            images.append(np.asarray(img, dtype=np.float32))

        lbl = int(row["binary_label"]) if "binary_label" in df.columns else normalize_label(row["label"])
        labels.append(lbl)

    return np.stack(images, axis=0), np.asarray(labels, dtype=np.int32)


def train_pipeline(
    *,
    splits_dir: Path,
    body_part: str = DEFAULT_BODY_PART,
    output_model_path: Path | None = None,
    data_root: Path | None = None,
    stage1_epochs: int = 10,
    finetune_epochs: int = 15,
    batch_size: int = 16,
    weights: str | None = "imagenet",
) -> Path:
    """Run Stage 1 (frozen) + Stage 2 (last 30 layers @ 1e-5) training and save best checkpoint."""
    x_train, y_train = load_images_from_split_csv(splits_dir / "train.csv", data_root=data_root)
    x_val, y_val = load_images_from_split_csv(splits_dir / "val.csv", data_root=data_root)

    save_path = output_model_path or model_path_for_body_part(body_part)
    save_path.parent.mkdir(parents=True, exist_ok=True)

    class_weight = compute_balanced_class_weights(y_train)
    model, base_model = build_mobilenetv2_model(weights=weights, dropout_rate=0.3, stage1_lr=1e-3)

    callbacks_stage1 = [
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss", patience=4, restore_best_weights=True
        ),
        tf.keras.callbacks.ModelCheckpoint(
            filepath=str(save_path), monitor="val_loss", save_best_only=True
        ),
    ]

    print(f"[Stage 1] Training classification head for '{body_part}' ({len(x_train)} train, {len(x_val)} val)...")
    model.fit(
        x_train,
        y_train,
        validation_data=(x_val, y_val),
        epochs=stage1_epochs,
        batch_size=batch_size,
        class_weight=class_weight,
        callbacks=callbacks_stage1,
        verbose=1,
    )

    unfrozen = unfreeze_for_finetuning(
        model, base_model, num_layers_to_unfreeze=30, finetune_lr=1e-5
    )
    print(f"[Stage 2] Fine-tuning {unfrozen} base layers (last ~30 excluding BatchNorm) at lr=1e-5...")

    callbacks_stage2 = [
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss", patience=5, restore_best_weights=True
        ),
        tf.keras.callbacks.ModelCheckpoint(
            filepath=str(save_path), monitor="val_loss", save_best_only=True
        ),
    ]
    model.fit(
        x_train,
        y_train,
        validation_data=(x_val, y_val),
        epochs=finetune_epochs,
        batch_size=batch_size,
        class_weight=class_weight,
        callbacks=callbacks_stage2,
        verbose=1,
    )

    # Save final best weights if val_loss did not trigger ModelCheckpoint in Stage 2
    if not save_path.exists():
        model.save(save_path)
    print(f"Saved trained model checkpoint -> {save_path}")
    return save_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train per-body-part MobileNetV2 deficiency screening model."
    )
    parser.add_argument("--body-part", choices=SUPPORTED_BODY_PARTS, default=DEFAULT_BODY_PART)
    parser.add_argument("--splits-dir", type=Path, default=None)
    parser.add_argument("--data-root", type=Path, default=BASE_DIR)
    parser.add_argument("--output-model", type=Path, default=None)
    parser.add_argument("--stage1-epochs", type=int, default=10)
    parser.add_argument("--finetune-epochs", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--weights", choices=["imagenet", "none"], default="imagenet")
    args = parser.parse_args()

    splits_dir = args.splits_dir or (BASE_DIR / "data" / "splits" / args.body_part)
    weights = None if args.weights == "none" else "imagenet"
    train_pipeline(
        splits_dir=splits_dir,
        body_part=args.body_part,
        output_model_path=args.output_model,
        data_root=args.data_root,
        stage1_epochs=args.stage1_epochs,
        finetune_epochs=args.finetune_epochs,
        batch_size=args.batch_size,
        weights=weights,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
