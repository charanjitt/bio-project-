"""Application configuration and clinical reference thresholds."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Runtime paths, auth configuration, and model thresholds."""

    db_path: Path
    upload_dir: Path
    model_dir: Path
    jwt_secret: str
    jwt_expire_minutes: int = 720
    deficiency_threshold: float = 0.50
    min_blur_score: float = 15.0
    min_brightness: float = 25.0
    max_brightness: float = 240.0


def _resolve_jwt_secret(data_dir: Path) -> str:
    env_secret = os.getenv("VITAMIN_AI_JWT_SECRET")
    if env_secret:
        return env_secret

    # Persist a local dev secret so tokens survive --reload restarts
    secret_file = data_dir / ".jwt_secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    data_dir.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_urlsafe(48)
    secret_file.write_text(generated, encoding="utf-8")
    return generated


def get_settings() -> Settings:
    """Build settings dynamically from environment variables."""
    data_dir = Path(os.getenv("VITAMIN_AI_DATA_DIR", str(BASE_DIR / "data")))
    return Settings(
        db_path=Path(os.getenv("VITAMIN_AI_DB_PATH", str(data_dir / "vitamin_ai.db"))),
        upload_dir=Path(os.getenv("VITAMIN_AI_UPLOAD_DIR", str(data_dir / "uploads"))),
        model_dir=Path(os.getenv("VITAMIN_AI_MODEL_DIR", str(BASE_DIR / "models"))),
        jwt_secret=_resolve_jwt_secret(data_dir),
        jwt_expire_minutes=int(os.getenv("VITAMIN_AI_JWT_EXPIRE_MINUTES", "720")),
        deficiency_threshold=float(os.getenv("VITAMIN_AI_THRESHOLD", "0.50")),
    )


# Default target vitamin/nutrient per body region if none is specified
DEFAULT_TARGET_BY_REGION: dict[str, str] = {
    "eyes": "iron",
    "tongue": "vitamin_b12",
    "nails": "biotin_zinc",
    "skin": "vitamin_d_c",
}

# Clinical lower reference thresholds used to flag lab deficiencies
BLOOD_REFERENCE_LOWS: dict[str, float] = {
    "hemoglobin_g_dl_male": 13.5,
    "hemoglobin_g_dl_female": 12.0,
    "hemoglobin_g_dl_other": 12.5,
    "ferritin_ng_ml": 30.0,
    "vitamin_b12_pg_ml": 200.0,
    "folate_ng_ml": 4.0,
    "vitamin_d_ng_ml": 20.0,
    "zinc_ug_dl": 70.0,
    "biotin_pg_ml": 200.0,
}
