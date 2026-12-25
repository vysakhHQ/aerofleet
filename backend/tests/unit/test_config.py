"""Unit tests for environment configuration and production safety guards."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID_DB = "postgresql+asyncpg://user:pass@localhost:5432/aerofleet"
VALID_PEPPER = "a-very-strong-random-pepper-value-with-32-plus-chars"


def test_valid_development_settings() -> None:
    cfg = Settings(
        _env_file=None,
        app_env="development",
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        enable_dev_operator_context=True,
        dev_operator_email="  Dev.Operator@Example.COM  ",
    )
    assert cfg.dev_operator_email == "dev.operator@example.com"
    assert cfg.enable_dev_operator_context is True


def test_dev_operator_context_disabled_by_default() -> None:
    cfg = Settings(
        _env_file=None,
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
    )
    assert cfg.enable_dev_operator_context is False


def test_rejects_non_asyncpg_database_url() -> None:
    with pytest.raises(ValidationError, match="postgresql\\+asyncpg://"):
        Settings(
            _env_file=None,
            database_url="sqlite:///./test.db",
            api_key_pepper=VALID_PEPPER,
        )


def test_rejects_short_api_key_pepper() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper="too-short",
        )


def test_production_blocks_dev_operator_context() -> None:
    with pytest.raises(ValidationError, match="ENABLE_DEV_OPERATOR_CONTEXT"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            enable_dev_operator_context=True,
            dev_operator_email="dev@example.com",
        )


def test_staging_blocks_dev_operator_context() -> None:
    with pytest.raises(ValidationError, match="ENABLE_DEV_OPERATOR_CONTEXT"):
        Settings(
            _env_file=None,
            app_env="staging",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            enable_dev_operator_context=True,
            dev_operator_email="dev@example.com",
        )


def test_production_blocks_debug_mode() -> None:
    with pytest.raises(ValidationError, match="DEBUG"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=True,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
        )


def test_production_blocks_placeholder_secrets() -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper="CHANGE_ME_GENERATE_AT_LEAST_32_RANDOM_CHARS",
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+asyncpg://user:CHANGE_ME@localhost:5432/aerofleet",
            api_key_pepper=VALID_PEPPER,
        )


def test_dev_context_requires_email() -> None:
    with pytest.raises(ValidationError, match="DEV_OPERATOR_EMAIL"):
        Settings(
            _env_file=None,
            app_env="development",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            enable_dev_operator_context=True,
            dev_operator_email=None,
        )


def test_cors_origins_parsing_and_wildcard_rejected() -> None:
    cfg = Settings(
        _env_file=None,
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        cors_allowed_origins="http://127.0.0.1:5173/, http://localhost:5173",
    )
    assert cfg.cors_allowed_origins == ["http://127.0.0.1:5173", "http://localhost:5173"]

    with pytest.raises(ValidationError, match="wildcard"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            cors_allowed_origins="*",
        )

    with pytest.raises(ValidationError, match="http://"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            cors_allowed_origins="ftp://bad.example.com",
        )
