"""Encrypt persisted social-provider credentials with the application secret."""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


_PREFIX = "enc:social:v1:"


class SocialTokenEncryptionError(RuntimeError):
    pass


def _cipher(secret: str) -> Fernet:
    key = base64.urlsafe_b64encode(
        hashlib.sha256(b"flipflop:social-token:v1:" + secret.encode("utf-8")).digest()
    )
    return Fernet(key)


def encrypt_token(value: str) -> str:
    if not value:
        return ""
    if value.startswith(_PREFIX):
        return value
    settings = get_settings()
    secret = settings.social_token_encryption_key or settings.secret_key
    if not secret or (
        secret == "dev-secret-key-change-in-production"
        and settings.app_env.casefold() not in {"dev", "development", "test", "testing"}
    ):
        raise SocialTokenEncryptionError("Configure SOCIAL_TOKEN_ENCRYPTION_KEY or a stable SECRET_KEY")
    return _PREFIX + _cipher(secret).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_token(value: str) -> str:
    if not value:
        return ""
    if not value.startswith(_PREFIX):
        raise SocialTokenEncryptionError("Social-provider credential is not encrypted")
    settings = get_settings()
    secrets = [settings.social_token_encryption_key or settings.secret_key]
    if not settings.social_token_encryption_key and settings.secret_key_previous:
        secrets.append(settings.secret_key_previous)
    payload = value.removeprefix(_PREFIX).encode("ascii")
    for secret in secrets:
        if not secret:
            continue
        try:
            return _cipher(secret).decrypt(payload).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError):
            continue
    raise SocialTokenEncryptionError("Stored social-provider credential could not be decrypted")
