"""Data models matching the AeroFleet backend telemetry contract."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class MissionPattern(StrEnum):
    """Distinct bounded flight patterns assigned to the five simulated drones."""

    ORBIT = "orbit"
    FIGURE_EIGHT = "figure_eight"
    CORRIDOR = "corridor"
    HOVER_DRIFT = "hover_drift"
    PERIMETER = "perimeter"


class FlightPhase(StrEnum):
    """Realistic PX4-aligned flight lifecycle phase."""

    TAKEOFF = "TAKEOFF"
    CRUISE = "CRUISE"
    RTL = "RTL"
    LAND = "LAND"
    RECHARGING = "RECHARGING"


@dataclass(frozen=True, slots=True)
class DroneConfig:
    """Immutable runtime identity and credentials for one simulated drone."""

    index: int
    name: str
    drone_id: uuid.UUID
    api_key: SecretStr = field(repr=False)
    mission: MissionPattern = MissionPattern.ORBIT


class TelemetryPayload(BaseModel):
    """Exact client mirror of backend TelemetryIngestRequest (extra fields forbidden)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    recorded_at: datetime
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    altitude_m: float = Field(ge=-500.0, le=20_000.0, allow_inf_nan=False)
    heading_deg: float = Field(ge=0.0, lt=360.0, allow_inf_nan=False)
    ground_speed_mps: float = Field(ge=0.0, allow_inf_nan=False)
    vertical_speed_mps: float = Field(allow_inf_nan=False)
    battery_pct: float = Field(ge=0.0, le=100.0, allow_inf_nan=False)
    battery_voltage_v: float = Field(ge=0.0, allow_inf_nan=False)
    flight_mode: str = Field(min_length=1, max_length=40)
    armed: bool
    gps_satellites: int = Field(ge=0, le=64)
    gps_fix_type: str = Field(min_length=1, max_length=32)
    signal_strength_dbm: int = Field(ge=-150, le=0)

    @field_validator("recorded_at")
    @classmethod
    def require_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("recorded_at must include timezone information.")
        return value.astimezone(UTC)

    def to_api_dict(self) -> dict[str, Any]:
        """Serialize payload with ISO-8601 UTC 'Z' timestamp for the REST API."""
        data = self.model_dump(mode="python")
        data["recorded_at"] = self.recorded_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        return data


@dataclass(frozen=True, slots=True)
class SendOutcome:
    """Result of attempting to deliver a single telemetry payload."""

    succeeded: bool
    status_code: int | None
    attempts: int
    retries: int
    retryable_failure: bool
    latency_ms: float
    error_message: str | None = None
    cancelled: bool = False


@dataclass(slots=True)
class DroneStats:
    """Mutable per-drone transmission counters."""

    name: str
    drone_id: uuid.UUID
    attempted: int = 0
    succeeded: int = 0
    retried: int = 0
    failed_retryable: int = 0
    failed_non_retryable: int = 0
    last_status_code: int | None = None
    last_latency_ms: float | None = None
    total_latency_ms: float = 0.0

    @property
    def avg_latency_ms(self) -> float:
        if self.succeeded == 0:
            return 0.0
        return self.total_latency_ms / self.succeeded

    def record(self, outcome: SendOutcome) -> None:
        self.attempted += 1
        self.retried += outcome.retries
        self.last_status_code = outcome.status_code
        self.last_latency_ms = outcome.latency_ms
        if outcome.succeeded:
            self.succeeded += 1
            self.total_latency_ms += outcome.latency_ms
        elif outcome.cancelled:
            return
        elif outcome.retryable_failure:
            self.failed_retryable += 1
        else:
            self.failed_non_retryable += 1
