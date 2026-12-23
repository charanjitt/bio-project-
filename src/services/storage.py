"""Encrypted private file storage outside the web root using cryptography.Fernet."""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet

from src.config import get_settings


def _get_fernet() -> Fernet:
    """Resolve the Fernet key from FILE_ENCRYPTION_KEY (or dev key file in DEV_MODE)."""
    settings = get_settings()
    env_key = os.getenv("FILE_ENCRYPTION_KEY", "").strip()
    if env_key and not env_key.startswith("replace-with-"):
        return Fernet(env_key.encode("utf-8"))

    if not settings.dev_mode:
        raise RuntimeError(
            "FILE_ENCRYPTION_KEY environment variable must be set when DEV_MODE=false."
        )

    settings.private_storage_dir.mkdir(parents=True, exist_ok=True)
    dev_key_file = settings.private_storage_dir / ".dev_fernet.key"
    if dev_key_file.exists():
        key_bytes = dev_key_file.read_bytes().strip()
        if key_bytes:
            return Fernet(key_bytes)

    generated = Fernet.generate_key()
    dev_key_file.write_bytes(generated)
    try:
        os.chmod(dev_key_file, 0o600)
    except OSError:
        pass
    return Fernet(generated)


def _safe_resolve_under_vault(path_value: str | Path) -> Path:
    """Prevent path traversal by ensuring files stay inside private_storage_dir."""
    vault_root = get_settings().private_storage_dir.resolve()
    candidate = Path(path_value)
    if not candidate.is_absolute():
        candidate = vault_root / candidate
    resolved = candidate.resolve()
    if vault_root not in resolved.parents and resolved != vault_root:
        raise ValueError("Refused access to file path outside private_storage vault.")
    return resolved


def save_encrypted_bytes(raw_bytes: bytes, *, subdir: str, file_uuid: str) -> str:
    """Encrypt bytes with Fernet and write to private_storage/<subdir>/<uuid>.enc.

    Returns a vault-relative path string (e.g. 'images/<uuid>.enc') so paths stay
    portable across machines and never expose system directory layout.
    """
    if subdir not in {"images", "thumbnails", "gradcam", "doctor_docs"}:
        raise ValueError(f"Invalid private storage subdirectory: {subdir}")

    vault_root = get_settings().private_storage_dir.resolve()
    target_dir = vault_root / subdir
    target_dir.mkdir(parents=True, exist_ok=True)

    rel_path = Path(subdir) / f"{file_uuid}.enc"
    full_path = _safe_resolve_under_vault(rel_path)
    encrypted = _get_fernet().encrypt(raw_bytes)
    full_path.write_bytes(encrypted)
    return rel_path.as_posix()


def read_decrypted_bytes(vault_rel_path: str | Path) -> bytes:
    """Decrypt and return raw bytes for an authorized server-side request."""
    full_path = _safe_resolve_under_vault(vault_rel_path)
    if not full_path.exists():
        raise FileNotFoundError("Encrypted file not found in private storage.")
    return _get_fernet().decrypt(full_path.read_bytes())


def delete_encrypted_file(vault_rel_path: str | Path | None) -> bool:
    """Hard-delete an encrypted file from private_storage if it exists."""
    if not vault_rel_path:
        return False
    full_path = _safe_resolve_under_vault(vault_rel_path)
    if full_path.exists() and full_path.is_file():
        full_path.unlink()
        return True
    return False
