"""Unit tests for Pydantic request/response schemas and telemetry validation."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas.drone import DroneCreateRequest, DroneResponse
from app.schemas.telemetry import TelemetryIngestRequest


def _valid_telemetry_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "recorded_at": datetime(2026, 12, 24, 18, 0, 0, tzinfo=UTC),
        "latitude": 12.9716,
        "longitude": 77.5946,
        "altitude_m": 120.5,
        "heading_deg": 270.0,
        "ground_speed_mps": 12.3,
        "vertical_speed_mps": -0.4,
        "battery_pct": 84.5,
        "battery_voltage_v": 22.8,
        "flight_mode": "POSCTL",
        "armed": True,
        "gps_satellites": 14,
        "gps_fix_type": "3D_FIX",
        "signal_strength_dbm": -62,
    }
    payload.update(overrides)
    return payload


def test_valid_telemetry_ingest_schema() -> None:
    model = TelemetryIngestRequest(**_valid_telemetry_payload())
    assert model.latitude == 12.9716
    assert model.flight_mode == "POSCTL"


@pytest.mark.parametrize("bad_lat", [-90.001, 90.001, float("nan"), float("inf")])
def test_telemetry_rejects_invalid_latitude(bad_lat: float) -> None:
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(**_valid_telemetry_payload(latitude=bad_lat))


@pytest.mark.parametrize("bad_lon", [-180.001, 180.001, float("-inf"), float("nan")])
def test_telemetry_rejects_invalid_longitude(bad_lon: float) -> None:
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(**_valid_telemetry_payload(longitude=bad_lon))


@pytest.mark.parametrize("bad_bat", [-0.1, 100.1, float("nan"), float("inf")])
def test_telemetry_rejects_invalid_battery_pct(bad_bat: float) -> None:
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(**_valid_telemetry_payload(battery_pct=bad_bat))


@pytest.mark.parametrize(
    "overrides",
    [
        {"altitude_m": -501.0},
        {"altitude_m": 20001.0},
        {"heading_deg": -1.0},
        {"heading_deg": 360.0},
        {"ground_speed_mps": -0.1},
        {"battery_voltage_v": -1.0},
        {"gps_satellites": -1},
        {"gps_satellites": 65},
        {"signal_strength_dbm": -151},
        {"signal_strength_dbm": 1},
    ],
)
def test_telemetry_rejects_out_of_range_flight_fields(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(**_valid_telemetry_payload(**overrides))


def test_telemetry_rejects_naive_recorded_at() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        TelemetryIngestRequest(
            **_valid_telemetry_payload(recorded_at=datetime(2026, 12, 24, 18, 0, 0))
        )


def test_telemetry_forbids_client_supplied_received_at_and_drone_id() -> None:
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(
            **_valid_telemetry_payload(received_at=datetime(2026, 12, 24, 18, 0, 1, tzinfo=UTC))
        )
    with pytest.raises(ValidationError):
        TelemetryIngestRequest(**_valid_telemetry_payload(drone_id="abc"))


def test_drone_create_forbids_extra_fields_and_strips_whitespace() -> None:
    model = DroneCreateRequest(name="  Scout-01  ", serial_number="  SN-001 ")
    assert model.name == "Scout-01"
    assert model.serial_number == "SN-001"

    with pytest.raises(ValidationError):
        DroneCreateRequest(name="Scout", serial_number="SN-1", owner_id="fake")


def test_drone_response_never_defines_secret_fields() -> None:
    fields = set(DroneResponse.model_fields.keys())
    assert "api_key_hash" not in fields
    assert "api_key" not in fields
    assert "api_key_prefix" in fields
