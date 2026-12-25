"""Cryptographic helpers for drone API keys, passwords (Argon2id), JWTs, and CSRF tokens."""

import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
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


@dataclass(frozen=True, slots=True)
class DecodedAccessToken:
    """Validated JWT claims returned after signature, algorithm, and expiry checks."""

    subject: uuid.UUID
    issued_at: datetime
    expires_at: datetime


def create_access_token(
    *,
    subject: uuid.UUID,
    secret_key: str,
    algorithm: str,
    expires_delta: timedelta,
) -> tuple[str, datetime]:
    """Sign a JWT access token containing sub, iat, and exp claims."""
    if not secret_key:
        raise ValueError("JWT secret key must not be empty.")
    if expires_delta <= timedelta(0):
        raise ValueError("Token expiry duration must be positive.")

    now = datetime.now(UTC)
    iat = int(now.timestamp())
    exp = int((now + expires_delta).timestamp())
    if exp <= iat:
        exp = iat + 1
    payload = {
        "sub": str(subject),
        "iat": iat,
        "exp": exp,
    }
    token = jwt.encode(payload, secret_key, algorithm=algorithm)
    return token, datetime.fromtimestamp(exp, tz=UTC)


def decode_access_token_claims(
    *,
    token: str,
    secret_key: str,
    algorithm: str,
) -> DecodedAccessToken:
    """Validate JWT signature, algorithm, required claims, and expiry, returning claims."""
    if not token or not secret_key:
        raise ValueError("Token and secret key must not be empty.")

    payload = jwt.decode(
        token,
        secret_key,
        algorithms=[algorithm],
        options={"require": ["sub", "iat", "exp"]},
    )

    iat = payload.get("iat")
    exp = payload.get("exp")
    if isinstance(iat, bool) or not isinstance(iat, (int, float)):
        raise ValueError("Invalid iat claim.")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise ValueError("Invalid exp claim.")

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        raise ValueError("Invalid sub claim.")
    return DecodedAccessToken(
        subject=uuid.UUID(subject),
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )


def decode_access_token(
    *,
    token: str,
    secret_key: str,
    algorithm: str,
) -> uuid.UUID:
    """Validate JWT signature, algorithm, required claims, and expiry, returning user UUID."""
    return decode_access_token_claims(
        token=token,
        secret_key=secret_key,
        algorithm=algorithm,
    ).subject


def derive_csrf_token(access_token: str, secret_key: str) -> str:
    """Derive an unforgeable HMAC-SHA256 CSRF token bound to the active session JWT."""
    if not access_token or not secret_key:
        raise ValueError("Access token and secret key must not be empty.")
    return hmac.new(
        key=secret_key.encode("utf-8"),
        msg=f"aerofleet-csrf:{access_token}".encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(presented_token: str, access_token: str, secret_key: str) -> bool:
    """Verify a presented X-CSRF-Token header in constant time (handles non-ASCII safely)."""
    if not presented_token or not access_token or not secret_key:
        return False
    expected = derive_csrf_token(access_token, secret_key)
    return hmac.compare_digest(presented_token.encode("utf-8"), expected.encode("utf-8"))
