"""Transfer-learning CNN builders (MobileNetV2 / ResNet50) using TensorFlow/Keras."""

from __future__ import annotations

from typing import Literal

BackboneName = Literal["mobilenet_v2", "resnet50"]


def build_transfer_learning_model(
    backbone: BackboneName = "mobilenet_v2",
    input_shape: tuple[int, int, int] = (224, 224, 3),
    weights: str | None = "imagenet",
    learning_rate: float = 1e-4,
    fine_tune_at: int | None = None,
):
    """Construct a binary CNN classifier ('likely_deficient' probability) via transfer learning."""
    import tensorflow as tf  # Lazy import keeps API startup fast when using cached baseline

    inputs = tf.keras.Input(shape=input_shape, name="rgb_image")

    if backbone == "mobilenet_v2":
        x = tf.keras.applications.mobilenet_v2.preprocess_input(inputs * 255.0)
        base_model = tf.keras.applications.MobileNetV2(
            input_shape=input_shape,
            include_top=False,
            weights=weights,
        )
    elif backbone == "resnet50":
        x = tf.keras.applications.resnet50.preprocess_input(inputs * 255.0)
        base_model = tf.keras.applications.ResNet50(
            input_shape=input_shape,
            include_top=False,
            weights=weights,
        )
    else:
        raise ValueError(f"Unsupported backbone: {backbone}")

    base_model.trainable = fine_tune_at is not None
    if fine_tune_at is not None:
        for layer in base_model.layers[:fine_tune_at]:
            layer.trainable = False

    features = base_model(x, training=False)
    pooled = tf.keras.layers.GlobalAveragePooling2D()(features)
    dropped = tf.keras.layers.Dropout(0.3)(pooled)
    outputs = tf.keras.layers.Dense(1, activation="sigmoid", name="deficiency_prob")(dropped)

    model = tf.keras.Model(inputs=inputs, outputs=outputs, name=f"vitamin_{backbone}")
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate),
        loss="binary_crossentropy",
        metrics=[
            "accuracy",
            tf.keras.metrics.AUC(name="roc_auc", curve="ROC"),
            tf.keras.metrics.AUC(name="pr_auc", curve="PR"),
        ],
    )
    return model
