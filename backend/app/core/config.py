"""Environment-based application configuration with fail-fast safety guards."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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

    telemetry_max_future_skew_seconds: int = Field(default=300, ge=0, le=86_400)

    # Explicit browser origins allowed for CORS and WebSocket upgrades (empty = deny cross-origin).
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Milestone 1 temporary bridge until JWT authentication is added in Milestone 4.
    enable_dev_operator_context: bool = False
    dev_operator_email: str | None = None

    # Development-only seed script configuration.
    dev_seed_operator_email: str | None = None
    dev_seed_operator_full_name: str = "Development Operator"
    dev_seed_operator_password: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the postgresql+asyncpg:// scheme.")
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
            origin = item.strip().rstrip("/")
            if not origin:
                continue
            if origin == "*":
                raise ValueError("CORS_ALLOWED_ORIGINS must not contain wildcard '*'.")
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ValueError(
                    "Each entry in CORS_ALLOWED_ORIGINS must start with 'http://' or 'https://'."
                )
            origins.append(origin)
        return origins

    @field_validator("dev_operator_email", "dev_seed_operator_email")
    @classmethod
    def normalize_optional_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        return normalized or None

    @field_validator("api_key_pepper")
    @classmethod
    def validate_api_key_pepper(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if len(raw) < 32:
            raise ValueError("API_KEY_PEPPER must be at least 32 characters long.")
        return value

    @model_validator(mode="after")
    def enforce_environment_safety(self) -> "Settings":
        if self.app_env in {"production", "staging"}:
            if self.enable_dev_operator_context:
                raise ValueError(
                    "ENABLE_DEV_OPERATOR_CONTEXT cannot be enabled outside development/test."
                )
            pepper = self.api_key_pepper.get_secret_value()
            if "CHANGE_ME" in pepper.upper():
                raise ValueError("API_KEY_PEPPER must not use a placeholder value.")
            if "CHANGE_ME" in self.database_url.upper():
                raise ValueError("DATABASE_URL must not use a placeholder value.")

        if self.app_env == "production" and self.debug:
            raise ValueError("DEBUG cannot be enabled in production.")

        if self.enable_dev_operator_context and not self.dev_operator_email:
            raise ValueError(
                "DEV_OPERATOR_EMAIL must be set when ENABLE_DEV_OPERATOR_CONTEXT is true."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings loaded from environment."""
    return Settings()
