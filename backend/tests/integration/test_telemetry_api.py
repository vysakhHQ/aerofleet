"""Integration tests for telemetry ingestion auth, timestamps, constraints, and queries."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.telemetry import Telemetry
from app.models.user import User


def _sample_payload(recorded_at: datetime | None = None, **overrides: object) -> dict[str, object]:
    ts = recorded_at if recorded_at is not None else datetime.now(UTC) - timedelta(seconds=10)
    data: dict[str, object] = {
        "recorded_at": ts.isoformat(),
        "latitude": 37.7749,
        "longitude": -122.4194,
        "altitude_m": 115.2,
        "heading_deg": 182.5,
        "ground_speed_mps": 9.8,
        "vertical_speed_mps": 0.6,
        "battery_pct": 76.4,
        "battery_voltage_v": 22.1,
        "flight_mode": "AUTO_MISSION",
        "armed": True,
        "gps_satellites": 15,
        "gps_fix_type": "RTK_FIXED",
        "signal_strength_dbm": -58,
    }
    data.update(overrides)
    return data


async def test_ingest_telemetry_sets_server_received_at_and_last_seen(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Telemetry-01", "serial_number": "SN-TEL-01"},
        )
    ).json()
    recorded_at = datetime.now(UTC) - timedelta(minutes=2)

    resp = await api_client.post(
        f"/api/v1/drones/{drone['id']}/telemetry",
        json=_sample_payload(recorded_at=recorded_at),
        headers={"X-Drone-API-Key": drone["api_key"]},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert isinstance(body["id"], int)
    assert body["drone_id"] == drone["id"]
    assert body["flight_mode"] == "AUTO_MISSION"
    assert body["gps_satellites"] == 15

    parsed_recorded = datetime.fromisoformat(body["recorded_at"].replace("Z", "+00:00"))
    parsed_received = datetime.fromisoformat(body["received_at"].replace("Z", "+00:00"))
    assert parsed_recorded == recorded_at
    assert parsed_received > parsed_recorded

    refreshed = (await api_client.get(f"/api/v1/drones/{drone['id']}")).json()
    assert refreshed["last_seen_at"] == body["received_at"]


async def test_telemetry_auth_rejects_missing_invalid_and_cross_drone_keys(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    drone_a = (
        await api_client.post("/api/v1/drones", json={"name": "A", "serial_number": "SN-A"})
    ).json()
    drone_b = (
        await api_client.post("/api/v1/drones", json={"name": "B", "serial_number": "SN-B"})
    ).json()
    payload = _sample_payload()

    missing = await api_client.post(f"/api/v1/drones/{drone_a['id']}/telemetry", json=payload)
    malformed = await api_client.post(
        f"/api/v1/drones/{drone_a['id']}/telemetry",
        json=payload,
        headers={"X-Drone-API-Key": "invalid"},
    )
    wrong_key = await api_client.post(
        f"/api/v1/drones/{drone_a['id']}/telemetry",
        json=payload,
        headers={"X-Drone-API-Key": "af_0123456789ab_" + "A" * 43},
    )
    assert missing.status_code == malformed.status_code == wrong_key.status_code == 401
    assert (
        missing.json()["error"]["message"]
        == malformed.json()["error"]["message"]
        == wrong_key.json()["error"]["message"]
    )

    cross_drone = await api_client.post(
        f"/api/v1/drones/{drone_b['id']}/telemetry",
        json=payload,
        headers={"X-Drone-API-Key": drone_a["api_key"]},
    )
    assert cross_drone.status_code == 403

    await api_client.patch(f"/api/v1/drones/{drone_a['id']}", json={"status": "retired"})
    retired_resp = await api_client.post(
        f"/api/v1/drones/{drone_a['id']}/telemetry",
        json=payload,
        headers={"X-Drone-API-Key": drone_a["api_key"]},
    )
    assert retired_resp.status_code == 401


async def test_telemetry_rejects_far_future_timestamp(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post("/api/v1/drones", json={"name": "Clock", "serial_number": "SN-CLK"})
    ).json()
    future_ts = datetime.now(UTC) + timedelta(hours=1)
    resp = await api_client.post(
        f"/api/v1/drones/{drone['id']}/telemetry",
        json=_sample_payload(recorded_at=future_ts),
        headers={"X-Drone-API-Key": drone["api_key"]},
    )
    assert resp.status_code == 422


async def test_telemetry_query_time_filter_pagination_and_latest(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post("/api/v1/drones", json={"name": "Hist", "serial_number": "SN-HIST"})
    ).json()
    drone_id = drone["id"]
    assert (await api_client.get(f"/api/v1/drones/{drone_id}/telemetry/latest")).status_code == 404

    base = datetime.now(UTC) - timedelta(minutes=10)
    for idx in range(3):
        resp = await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry",
            json=_sample_payload(recorded_at=base + timedelta(minutes=idx), battery_pct=90 - idx),
            headers={"X-Drone-API-Key": drone["api_key"]},
        )
        assert resp.status_code == 201

    latest = await api_client.get(f"/api/v1/drones/{drone_id}/telemetry/latest")
    assert latest.status_code == 200
    assert latest.json()["battery_pct"] == 88.0

    filtered = await api_client.get(
        f"/api/v1/drones/{drone_id}/telemetry",
        params={
            "from_time": (base + timedelta(seconds=30)).isoformat(),
            "to_time": (base + timedelta(minutes=1, seconds=30)).isoformat(),
            "limit": 10,
            "offset": 0,
        },
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["battery_pct"] == 89.0

    bad_range = await api_client.get(
        f"/api/v1/drones/{drone_id}/telemetry",
        params={
            "from_time": (base + timedelta(minutes=5)).isoformat(),
            "to_time": base.isoformat(),
        },
    )
    assert bad_range.status_code == 422


@pytest.mark.parametrize(
    "overrides",
    [
        {"latitude": 91.0},
        {"longitude": -181.0},
        {"battery_pct": 105.0},
        {"heading_deg": 360.0},
        {"ground_speed_mps": -5.0},
    ],
)
async def test_telemetry_db_check_constraints_enforced(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    overrides: dict[str, object],
) -> None:
    drone = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": f"Chk-{uuid.uuid4().hex[:6]}", "serial_number": f"SN-{uuid.uuid4().hex}"},
        )
    ).json()
    kwargs = {
        "drone_id": uuid.UUID(drone["id"]),
        "recorded_at": datetime.now(UTC),
        "latitude": 0.0,
        "longitude": 0.0,
        "altitude_m": 10.0,
        "battery_pct": 50.0,
    }
    kwargs.update(overrides)
    db_session.add(Telemetry(**kwargs))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
