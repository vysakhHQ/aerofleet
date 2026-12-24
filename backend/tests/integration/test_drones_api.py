"""Integration tests for drone management, ownership, and API-key lifecycle."""

import uuid
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.alert import Alert, AlertSeverity
from app.models.drone import Drone
from app.models.telemetry import Telemetry
from app.models.user import User


async def test_create_list_get_drone_hides_key_hash(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    resp = await api_client.post(
        "/api/v1/drones",
        json={"name": "Falcon-01", "serial_number": "SN-FALCON-01", "model": "PX4-X500"},
    )
    assert resp.status_code == 201
    created = resp.json()
    plaintext_key = created["api_key"]
    assert plaintext_key.startswith(f"af_{created['api_key_prefix']}_")
    assert "api_key_hash" not in created
    assert created["owner_id"] == str(operator_a.id)

    db_drone = (
        await db_session.execute(select(Drone).where(Drone.id == uuid.UUID(created["id"])))
    ).scalar_one()
    assert db_drone.api_key_hash != plaintext_key
    assert plaintext_key not in db_drone.api_key_hash

    list_resp = await api_client.get("/api/v1/drones")
    assert list_resp.status_code == 200
    listed = list_resp.json()
    assert listed["total"] == 1
    assert "api_key" not in listed["items"][0]
    assert "api_key_hash" not in listed["items"][0]

    get_resp = await api_client.get(f"/api/v1/drones/{created['id']}")
    assert get_resp.status_code == 200
    assert "api_key" not in get_resp.json()
    assert "api_key_hash" not in get_resp.json()


async def test_duplicate_serial_and_name_return_409(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    first = await api_client.post(
        "/api/v1/drones",
        json={"name": "Hawk-01", "serial_number": "SN-HAWK-01"},
    )
    assert first.status_code == 201

    dup_serial = await api_client.post(
        "/api/v1/drones",
        json={"name": "Hawk-02", "serial_number": "SN-HAWK-01"},
    )
    assert dup_serial.status_code == 409

    dup_name = await api_client.post(
        "/api/v1/drones",
        json={"name": "Hawk-01", "serial_number": "SN-HAWK-02"},
    )
    assert dup_name.status_code == 409


async def test_update_drone_and_ownership_isolation(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    other_drone = Drone(
        owner_id=operator_b.id,
        name="Bravo-01",
        serial_number="SN-BRAVO-01",
        api_key_prefix="aabbccddeeff",
        api_key_hash="0" * 64,
    )
    db_session.add(other_drone)
    await db_session.commit()
    await db_session.refresh(other_drone)

    assert (await api_client.get(f"/api/v1/drones/{other_drone.id}")).status_code == 404
    assert (
        await api_client.patch(f"/api/v1/drones/{other_drone.id}", json={"status": "online"})
    ).status_code == 404
    assert (await api_client.post(f"/api/v1/drones/{other_drone.id}/rotate-key")).status_code == 404
    assert (await api_client.post(f"/api/v1/drones/{other_drone.id}/revoke-key")).status_code == 404

    own = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Alpha-01", "serial_number": "SN-ALPHA-01"},
        )
    ).json()
    updated = await api_client.patch(
        f"/api/v1/drones/{own['id']}",
        json={"status": "maintenance", "model": "Custom-Quad"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "maintenance"
    assert updated.json()["model"] == "Custom-Quad"

    bad_status = await api_client.patch(
        f"/api/v1/drones/{own['id']}",
        json={"status": "destroyed"},
    )
    assert bad_status.status_code == 422


async def test_rotate_and_revoke_key_lifecycle(
    api_client: AsyncClient,
    operator_a: User,
) -> None:
    created = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Relay-01", "serial_number": "SN-RELAY-01"},
        )
    ).json()
    drone_id = created["id"]
    old_key = created["api_key"]

    rotated = await api_client.post(f"/api/v1/drones/{drone_id}/rotate-key")
    assert rotated.status_code == 200
    new_key = rotated.json()["api_key"]
    assert new_key != old_key
    assert rotated.json()["api_key_prefix"] != created["api_key_prefix"]

    payload = {
        "recorded_at": "2026-12-24T18:00:00Z",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "altitude_m": 50.0,
        "battery_pct": 90.0,
    }
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry",
            json=payload,
            headers={"X-Drone-API-Key": old_key},
        )
    ).status_code == 401
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry",
            json=payload,
            headers={"X-Drone-API-Key": new_key},
        )
    ).status_code == 201

    revoked = await api_client.post(f"/api/v1/drones/{drone_id}/revoke-key")
    assert revoked.status_code == 200
    assert revoked.json()["api_key_revoked_at"] is not None

    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry",
            json=payload,
            headers={"X-Drone-API-Key": new_key},
        )
    ).status_code == 401


