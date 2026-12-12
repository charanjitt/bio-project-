"""Train and save a transfer-learning CNN checkpoint for a target body region."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.config import get_settings
from app.services.cnn_model import BackboneName, build_transfer_learning_model


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fine-tune MobileNetV2 or ResNet50 on labeled deficiency images."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="Directory containing 'normal/' and 'likely_deficient/' subdirectories.",
    )
    parser.add_argument(
        "--region",
        choices=["eyes", "tongue", "nails", "skin"],
        required=True,
        help="Anatomical body region the model specializes in.",
    )
    parser.add_argument(
        "--backbone",
        choices=["mobilenet_v2", "resnet50"],
        default="mobilenet_v2",
    )
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--val-split", type=float, default=0.2)
    parser.add_argument(
        "--no-imagenet",
        action="store_true",
        help="Initialize random weights instead of downloading ImageNet weights.",
    )
    return parser.parse_args()


def main() -> None:
    import tensorflow as tf

    args = parse_args()
    settings = get_settings()
    settings.model_dir.mkdir(parents=True, exist_ok=True)

    class_names = ["normal", "likely_deficient"]
    train_ds = tf.keras.utils.image_dataset_from_directory(
        args.data_dir,
        labels="inferred",
        label_mode="binary",
        class_names=class_names,
        validation_split=args.val_split,
        subset="training",
        seed=42,
        image_size=(224, 224),
        batch_size=args.batch_size,
    )
    val_ds = tf.keras.utils.image_dataset_from_directory(
        args.data_dir,
        labels="inferred",
        label_mode="binary",
        class_names=class_names,
        validation_split=args.val_split,
        subset="validation",
        seed=42,
        image_size=(224, 224),
        batch_size=args.batch_size,
    )

    rescale = tf.keras.layers.Rescaling(1.0 / 255.0)
    augment = tf.keras.Sequential(
        [
            tf.keras.layers.RandomFlip("horizontal"),
            tf.keras.layers.RandomRotation(0.08),
            tf.keras.layers.RandomContrast(0.1),
        ]
    )

    train_ds = (
        train_ds.map(lambda x, y: (augment(rescale(x), training=True), y))
        .prefetch(tf.data.AUTOTUNE)
    )
    val_ds = val_ds.map(lambda x, y: (rescale(x), y)).prefetch(tf.data.AUTOTUNE)

    backbone: BackboneName = args.backbone
    weights = None if args.no_imagenet else "imagenet"
    model = build_transfer_learning_model(backbone=backbone, weights=weights)

    ckpt_path = settings.model_dir / f"{args.region}_{backbone}.keras"
    callbacks = [
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss", patience=3, restore_best_weights=True
        ),
        tf.keras.callbacks.ModelCheckpoint(
            filepath=str(ckpt_path), monitor="val_loss", save_best_only=True
        ),
    ]

    history = model.fit(train_ds, validation_data=val_ds, epochs=args.epochs, callbacks=callbacks)

    meta_path = settings.model_dir / f"{args.region}_{backbone}_history.json"
    serializable = {k: [float(v) for v in vals] for k, vals in history.history.items()}
    meta_path.write_text(json.dumps(serializable, indent=2))
    print(f"Saved model checkpoint to {ckpt_path}")


if __name__ == "__main__":
    main()
