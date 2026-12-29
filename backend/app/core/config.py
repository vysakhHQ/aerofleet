"""Environment-based application configuration with fail-fast safety guards."""

from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def normalize_origin(raw_origin: str) -> str | None:
    """Validate and normalize an HTTP(S) origin (no path, query, fragment, or userinfo)."""
    stripped = raw_origin.strip()
    if not stripped or stripped.lower() == "null":
        return None
    parts = urlsplit(stripped)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    if "@" in parts.netloc:
        return None
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: AppEnv = "development"
    app_name: str = "AeroFleet API"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False
    log_level: LogLevel = "INFO"

    database_url: str
    test_database_url: str | None = None
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_echo: bool = False

    api_key_pepper: SecretStr

    # JWT session authentication (HttpOnly cookie) and CSRF configuration.
    jwt_secret_key: SecretStr
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=60, ge=1, le=1440)
    auth_cookie_name: str = "aerofleet_access_token"
    csrf_cookie_name: str = "aerofleet_csrf_token"
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_cookie_secure: bool | None = None
    auth_cookie_domain: str | None = None

    telemetry_max_future_skew_seconds: int = Field(default=300, ge=0, le=86_400)
    ws_revalidation_interval_seconds: float = Field(default=30.0, gt=0.0, le=300.0)

    # Automated alert thresholds and offline detector lifecycle configuration.
    alert_low_battery_pct: float = Field(default=25.0, gt=0.0, le=100.0)
    alert_critical_battery_pct: float = Field(default=10.0, ge=0.0, lt=100.0)
    offline_after_seconds: float = Field(default=15.0, gt=0.0, le=3600.0)
    offline_check_interval_seconds: float = Field(default=5.0, gt=0.0, le=300.0)
    enable_offline_detector: bool = True

    # Explicit browser origins allowed for CORS, CSRF Origin checks, and WebSocket upgrades.
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Development-only seed script configuration (not used for API authentication).
    dev_seed_operator_email: str | None = None
    dev_seed_operator_full_name: str = "Development Operator"
    dev_seed_operator_password: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the postgresql+asyncpg:// scheme.")
        if any(ch.isspace() or ord(ch) < 32 for ch in value):
            raise ValueError("DATABASE_URL must not contain whitespace or control characters.")
        parts = urlsplit(value)
        try:
            _ = parts.port
        except ValueError as exc:
            raise ValueError(
                "DATABASE_URL has an invalid authority or port (URL-encode special characters "
                "in credentials)."
            ) from exc
        if not parts.hostname:
            raise ValueError("DATABASE_URL must include a hostname.")
        if not parts.path.lstrip("/"):
            raise ValueError("DATABASE_URL must include a database name.")
        return value

    @field_validator("test_database_url")
    @classmethod
    def validate_test_database_url(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("TEST_DATABASE_URL must use the postgresql+asyncpg:// scheme.")
        return value

    @field_validator("api_v1_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        normalized = value.rstrip("/")
        if not normalized.startswith("/"):
            raise ValueError("API_V1_PREFIX must start with '/'.")
        return normalized

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def parse_cors_allowed_origins(cls, value: object) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                import json

                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ALLOWED_ORIGINS JSON value must be a list of origins.")
                raw_items = [str(item) for item in parsed]
            else:
                raw_items = stripped.split(",")
        elif isinstance(value, list):
            raw_items = [str(item) for item in value]
        else:
            raise ValueError("CORS_ALLOWED_ORIGINS must be a comma-separated string or list.")

        origins: list[str] = []
        for item in raw_items:
            origin = item.strip()
            if not origin:
                continue
            if origin.rstrip("/") == "*":
                raise ValueError("CORS_ALLOWED_ORIGINS must not contain wildcard '*'.")
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ValueError(
                    "Each entry in CORS_ALLOWED_ORIGINS must start with 'http://' or 'https://'."
                )
            normalized = normalize_origin(origin)
            if normalized is None:
                raise ValueError(
                    f"Invalid origin in CORS_ALLOWED_ORIGINS: {origin!r}. "
                    "Must be scheme://host[:port] without path, query, fragment, or userinfo."
                )
            origins.append(normalized)
        return origins

    @field_validator("dev_seed_operator_email")
    @classmethod
    def normalize_optional_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        return normalized or None

    @field_validator("auth_cookie_name", "csrf_cookie_name")
    @classmethod
    def validate_cookie_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Cookie name must not be empty.")
        return normalized

    @field_validator("auth_cookie_domain")
    @classmethod
    def normalize_optional_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("api_key_pepper")
    @classmethod
    def validate_api_key_pepper(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if sum(not ch.isspace() for ch in raw) < 32:
            raise ValueError("API_KEY_PEPPER must contain at least 32 non-whitespace characters.")
        return value

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if sum(not ch.isspace() for ch in raw) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 non-whitespace characters.")
        return value

    @property
    def effective_auth_cookie_secure(self) -> bool:
        """Resolve Secure cookie flag (defaults to True in staging/production)."""
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.app_env in {"staging", "production"}

    @property
    def auth_cookie_path(self) -> str:
        """Scope session and CSRF cookies to the API prefix."""
        return self.api_v1_prefix or "/"

    @model_validator(mode="after")
    def enforce_environment_safety(self) -> "Settings":
        pepper = self.api_key_pepper.get_secret_value()
        jwt_secret = self.jwt_secret_key.get_secret_value()

        if jwt_secret == pepper:
            raise ValueError("JWT_SECRET_KEY must be distinct from API_KEY_PEPPER.")

        if self.auth_cookie_name == self.csrf_cookie_name:
            raise ValueError("AUTH_COOKIE_NAME and CSRF_COOKIE_NAME must be distinct.")

        if self.alert_critical_battery_pct >= self.alert_low_battery_pct:
            raise ValueError("ALERT_CRITICAL_BATTERY_PCT must be less than ALERT_LOW_BATTERY_PCT.")

        if self.app_env in {"production", "staging"}:
            if any(marker in pepper.upper() for marker in ("CHANGE_ME", "REPLACE_ME")):
                raise ValueError("API_KEY_PEPPER must not use a placeholder value.")
            if any(marker in jwt_secret.upper() for marker in ("CHANGE_ME", "REPLACE_ME")):
                raise ValueError("JWT_SECRET_KEY must not use a placeholder value.")
            if any(marker in self.database_url.upper() for marker in ("CHANGE_ME", "REPLACE_ME")):
                raise ValueError("DATABASE_URL must not use a placeholder value.")
            db_parts = urlsplit(self.database_url)
            if not db_parts.username or not db_parts.password:
                raise ValueError(
                    "DATABASE_URL must include non-empty username and password in "
                    "staging/production."
                )
            decoded_db_password = unquote(db_parts.password).strip().lower()
            weak_passwords = {
                "password",
                "postgres",
                "aerofleet",
                "changeme",
                "secret",
                "admin",
                "root",
                "123456",
                "test",
            }
            if decoded_db_password in weak_passwords or any(
                marker in decoded_db_password.upper() for marker in ("CHANGE_ME", "REPLACE_ME")
            ):
                raise ValueError("DATABASE_URL must not use a placeholder or default password.")
            for origin in self.cors_allowed_origins:
                upper_origin = origin.upper()
                if any(
                    marker in upper_origin for marker in ("CHANGE_ME", "REPLACE_ME", "YOUR_DOMAIN")
                ):
                    raise ValueError("CORS_ALLOWED_ORIGINS must not use a placeholder value.")
            if self.auth_cookie_secure is False:
                raise ValueError("AUTH_COOKIE_SECURE must be true in staging/production.")

        if self.auth_cookie_samesite == "none" and not self.effective_auth_cookie_secure:
            raise ValueError("AUTH_COOKIE_SECURE must be true when AUTH_COOKIE_SAMESITE is 'none'.")

        if self.app_env == "production" and self.debug:
            raise ValueError("DEBUG cannot be enabled in production.")

        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings loaded from environment."""
    return Settings()
