"""Environment-based configuration for the AeroFleet PX4 MAVLink bridge."""

import uuid
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parent / ".env"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_SUPPORTED_MAVLINK_PREFIXES = (
    "udpin:",
    "udpout:",
    "udp:",
    "udpbcast:",
    "tcp:",
    "tcpin:",
    "serial:",
)


class BridgeSettings(BaseSettings):
    """Typed configuration for connecting one PX4 SITL vehicle to AeroFleet."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    px4_api_base_url: str = "http://127.0.0.1:8000"
    px4_api_v1_prefix: str = "/api/v1"

    px4_drone_id: uuid.UUID
    px4_drone_api_key: SecretStr

    px4_mavlink_url: str = "udpin:0.0.0.0:14540"
    px4_target_system: int = Field(default=1, ge=0, le=255)

    px4_send_interval_seconds: float = Field(default=1.0, ge=0.1, le=60.0, allow_inf_nan=False)
    px4_max_state_age_seconds: float = Field(default=5.0, ge=0.5, le=60.0, allow_inf_nan=False)
    px4_use_relative_altitude: bool = False
    px4_duration_seconds: float = Field(default=0.0, ge=0.0, le=86_400.0, allow_inf_nan=False)

    px4_connection_timeout_seconds: float = Field(
        default=10.0, ge=0.5, le=120.0, allow_inf_nan=False
    )
    px4_reconnect_base_delay_seconds: float = Field(
        default=0.5, ge=0.05, le=30.0, allow_inf_nan=False
    )
    px4_reconnect_max_delay_seconds: float = Field(
        default=10.0, ge=0.05, le=120.0, allow_inf_nan=False
    )

    px4_http_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0, allow_inf_nan=False)
    px4_max_retries: int = Field(default=3, ge=0, le=10)
    px4_retry_base_delay_seconds: float = Field(default=0.5, ge=0.05, le=10.0, allow_inf_nan=False)
    px4_retry_max_delay_seconds: float = Field(default=8.0, ge=0.05, le=60.0, allow_inf_nan=False)
    px4_max_consecutive_auth_failures: int = Field(default=3, ge=1, le=20)

    px4_log_level: LogLevel = "INFO"

    @field_validator("px4_api_base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not (normalized.startswith("http://") or normalized.startswith("https://")):
            raise ValueError("PX4_API_BASE_URL must start with 'http://' or 'https://'.")
        return normalized

    @field_validator("px4_api_v1_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not normalized.startswith("/"):
            raise ValueError("PX4_API_V1_PREFIX must start with '/'.")
        return normalized

    @field_validator("px4_drone_api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("PX4_DRONE_API_KEY must not be empty.")
        if "CHANGE_ME" in raw.upper():
            raise ValueError("PX4_DRONE_API_KEY must not use a CHANGE_ME placeholder value.")
        return SecretStr(raw)

    @field_validator("px4_mavlink_url")
    @classmethod
    def validate_mavlink_url(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("PX4_MAVLINK_URL must not be empty.")
        lowered = normalized.lower()
        if not lowered.startswith(_SUPPORTED_MAVLINK_PREFIXES) and not normalized.startswith("/"):
            raise ValueError(
                "PX4_MAVLINK_URL must use a supported pymavlink scheme "
                f"({', '.join(_SUPPORTED_MAVLINK_PREFIXES)}) or serial device path."
            )
        return normalized

    @model_validator(mode="after")
    def validate_delay_bounds(self) -> "BridgeSettings":
        if self.px4_reconnect_max_delay_seconds < self.px4_reconnect_base_delay_seconds:
            raise ValueError(
                "PX4_RECONNECT_MAX_DELAY_SECONDS must be >= PX4_RECONNECT_BASE_DELAY_SECONDS."
            )
        if self.px4_retry_max_delay_seconds < self.px4_retry_base_delay_seconds:
            raise ValueError("PX4_RETRY_MAX_DELAY_SECONDS must be >= PX4_RETRY_BASE_DELAY_SECONDS.")
        if self.px4_drone_id.int == 0:
            raise ValueError("PX4_DRONE_ID must not be the placeholder nil UUID.")
        return self

    @property
    def ingest_url(self) -> str:
        """Full AeroFleet telemetry ingestion URL for the configured PX4 drone."""
        return (
            f"{self.px4_api_base_url}{self.px4_api_v1_prefix}/drones/{self.px4_drone_id}/telemetry"
        )


@lru_cache
def get_settings() -> BridgeSettings:
    """Load and cache bridge settings from environment / .env."""
    return BridgeSettings()
