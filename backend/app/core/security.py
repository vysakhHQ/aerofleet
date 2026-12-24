"""Cryptographic helpers for drone API keys (HMAC-SHA256) and passwords (Argon2id)."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

API_KEY_TAG = "af"
_API_KEY_PREFIX_BYTES = 6  # 12 hex characters
_API_KEY_SECRET_BYTES = 32  # 256 bits of CSPRNG entropy
_API_KEY_PATTERN = re.compile(r"^af_([0-9a-f]{12})_([A-Za-z0-9_-]{40,})$")

_password_hasher = PasswordHasher()


@dataclass(frozen=True, slots=True)
class GeneratedApiKey:
    """Result of generating a new drone API key. Only prefix and key_hash are persisted."""

    plaintext: str
    prefix: str
    key_hash: str


def generate_drone_api_key(pepper: str) -> GeneratedApiKey:
    """Generate a cryptographically random drone API key and its HMAC-SHA256 digest."""
    if not pepper:
        raise ValueError("API key pepper must not be empty.")
    prefix = secrets.token_hex(_API_KEY_PREFIX_BYTES)
    secret = secrets.token_urlsafe(_API_KEY_SECRET_BYTES)
    plaintext = f"{API_KEY_TAG}_{prefix}_{secret}"
    key_hash = hash_drone_api_key(plaintext, pepper)
    return GeneratedApiKey(plaintext=plaintext, prefix=prefix, key_hash=key_hash)


def extract_api_key_prefix(api_key: str) -> str | None:
    """Validate API-key structure and return its non-secret lookup prefix, or None."""
    if not api_key:
        return None
    match = _API_KEY_PATTERN.fullmatch(api_key)
    if match is None:
        return None
    return match.group(1)


def hash_drone_api_key(api_key: str, pepper: str) -> str:
    """Compute hex-encoded HMAC-SHA256 digest of a drone API key using the server pepper."""
    if not pepper:
        raise ValueError("API key pepper must not be empty.")
    return hmac.new(
        key=pepper.encode("utf-8"),
        msg=api_key.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).hexdigest()


def verify_drone_api_key(api_key: str, stored_hash: str, pepper: str) -> bool:
    """Verify a presented drone API key in constant time against its stored HMAC digest."""
    if not api_key or not stored_hash or not pepper:
        return False
    if extract_api_key_prefix(api_key) is None:
        return False
    candidate_hash = hash_drone_api_key(api_key, pepper)
    return hmac.compare_digest(candidate_hash, stored_hash)


def hash_password(password: str) -> str:
    """Hash a user password using Argon2id."""
    if not password:
        raise ValueError("Password must not be empty.")
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a user password against an Argon2id hash."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
