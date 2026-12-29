"""Unit tests for environment configuration, JWT settings, and production safety guards."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID_DB = "postgresql+asyncpg://user:pass@localhost:5432/aerofleet"
VALID_PEPPER = "a-very-strong-random-pepper-value-with-32-plus-chars"
VALID_JWT_SECRET = "a-different-strong-jwt-secret-with-32-plus-chars"


def test_valid_development_settings_defaults() -> None:
    cfg = Settings(
        _env_file=None,
        app_env="development",
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        jwt_secret_key=VALID_JWT_SECRET,
    )
    assert cfg.jwt_algorithm == "HS256"
    assert cfg.jwt_access_token_expire_minutes == 60
    assert cfg.auth_cookie_samesite == "lax"
    assert cfg.effective_auth_cookie_secure is False
    assert cfg.auth_cookie_path == "/api/v1"


def test_staging_and_production_default_to_secure_cookies() -> None:
    for env in ("staging", "production"):
        cfg = Settings(
            _env_file=None,
            app_env=env,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
        )
        assert cfg.effective_auth_cookie_secure is True


def test_rejects_non_asyncpg_database_url() -> None:
    with pytest.raises(ValidationError, match="postgresql\\+asyncpg://"):
        Settings(
            _env_file=None,
            database_url="sqlite:///./test.db",
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
        )


def test_rejects_short_secrets_and_key_reuse() -> None:
    with pytest.raises(ValidationError, match="API_KEY_PEPPER"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper="too-short",
            jwt_secret_key=VALID_JWT_SECRET,
        )

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key="too-short",
        )

    with pytest.raises(ValidationError, match="distinct"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_PEPPER,
        )

    for bad_secret in (" " * 40, "  short-padded-with-spaces  " + " " * 16):
        with pytest.raises(ValidationError, match="non-whitespace"):
            Settings(
                _env_file=None,
                database_url=VALID_DB,
                api_key_pepper=bad_secret,
                jwt_secret_key=VALID_JWT_SECRET,
            )
        with pytest.raises(ValidationError, match="non-whitespace"):
            Settings(
                _env_file=None,
                database_url=VALID_DB,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=bad_secret,
            )


def test_rejects_duplicate_cookie_names_and_bad_ws_interval() -> None:
    with pytest.raises(ValidationError, match="distinct"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            auth_cookie_name="shared_cookie",
            csrf_cookie_name="shared_cookie",
        )

    for bad_interval in (0, -5, 301):
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                database_url=VALID_DB,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
                ws_revalidation_interval_seconds=bad_interval,
            )


def test_alert_and_offline_defaults_and_threshold_order() -> None:
    cfg = Settings(
        _env_file=None,
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        jwt_secret_key=VALID_JWT_SECRET,
    )
    assert cfg.alert_low_battery_pct == 25.0
    assert cfg.alert_critical_battery_pct == 10.0
    assert cfg.offline_after_seconds == 15.0
    assert cfg.offline_check_interval_seconds == 5.0
    assert cfg.enable_offline_detector is True

    with pytest.raises(ValidationError, match="ALERT_CRITICAL_BATTERY_PCT"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            alert_low_battery_pct=20.0,
            alert_critical_battery_pct=20.0,
        )


def test_rejects_invalid_jwt_algorithm_and_expiry_bounds() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            jwt_algorithm="none",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            jwt_access_token_expire_minutes=0,
        )


def test_production_and_staging_block_insecure_cookies() -> None:
    for env in ("staging", "production"):
        with pytest.raises(ValidationError, match="AUTH_COOKIE_SECURE"):
            Settings(
                _env_file=None,
                app_env=env,
                database_url=VALID_DB,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
                auth_cookie_secure=False,
            )


def test_samesite_none_requires_secure_cookie() -> None:
    with pytest.raises(ValidationError, match="AUTH_COOKIE_SECURE"):
        Settings(
            _env_file=None,
            app_env="development",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            auth_cookie_samesite="none",
        )

    cfg = Settings(
        _env_file=None,
        app_env="development",
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        jwt_secret_key=VALID_JWT_SECRET,
        auth_cookie_samesite="none",
        auth_cookie_secure=True,
    )
    assert cfg.effective_auth_cookie_secure is True


def test_production_blocks_debug_mode() -> None:
    with pytest.raises(ValidationError, match="DEBUG"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=True,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
        )


def test_production_blocks_placeholder_secrets() -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper="CHANGE_ME_GENERATE_AT_LEAST_32_RANDOM_CHARS",
            jwt_secret_key=VALID_JWT_SECRET,
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key="CHANGE_ME_GENERATE_DIFFERENT_32_PLUS_CHAR_JWT_SECRET",
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+asyncpg://user:CHANGE_ME@localhost:5432/aerofleet",
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
        )


def test_cors_origins_parsing_and_wildcard_rejected() -> None:
    cfg = Settings(
        _env_file=None,
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        jwt_secret_key=VALID_JWT_SECRET,
        cors_allowed_origins="http://127.0.0.1:5173/, http://localhost:5173",
    )
    assert cfg.cors_allowed_origins == ["http://127.0.0.1:5173", "http://localhost:5173"]

    with pytest.raises(ValidationError, match="wildcard"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            cors_allowed_origins="*",
        )

    with pytest.raises(ValidationError, match="http://"):
        Settings(
            _env_file=None,
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key=VALID_JWT_SECRET,
            cors_allowed_origins="ftp://bad.example.com",
        )

    for bad_origin in (
        "https://app.example.com/path",
        "https://app.example.com?foo=bar",
        "https://app.example.com#section",
        "https://user:pass@app.example.com",
    ):
        with pytest.raises(ValidationError, match="Invalid origin"):
            Settings(
                _env_file=None,
                database_url=VALID_DB,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
                cors_allowed_origins=bad_origin,
            )


def test_database_url_rejects_malformed_and_whitespace() -> None:
    secret_marker = "super-secret-unencoded-value"
    bad_urls = [
        f"postgresql+asyncpg://user:{secret_marker} @db:5432/aerofleet",
        f"postgresql+asyncpg://user:{secret_marker}:extra@db:badport/aerofleet",
        "postgresql+asyncpg://user:secret@/aerofleet",
        "postgresql+asyncpg://user:secret@db:5432/",
    ]
    for bad_url in bad_urls:
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                _env_file=None,
                database_url=bad_url,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
            )
        # Custom error messages must not echo the raw password/URL.
        assert all(secret_marker not in err["msg"] for err in exc_info.value.errors())


def test_production_blocks_missing_weak_and_placeholder_credentials_and_origins() -> None:
    for bad_db in (
        "postgresql+asyncpg://db:5432/aerofleet",
        "postgresql+asyncpg://aerofleet:@db:5432/aerofleet",
        "postgresql+asyncpg://aerofleet:password@db:5432/aerofleet",
        "postgresql+asyncpg://aerofleet:postgres@db:5432/aerofleet",
        "postgresql+asyncpg://aerofleet:REPLACE_ME_DB_PASS@db:5432/aerofleet",
        "postgresql+asyncpg://aerofleet:REPLACE%5FME@db:5432/aerofleet",
    ):
        with pytest.raises(ValidationError, match="DATABASE_URL"):
            Settings(
                _env_file=None,
                app_env="production",
                database_url=bad_db,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
            )

    with pytest.raises(ValidationError, match="API_KEY_PEPPER|placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper="REPLACE_ME_WITH_AT_LEAST_32_RANDOM_CHARS",
            jwt_secret_key=VALID_JWT_SECRET,
        )

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY|placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url=VALID_DB,
            api_key_pepper=VALID_PEPPER,
            jwt_secret_key="REPLACE_ME_WITH_DIFFERENT_32_RANDOM_CHARS",
        )

    for bad_origin in (
        "https://CHANGE_ME_DOMAIN.example.com",
        "https://REPLACE_ME.example.com",
        "https://YOUR_DOMAIN.example.com",
    ):
        with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
            Settings(
                _env_file=None,
                app_env="production",
                database_url=VALID_DB,
                api_key_pepper=VALID_PEPPER,
                jwt_secret_key=VALID_JWT_SECRET,
                cors_allowed_origins=bad_origin,
            )