async def test_operator_endpoints_reject_when_dev_context_disabled(
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    disabled_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        api_key_pepper="disabled-context-pepper-value-32-plus-chars",
        enable_dev_operator_context=False,
    )
    app = create_app(disabled_settings)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_settings] = lambda: disabled_settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/api/v1/drones")
        assert resp.status_code == 401


async def test_cannot_delete_user_owning_drones(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    created = await api_client.post(
        "/api/v1/drones",
        json={"name": "Owned-01", "serial_number": "SN-OWNED-01"},
    )
    assert created.status_code == 201

    with pytest.raises(IntegrityError):
        await db_session.execute(delete(User).where(User.id == operator_a.id))
        await db_session.flush()
    await db_session.rollback()


async def test_delete_drone_cascades_telemetry_and_alerts(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone_a = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Delete-A", "serial_number": "SN-DEL-A"},
        )
    ).json()
    drone_b = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Keep-B", "serial_number": "SN-KEEP-B"},
        )
    ).json()
    drone_a_id = uuid.UUID(drone_a["id"])
    drone_b_id = uuid.UUID(drone_b["id"])

    tel_a = Telemetry(
        drone_id=drone_a_id,
        recorded_at=datetime.now(UTC),
        latitude=12.9716,
        longitude=77.5946,
        altitude_m=80.0,
        battery_pct=65.0,
    )
    tel_b = Telemetry(
        drone_id=drone_b_id,
        recorded_at=datetime.now(UTC),
        latitude=12.9816,
        longitude=77.6046,
        altitude_m=95.0,
        battery_pct=82.0,
    )
    db_session.add_all([tel_a, tel_b])
    await db_session.flush()

    alert_a = Alert(
        drone_id=drone_a_id,
        telemetry_id=tel_a.id,
        alert_type="low_battery",
        severity=AlertSeverity.WARNING.value,
        message="Drone A battery warning",
    )
    alert_b = Alert(
        drone_id=drone_b_id,
        telemetry_id=tel_b.id,
        alert_type="low_battery",
        severity=AlertSeverity.INFO.value,
        message="Drone B info alert",
    )
    db_session.add_all([alert_a, alert_b])
    await db_session.commit()

    del_resp = await api_client.delete(f"/api/v1/drones/{drone_a_id}")
    assert del_resp.status_code == 204
    assert del_resp.content == b""

    assert (await api_client.get(f"/api/v1/drones/{drone_a_id}")).status_code == 404
    assert (await api_client.delete(f"/api/v1/drones/{drone_a_id}")).status_code == 404

    tel_a_count = (
        await db_session.execute(
            select(func.count()).select_from(Telemetry).where(Telemetry.drone_id == drone_a_id)
        )
    ).scalar_one()
    alert_a_count = (
        await db_session.execute(
            select(func.count()).select_from(Alert).where(Alert.drone_id == drone_a_id)
        )
    ).scalar_one()
    tel_b_count = (
        await db_session.execute(
            select(func.count()).select_from(Telemetry).where(Telemetry.drone_id == drone_b_id)
        )
    ).scalar_one()
    alert_b_count = (
        await db_session.execute(
            select(func.count()).select_from(Alert).where(Alert.drone_id == drone_b_id)
        )
    ).scalar_one()
    assert tel_a_count == 0
    assert alert_a_count == 0
    assert tel_b_count == 1
    assert alert_b_count == 1


async def test_delete_drone_cross_owner_and_missing_return_404(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    other_drone = Drone(
        owner_id=operator_b.id,
        name="Bravo-Protected",
        serial_number="SN-BRAVO-PROT",
        api_key_prefix="112233445566",
        api_key_hash="0" * 64,
    )
    db_session.add(other_drone)
    await db_session.commit()
    await db_session.refresh(other_drone)

    cross_resp = await api_client.delete(f"/api/v1/drones/{other_drone.id}")
    assert cross_resp.status_code == 404

    missing_resp = await api_client.delete(f"/api/v1/drones/{uuid.uuid4()}")
    assert missing_resp.status_code == 404

    still_exists = (
        await db_session.execute(select(Drone).where(Drone.id == other_drone.id))
    ).scalar_one_or_none()
    assert still_exists is not None
