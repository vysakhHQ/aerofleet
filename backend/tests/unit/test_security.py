"""Unit tests for drone API-key generation/hashing and Argon2id password helpers."""

import pytest

from app.core.security import (
    extract_api_key_prefix,
    generate_drone_api_key,
    hash_drone_api_key,
    hash_password,
    verify_drone_api_key,
    verify_password,
)

PEPPER_A = "pepper-alpha-at-least-32-characters-long-0001"
PEPPER_B = "pepper-bravo-at-least-32-characters-long-0002"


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
