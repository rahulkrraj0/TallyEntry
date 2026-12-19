"""Fernet encryption for stored user/admin AI API keys."""

from __future__ import annotations

import base64
import hashlib
import logging
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

logger = logging.getLogger("tallyentry.ai_assistant.crypto")


@lru_cache
def _fernet() -> Fernet:
    s = get_settings()
    raw_key = s.ai_key_encryption_key or s.mfa_encryption_key
    if raw_key:
        try:
            return Fernet(raw_key.encode())
        except Exception as exc:
            raise RuntimeError("TALLYENTRY_AI_KEY_ENCRYPTION_KEY is not a valid Fernet key.") from exc
    if not s.auto_create_tables:
        logger.warning(
            "TALLYENTRY_AI_KEY_ENCRYPTION_KEY is not set; deriving AI key encryption from JWT_SECRET. "
            "Set a dedicated Fernet key in production so rotating JWT_SECRET never breaks stored API keys."
        )
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(("tallyentry-ai-keys|" + s.jwt_secret).encode()).digest()
    )
    return Fernet(derived)


def encrypt_api_key(secret: str) -> str:
    cleaned = (secret or "").strip()
    if len(cleaned) < 8:
        raise ValueError("API key is too short.")
    return _fernet().encrypt(cleaned.encode("utf-8")).decode("ascii")


def decrypt_api_key(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def mask_api_key(secret: str) -> str:
    trimmed = secret.strip()
    if len(trimmed) <= 8:
        return "****" + trimmed[-2:] if len(trimmed) >= 2 else "****"
    prefix = trimmed[:6] if trimmed.startswith("sk-") else trimmed[:3]
    return f"{prefix}...{trimmed[-4:]}"
