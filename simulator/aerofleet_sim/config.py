"""Environment-based configuration enforcing exactly five unique drones."""

import uuid
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from aerofleet_sim.models import DroneConfig, MissionPattern

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_MISSION_ASSIGNMENT: tuple[MissionPattern, ...] = (
    MissionPattern.ORBIT,
    MissionPattern.FIGURE_EIGHT,
    MissionPattern.CORRIDOR,
    MissionPattern.HOVER_DRIFT,
    MissionPattern.PERIMETER,
)


class SimulatorSettings(BaseSettings):
    """Typed simulator settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    sim_api_base_url: str = "http://127.0.0.1:8000"
    sim_api_v1_prefix: str = "/api/v1"

    sim_interval_seconds: float = Field(default=1.0, ge=0.1, le=60.0, allow_inf_nan=False)
    sim_duration_seconds: float = Field(default=60.0, ge=0.0, le=86_400.0, allow_inf_nan=False)

    sim_request_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0, allow_inf_nan=False)
    sim_max_retries: int = Field(default=3, ge=0, le=10)
    sim_retry_base_delay_seconds: float = Field(default=0.5, ge=0.05, le=10.0, allow_inf_nan=False)
    sim_retry_max_delay_seconds: float = Field(default=8.0, ge=0.05, le=60.0, allow_inf_nan=False)

    sim_home_lat: float = Field(default=12.9716, ge=-90.0, le=90.0, allow_inf_nan=False)
    sim_home_lon: float = Field(default=77.5946, ge=-180.0, le=180.0, allow_inf_nan=False)
    sim_max_radius_m: float = Field(default=800.0, ge=50.0, le=5_000.0, allow_inf_nan=False)

    sim_random_seed: int | None = None
    sim_log_level: LogLevel = "INFO"

    sim_drone_1_name: str = Field(default="Atlas-01", min_length=1, max_length=100)
    sim_drone_1_id: uuid.UUID
    sim_drone_1_api_key: SecretStr

    sim_drone_2_name: str = Field(default="Atlas-02", min_length=1, max_length=100)
    sim_drone_2_id: uuid.UUID
    sim_drone_2_api_key: SecretStr

    sim_drone_3_name: str = Field(default="Atlas-03", min_length=1, max_length=100)
    sim_drone_3_id: uuid.UUID
    sim_drone_3_api_key: SecretStr

    sim_drone_4_name: str = Field(default="Atlas-04", min_length=1, max_length=100)
    sim_drone_4_id: uuid.UUID
    sim_drone_4_api_key: SecretStr

    sim_drone_5_name: str = Field(default="Atlas-05", min_length=1, max_length=100)
    sim_drone_5_id: uuid.UUID
    sim_drone_5_api_key: SecretStr

    @field_validator("sim_api_base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not (normalized.startswith("http://") or normalized.startswith("https://")):
            raise ValueError("SIM_API_BASE_URL must start with 'http://' or 'https://'.")
        return normalized

    @field_validator("sim_api_v1_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not normalized.startswith("/"):
            raise ValueError("SIM_API_V1_PREFIX must start with '/'.")
        return normalized

    @field_validator(
        "sim_drone_1_api_key",
        "sim_drone_2_api_key",
        "sim_drone_3_api_key",
        "sim_drone_4_api_key",
        "sim_drone_5_api_key",
    )
    @classmethod
    def validate_drone_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("Drone API key must not be empty.")
        if "CHANGE_ME" in raw.upper():
            raise ValueError("Drone API key must not use a CHANGE_ME placeholder value.")
        return SecretStr(raw)

    @model_validator(mode="after")
    def validate_fleet_integrity(self) -> "SimulatorSettings":
        if self.sim_retry_max_delay_seconds < self.sim_retry_base_delay_seconds:
            raise ValueError("SIM_RETRY_MAX_DELAY_SECONDS must be >= SIM_RETRY_BASE_DELAY_SECONDS.")

        ids = [
            self.sim_drone_1_id,
            self.sim_drone_2_id,
            self.sim_drone_3_id,
            self.sim_drone_4_id,
            self.sim_drone_5_id,
        ]
        if len(set(ids)) != 5:
            raise ValueError("All five simulated drone UUIDs must be unique.")

        keys = [
            self.sim_drone_1_api_key.get_secret_value(),
            self.sim_drone_2_api_key.get_secret_value(),
            self.sim_drone_3_api_key.get_secret_value(),
            self.sim_drone_4_api_key.get_secret_value(),
            self.sim_drone_5_api_key.get_secret_value(),
        ]
        if len(set(keys)) != 5:
            raise ValueError("All five simulated drone API keys must be unique.")

        return self

    def build_drone_configs(self) -> tuple[DroneConfig, ...]:
        """Build the immutable five-drone configuration tuple."""
        entries = (
            (1, self.sim_drone_1_name, self.sim_drone_1_id, self.sim_drone_1_api_key),
            (2, self.sim_drone_2_name, self.sim_drone_2_id, self.sim_drone_2_api_key),
            (3, self.sim_drone_3_name, self.sim_drone_3_id, self.sim_drone_3_api_key),
            (4, self.sim_drone_4_name, self.sim_drone_4_id, self.sim_drone_4_api_key),
            (5, self.sim_drone_5_name, self.sim_drone_5_id, self.sim_drone_5_api_key),
        )
        return tuple(
            DroneConfig(
                index=idx,
                name=name.strip(),
                drone_id=drone_id,
                api_key=api_key,
                mission=_MISSION_ASSIGNMENT[idx - 1],
            )
            for idx, name, drone_id, api_key in entries
        )


@lru_cache
def get_settings() -> SimulatorSettings:
    """Load and cache simulator settings."""
    return SimulatorSettings()
