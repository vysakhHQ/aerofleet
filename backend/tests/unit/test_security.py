"""Unit tests for drone API keys, Argon2id passwords, JWTs, and CSRF tokens."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.security import (
    create_access_token,
    decode_access_token,
    decode_access_token_claims,
    derive_csrf_token,
    extract_api_key_prefix,
    generate_drone_api_key,
    hash_drone_api_key,
    hash_password,
    verify_csrf_token,
    verify_drone_api_key,
    verify_password,
)

PEPPER_A = "pepper-alpha-at-least-32-characters-long-0001"
PEPPER_B = "pepper-bravo-at-least-32-characters-long-0002"
JWT_SECRET_A = "jwt-secret-alpha-at-least-32-chars-0001"
JWT_SECRET_B = "jwt-secret-bravo-at-least-32-chars-0002"


def test_generated_api_keys_are_unique_and_well_formed() -> None:
    keys = [generate_drone_api_key(PEPPER_A) for _ in range(50)]
    plaintexts = {k.plaintext for k in keys}
    prefixes = {k.prefix for k in keys}
    hashes = {k.key_hash for k in keys}

    assert len(plaintexts) == 50
    assert len(prefixes) == 50
    assert len(hashes) == 50

    sample = keys[0]
    assert sample.plaintext.startswith(f"af_{sample.prefix}_")
    assert len(sample.prefix) == 12
    assert sample.plaintext not in sample.key_hash
    assert len(sample.key_hash) == 64  # SHA-256 hex digest


def test_extract_prefix_validates_format() -> None:
    generated = generate_drone_api_key(PEPPER_A)
    assert extract_api_key_prefix(generated.plaintext) == generated.prefix
    assert extract_api_key_prefix("") is None
    assert extract_api_key_prefix("bad_prefix_value") is None
    assert extract_api_key_prefix("af_SHORT_" + "x" * 43) is None
    assert extract_api_key_prefix("af_0123456789ab_short") is None
    assert extract_api_key_prefix("af_ZZZZZZZZZZZZ_" + "x" * 43) is None


def test_hmac_hash_is_deterministic_and_pepper_sensitive() -> None:
    generated = generate_drone_api_key(PEPPER_A)
    h1 = hash_drone_api_key(generated.plaintext, PEPPER_A)
    h2 = hash_drone_api_key(generated.plaintext, PEPPER_A)
    h_other = hash_drone_api_key(generated.plaintext, PEPPER_B)

    assert h1 == h2 == generated.key_hash
    assert h1 != h_other


def test_verify_drone_api_key() -> None:
    generated = generate_drone_api_key(PEPPER_A)
    assert verify_drone_api_key(generated.plaintext, generated.key_hash, PEPPER_A) is True
    assert verify_drone_api_key(generated.plaintext, generated.key_hash, PEPPER_B) is False
    tampered = generated.plaintext[:-1] + ("A" if generated.plaintext[-1] != "A" else "B")
    assert verify_drone_api_key(tampered, generated.key_hash, PEPPER_A) is False
    assert verify_drone_api_key("", generated.key_hash, PEPPER_A) is False
    assert verify_drone_api_key(generated.plaintext, "", PEPPER_A) is False


def test_generate_and_hash_reject_empty_pepper() -> None:
    with pytest.raises(ValueError, match="pepper"):
        generate_drone_api_key("")
    with pytest.raises(ValueError, match="pepper"):
        hash_drone_api_key("af_0123456789ab_" + "a" * 43, "")


def test_argon2id_password_hashing_and_verification() -> None:
    hashed = hash_password("correct-horse-battery-staple")
    assert hashed.startswith("$argon2id$")
    assert verify_password("correct-horse-battery-staple", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("anything", "not-a-valid-argon2-hash") is False
    assert verify_password("", hashed) is False

    with pytest.raises(ValueError, match="Password"):
        hash_password("")


def test_jwt_create_and_decode_round_trip_with_required_claims() -> None:
    user_id = uuid.uuid4()
    token, expires_at = create_access_token(
        subject=user_id,
        secret_key=JWT_SECRET_A,
        algorithm="HS256",
        expires_delta=timedelta(minutes=30),
    )
    decoded_raw = jwt.decode(token, JWT_SECRET_A, algorithms=["HS256"])
    assert set(decoded_raw.keys()) == {"sub", "iat", "exp"}
    assert decoded_raw["sub"] == str(user_id)
    assert datetime.fromtimestamp(decoded_raw["exp"], tz=UTC) == expires_at

    assert decode_access_token(token=token, secret_key=JWT_SECRET_A, algorithm="HS256") == user_id
    claims = decode_access_token_claims(token=token, secret_key=JWT_SECRET_A, algorithm="HS256")
    assert claims.subject == user_id
    assert claims.expires_at == expires_at
    assert claims.issued_at == datetime.fromtimestamp(decoded_raw["iat"], tz=UTC)


def test_jwt_rejects_expired_tampered_wrong_alg_and_bad_claims() -> None:
    user_id = uuid.uuid4()
    now = datetime.now(UTC)

    expired = jwt.encode(
        {
            "sub": str(user_id),
            "iat": int((now - timedelta(minutes=10)).timestamp()),
            "exp": int((now - timedelta(minutes=1)).timestamp()),
        },
        JWT_SECRET_A,
        algorithm="HS256",
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token=expired, secret_key=JWT_SECRET_A, algorithm="HS256")

    valid_token, _ = create_access_token(
        subject=user_id,
        secret_key=JWT_SECRET_A,
        algorithm="HS256",
        expires_delta=timedelta(minutes=5),
    )
    with pytest.raises(jwt.InvalidSignatureError):
        decode_access_token(token=valid_token, secret_key=JWT_SECRET_B, algorithm="HS256")

    unsigned = jwt.encode(
        {
            "sub": str(user_id),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        "",
        algorithm="none",
    )
    with pytest.raises(jwt.InvalidAlgorithmError):
        decode_access_token(token=unsigned, secret_key=JWT_SECRET_A, algorithm="HS256")

    wrong_alg = jwt.encode(
        {
            "sub": str(user_id),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        JWT_SECRET_A + "-extra-padding-for-hs512-key-length-requirement",
        algorithm="HS512",
    )
    with pytest.raises(jwt.InvalidAlgorithmError):
        decode_access_token(token=wrong_alg, secret_key=JWT_SECRET_A, algorithm="HS256")

    missing_iat = jwt.encode(
        {"sub": str(user_id), "exp": int((now + timedelta(minutes=5)).timestamp())},
        JWT_SECRET_A,
        algorithm="HS256",
    )
    with pytest.raises(jwt.MissingRequiredClaimError):
        decode_access_token(token=missing_iat, secret_key=JWT_SECRET_A, algorithm="HS256")

    bad_sub = jwt.encode(
        {
            "sub": "not-a-uuid",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        JWT_SECRET_A,
        algorithm="HS256",
    )
    with pytest.raises(ValueError, match="UUID"):
        decode_access_token(token=bad_sub, secret_key=JWT_SECRET_A, algorithm="HS256")

    with pytest.raises(ValueError, match="secret"):
        create_access_token(
            subject=user_id,
            secret_key="",
            algorithm="HS256",
            expires_delta=timedelta(minutes=5),
        )
    with pytest.raises(ValueError, match="positive"):
        create_access_token(
            subject=user_id,
            secret_key=JWT_SECRET_A,
            algorithm="HS256",
            expires_delta=timedelta(0),
        )


def test_csrf_token_derivation_and_verification() -> None:
    token_a, _ = create_access_token(
        subject=uuid.uuid4(),
        secret_key=JWT_SECRET_A,
        algorithm="HS256",
        expires_delta=timedelta(minutes=5),
    )
    token_b, _ = create_access_token(
        subject=uuid.uuid4(),
        secret_key=JWT_SECRET_A,
        algorithm="HS256",
        expires_delta=timedelta(minutes=5),
    )
    csrf_a = derive_csrf_token(token_a, JWT_SECRET_A)
    assert verify_csrf_token(csrf_a, token_a, JWT_SECRET_A) is True
    assert verify_csrf_token(csrf_a, token_b, JWT_SECRET_A) is False
    assert verify_csrf_token(csrf_a, token_a, JWT_SECRET_B) is False
    assert verify_csrf_token("", token_a, JWT_SECRET_A) is False
    assert verify_csrf_token("forged-token", token_a, JWT_SECRET_A) is False
    # Non-ASCII inputs must return False safely rather than raising TypeError.
    assert verify_csrf_token("\u00e9", token_a, JWT_SECRET_A) is False
    assert verify_csrf_token("caf\u00e9-csrf-token", token_a, JWT_SECRET_A) is False
