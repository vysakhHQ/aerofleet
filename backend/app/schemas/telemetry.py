"""Pydantic schemas for telemetry ingestion and historical queries."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TelemetryIngestRequest(BaseModel):
    """Telemetry payload submitted by a drone authenticated via X-Drone-API-Key.

    Server assigns received_at and derives drone_id from the authenticated API key;
    neither field may be supplied in the request body.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    recorded_at: datetime
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    altitude_m: float = Field(ge=-500.0, le=20_000.0, allow_inf_nan=False)
    heading_deg: float | None = Field(default=None, ge=0.0, lt=360.0, allow_inf_nan=False)
    ground_speed_mps: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    vertical_speed_mps: float | None = Field(default=None, allow_inf_nan=False)
    battery_pct: float = Field(ge=0.0, le=100.0, allow_inf_nan=False)
    battery_voltage_v: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    flight_mode: str | None = Field(default=None, min_length=1, max_length=40)
    armed: bool | None = None
    gps_satellites: int | None = Field(default=None, ge=0, le=64)
    gps_fix_type: str | None = Field(default=None, min_length=1, max_length=32)
    signal_strength_dbm: int | None = Field(default=None, ge=-150, le=0)

    @field_validator("recorded_at")
    @classmethod
    def require_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("recorded_at must include timezone information (e.g., UTC 'Z').")
        return value


class TelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    drone_id: uuid.UUID
    recorded_at: datetime
    received_at: datetime
    latitude: float
    longitude: float
    altitude_m: float
    heading_deg: float | None
    ground_speed_mps: float | None
    vertical_speed_mps: float | None
    battery_pct: float
    battery_voltage_v: float | None
    flight_mode: str | None
    armed: bool | None
    gps_satellites: int | None
    gps_fix_type: str | None
    signal_strength_dbm: int | None
