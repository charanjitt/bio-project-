"""Grad-CAM visualisation showing which image region influenced the prediction."""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
import tensorflow as tf
from PIL import Image, ImageOps

from src.ml.config import DEFAULT_BODY_PART, IMG_SIZE, SUPPORTED_BODY_PARTS, model_path_for_body_part


def _find_base_and_head(
    model: tf.keras.Model,
) -> tuple[list[tf.keras.layers.Layer], tf.keras.Model, list[tf.keras.layers.Layer]]:
    """Split the screening model into (pre_layers, mobilenet_base, head_layers)."""
    base_idx = None
    for idx, layer in enumerate(model.layers):
        if isinstance(layer, tf.keras.Model):
            base_idx = idx
            break
    if base_idx is None:
        raise ValueError("Could not locate nested MobileNetV2 base model inside checkpoint.")

    pre_layers = [l for l in model.layers[1:base_idx]]  # skip InputLayer at index 0
    base_model = model.layers[base_idx]
    head_layers = list(model.layers[base_idx + 1 :])
    return pre_layers, base_model, head_layers


def _find_last_conv_layer(base_model: tf.keras.Model) -> tf.keras.layers.Layer:
    """Return 'out_relu' or the last 4D feature-map layer inside MobileNetV2."""
    try:
        return base_model.get_layer("out_relu")
    except ValueError:
        for layer in reversed(base_model.layers):
            output_shape = getattr(layer, "output_shape", None)
            if isinstance(output_shape, tuple) and len(output_shape) == 4:
                return layer
    raise ValueError("No 4D convolutional layer found for Grad-CAM.")


def generate_gradcam(
    model: tf.keras.Model,
    rgb_image: np.ndarray,
    *,
    alpha: float = 0.40,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Compute a Grad-CAM heatmap and RGB overlay for a single image.

    Returns:
        heatmap: 2D float32 array in [0.0, 1.0] of shape (224, 224).
        overlay_rgb: uint8 RGB image of shape (224, 224, 3).
        deficiency_prob: float in [0.0, 1.0].
    """
    resized = cv2.resize(rgb_image, IMG_SIZE, interpolation=cv2.INTER_AREA)
    batch = np.expand_dims(resized.astype(np.float32), axis=0)

    pre_layers, base_model, head_layers = _find_base_and_head(model)
    last_conv = _find_last_conv_layer(base_model)
    conv_extractor = tf.keras.Model(inputs=base_model.input, outputs=last_conv.output)

    x = tf.convert_to_tensor(batch, dtype=tf.float32)
    for layer in pre_layers:
        x = layer(x, training=False)

    with tf.GradientTape() as tape:
        conv_outputs = conv_extractor(x, training=False)
        tape.watch(conv_outputs)

        h = conv_outputs
        for layer in head_layers:
            h = layer(h, training=False)

        prob = tf.clip_by_value(h[:, 0], 1e-6, 1.0 - 1e-6)
        # Use pre-sigmoid logit so gradients do not vanish near 0 or 1
        logit = tf.math.log(prob / (1.0 - prob))

    grads = tape.gradient(logit, conv_outputs)
    pooled_grads = tf.reduce_mean(grads, axis=(0, 1, 2))
    conv_map = conv_outputs[0]
    heatmap_tensor = tf.reduce_sum(conv_map * pooled_grads, axis=-1)
    heatmap_tensor = tf.nn.relu(heatmap_tensor)

    max_val = tf.reduce_max(heatmap_tensor)
    if float(max_val) > 0.0:
        heatmap_tensor = heatmap_tensor / max_val

    heatmap_small = heatmap_tensor.numpy().astype(np.float32)
    heatmap = cv2.resize(heatmap_small, IMG_SIZE, interpolation=cv2.INTER_LINEAR)
    heatmap = np.clip(heatmap, 0.0, 1.0)

    # Convert [0,1] heatmap to JET colormap and blend over RGB image
    heatmap_u8 = np.uint8(255 * heatmap)
    colored_bgr = cv2.applyColorMap(heatmap_u8, cv2.COLORMAP_JET)
    colored_rgb = cv2.cvtColor(colored_bgr, cv2.COLOR_BGR2RGB)
    overlay_rgb = np.uint8(
        np.clip((1.0 - alpha) * resized.astype(np.float32) + alpha * colored_rgb.astype(np.float32), 0, 255)
    )

    return heatmap, overlay_rgb, float(h[0, 0].numpy())


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a Grad-CAM overlay for a single image.")
    parser.add_argument("--image", type=Path, required=True, help="Path to input image.")
    parser.add_argument("--output", type=Path, required=True, help="Path to save overlay PNG.")
    parser.add_argument("--body-part", choices=SUPPORTED_BODY_PARTS, default=DEFAULT_BODY_PART)
    parser.add_argument("--model-path", type=Path, default=None)
    args = parser.parse_args()

    model_path = args.model_path or model_path_for_body_part(args.body_part)
    if not model_path.exists():
        raise FileNotFoundError(f"Trained model not found at {model_path}")

    with Image.open(args.image) as img:
        rgb = np.asarray(ImageOps.exif_transpose(img).convert("RGB"), dtype=np.uint8)

    model = tf.keras.models.load_model(model_path)
    _, overlay_rgb, prob = generate_gradcam(model, rgb)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(overlay_rgb).save(args.output)
    print(f"Grad-CAM saved to {args.output} (predicted deficiency probability: {prob:.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
