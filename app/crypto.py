from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from .config import PROJECT_ROOT

logger = logging.getLogger(__name__)

_KEY_LOCK = threading.Lock()
_EPHEMERAL_TEST_KEY: str | None = None


class CredentialDecryptionError(ValueError):
    """Raised when stored encrypted credentials cannot be decrypted with APP_SECRET_KEY."""


def _persist_secret_key_to_env(key: str) -> None:
    """Append APP_SECRET_KEY to PROJECT_ROOT/.env safely without clobbering existing entries."""
    env_path = PROJECT_ROOT / ".env"
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    lines = existing.splitlines()
    for line in lines:
        if line.strip().startswith("APP_SECRET_KEY=") and line.split("=", 1)[1].strip():
            return
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    updated = f"{existing}{prefix}APP_SECRET_KEY={key}\n"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=str(env_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(updated)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, env_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_or_create_secret_key() -> str:
    """
    Return APP_SECRET_KEY from environment, auto-generating and persisting a Fernet key to `.env`
    when absent (uses an ephemeral in-memory key during pytest when env var is unset).
    """
    global _EPHEMERAL_TEST_KEY
    env_key = os.getenv("APP_SECRET_KEY", "").strip()
    if env_key:
        return env_key

    with _KEY_LOCK:
        env_key = os.getenv("APP_SECRET_KEY", "").strip()
        if env_key:
            return env_key
        if os.getenv("PYTEST_CURRENT_TEST"):
            if not _EPHEMERAL_TEST_KEY:
                _EPHEMERAL_TEST_KEY = Fernet.generate_key().decode("ascii")
            return _EPHEMERAL_TEST_KEY
        new_key = Fernet.generate_key().decode("ascii")
        _persist_secret_key_to_env(new_key)
        os.environ["APP_SECRET_KEY"] = new_key
        logger.info("Generated and persisted APP_SECRET_KEY in .env for encrypted credential storage.")
        return new_key


def _get_fernet() -> Fernet:
    key = get_or_create_secret_key()
    return Fernet(key.encode("ascii"))


def encrypt_dict(payload: dict[str, Any] | None) -> str:
    if not payload:
        return ""
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return _get_fernet().encrypt(raw).decode("ascii")


def decrypt_dict(token: str | None) -> dict[str, Any]:
    if not token:
        return {}
    try:
        raw = _get_fernet().decrypt(token.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (InvalidToken, ValueError, TypeError) as exc:
        raise CredentialDecryptionError(
            "Unable to decrypt stored portal credentials with current APP_SECRET_KEY."
        ) from exc


def mask_secret(value: str | None) -> str:
    s = str(value or "").strip()
    if not s:
        return ""
    if len(s) >= 8:
        return f"••••••{s[-4:]}"
    return "••••••"
