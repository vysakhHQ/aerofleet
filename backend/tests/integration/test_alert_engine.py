"""Integration tests for battery alerts, offline detection, concurrency, and live WS events."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.realtime import TelemetryBroadcaster
from app.core.security import create_access_token, derive_csrf_token
from app.main import create_app
from app.models.alert import Alert, AlertSeverity, AlertType
from app.models.drone import Drone, DroneStatus
from app.models.telemetry import Telemetry
from app.models.user import User
from app.schemas.telemetry import TelemetryIngestRequest
from app.services.offline_detector import offline_detector_loop, run_offline_sweep
from app.services.telemetry_service import TelemetryService

_ALLOWED_ORIGIN = "http://127.0.0.1:5173"


def _payload(battery_pct: float) -> dict[str, object]:
    return {
        "recorded_at": datetime.now(UTC).isoformat(),
        "latitude": 12.9716,
        "longitude": 77.5946,
        "altitude_m": 55.0,
        "battery_pct": battery_pct,
    }


async def test_battery_alert_warning_escalation_ack_preservation_and_recovery(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post(
            "/api/v1/drones",
            json={"name": "Batt-01", "serial_number": "SN-BATT-01"},
        )
    ).json()
    drone_id = uuid.UUID(drone["id"])
    headers = {"X-Drone-API-Key": drone["api_key"]}

    # >= 25%: no active low-battery alert.
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(25.0), headers=headers
        )
    ).status_code == 201
    alerts = (await api_client.get("/api/v1/alerts")).json()["items"]
    assert alerts == []

    # < 25%: creates one warning alert.
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(24.5), headers=headers
        )
    ).status_code == 201
    alerts = (await api_client.get("/api/v1/alerts")).json()["items"]
    assert len(alerts) == 1
    first_alert_id = alerts[0]["id"]
    assert alerts[0]["alert_type"] == AlertType.LOW_BATTERY.value
    assert alerts[0]["severity"] == AlertSeverity.WARNING.value
    assert alerts[0]["resolved_at"] is None

    # Acknowledge the active warning alert.
    ack_resp = await api_client.patch(f"/api/v1/alerts/{first_alert_id}/acknowledge")
    assert ack_resp.status_code == 200
    ack_at = ack_resp.json()["acknowledged_at"]
    ack_by = ack_resp.json()["acknowledged_by"]
    assert ack_resp.json()["acknowledged"] is True

    # < 10%: escalates the SAME alert row to critical (never creates a second row).
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(8.2), headers=headers
        )
    ).status_code == 201
    alerts = (await api_client.get("/api/v1/alerts")).json()["items"]
    assert len(alerts) == 1
    assert alerts[0]["id"] == first_alert_id
    assert alerts[0]["severity"] == AlertSeverity.CRITICAL.value
    assert alerts[0]["acknowledged"] is True
    assert alerts[0]["acknowledged_by"] == ack_by
    assert alerts[0]["acknowledged_at"] == ack_at

    # Staying below 25% keeps the single critical alert without duplicating.
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(14.0), headers=headers
        )
    ).status_code == 201
    alerts = (await api_client.get("/api/v1/alerts")).json()["items"]
    assert len(alerts) == 1
    assert alerts[0]["severity"] == AlertSeverity.CRITICAL.value

    # Recovery to >= 25%: resolves the alert while preserving acknowledgement audit fields.
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(25.0), headers=headers
        )
    ).status_code == 201
    alerts = (await api_client.get("/api/v1/alerts")).json()["items"]
    assert len(alerts) == 1
    assert alerts[0]["id"] == first_alert_id
    assert alerts[0]["resolved_at"] is not None
    assert alerts[0]["acknowledged"] is True
    assert alerts[0]["acknowledged_by"] == ack_by
    assert alerts[0]["acknowledged_at"] == ack_at

    # A subsequent low-battery drop after resolution creates a NEW alert row.
    assert (
        await api_client.post(
            f"/api/v1/drones/{drone_id}/telemetry", json=_payload(20.0), headers=headers
        )
    ).status_code == 201
    db_session.expire_all()
    all_alerts = (
        (
            await db_session.execute(
                select(Alert).where(Alert.drone_id == drone_id).order_by(Alert.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(all_alerts) == 2
    assert str(all_alerts[1].id) != first_alert_id
    assert all_alerts[1].resolved_at is None
    assert all_alerts[1].acknowledged is False


async def test_offline_detection_exclusions_dedup_and_recovery(
    db_engine,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    now = datetime.now(UTC)
    stale_drone = Drone(
        owner_id=operator_a.id,
        name="Stale-01",
        serial_number="SN-STALE-01",
        status=DroneStatus.ONLINE.value,
        api_key_prefix="aa1111111111",
        api_key_hash="0" * 64,
        last_seen_at=now - timedelta(seconds=20),
    )
    fresh_drone = Drone(
        owner_id=operator_a.id,
        name="Fresh-01",
        serial_number="SN-FRESH-01",
        status=DroneStatus.ONLINE.value,
        api_key_prefix="bb2222222222",
        api_key_hash="0" * 64,
        last_seen_at=now - timedelta(seconds=5),
    )
    never_seen = Drone(
        owner_id=operator_a.id,
        name="Never-01",
        serial_number="SN-NEVER-01",
        status=DroneStatus.OFFLINE.value,
        api_key_prefix="cc3333333333",
        api_key_hash="0" * 64,
        last_seen_at=None,
    )
    retired_drone = Drone(
        owner_id=operator_a.id,
        name="Retired-01",
        serial_number="SN-RET-01",
        status=DroneStatus.RETIRED.value,
        api_key_prefix="dd4444444444",
        api_key_hash="0" * 64,
        last_seen_at=now - timedelta(minutes=5),
    )
    db_session.add_all([stale_drone, fresh_drone, never_seen, retired_drone])
    await db_session.commit()
    stale_id = stale_drone.id

    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )
    broadcaster = TelemetryBroadcaster()

    first = await run_offline_sweep(
        session_factory, broadcaster, offline_after_seconds=15.0, now=now
    )
    assert len(first) == 1
    owner_id, offline_alert = first[0]
    assert owner_id == operator_a.id
    assert offline_alert.drone_id == stale_id
    assert offline_alert.alert_type == AlertType.OFFLINE.value

    # Repeated sweep creates zero duplicate offline alerts.
    second = await run_offline_sweep(
        session_factory, broadcaster, offline_after_seconds=15.0, now=now + timedelta(seconds=5)
    )
    assert second == []

    # Acknowledge the offline alert, then resume telemetry and confirm audit preservation.
    async with session_factory() as s:
        alert_row = await s.get(Alert, offline_alert.id)
        assert alert_row is not None
        alert_row.acknowledged = True
        alert_row.acknowledged_by = operator_a.id
        alert_row.acknowledged_at = now
        await s.commit()
        ack_at = alert_row.acknowledged_at

    async with session_factory() as s:
        drone_row = await s.get(Drone, stale_id)
        assert drone_row is not None
        await TelemetryService(s, broadcaster=broadcaster).ingest_telemetry(
            path_drone_id=stale_id,
            authenticated_drone=drone_row,
            payload=TelemetryIngestRequest(
                recorded_at=datetime.now(UTC),
                latitude=12.97,
                longitude=77.59,
                altitude_m=45.0,
                battery_pct=80.0,
            ),
        )

    async with session_factory() as s:
        resolved = await s.get(Alert, offline_alert.id)
        assert resolved is not None
        assert resolved.resolved_at is not None
        assert resolved.acknowledged is True
        assert resolved.acknowledged_by == operator_a.id
        assert resolved.acknowledged_at == ack_at


async def test_partial_unique_index_and_concurrent_alert_creation(
    db_engine,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone = Drone(
        owner_id=operator_a.id,
        name="Race-01",
        serial_number="SN-RACE-01",
        status=DroneStatus.ONLINE.value,
        api_key_prefix="ee5555555555",
        api_key_hash="0" * 64,
        last_seen_at=datetime.now(UTC) - timedelta(seconds=30),
    )
    db_session.add(drone)
    await db_session.commit()
    drone_id = drone.id

    # Direct duplicate active insert must fail at PostgreSQL unique partial index.
    db_session.add(
        Alert(
            drone_id=drone_id,
            alert_type=AlertType.LOW_BATTERY.value,
            severity=AlertSeverity.WARNING.value,
            message="First active",
        )
    )
    await db_session.commit()

    db_session.add(
        Alert(
            drone_id=drone_id,
            alert_type=AlertType.LOW_BATTERY.value,
            severity=AlertSeverity.CRITICAL.value,
            message="Duplicate active",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    # Concurrent offline sweeps must create exactly one active offline alert.
    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )
    broadcaster = TelemetryBroadcaster()
    now = datetime.now(UTC)
    sweep_results = await asyncio.gather(
        *[
            run_offline_sweep(session_factory, broadcaster, offline_after_seconds=15.0, now=now)
            for _ in range(5)
        ]
    )
    assert sum(len(batch) for batch in sweep_results) == 1

    # Concurrent low-battery telemetry ingestions must keep exactly one active alert.
    async def _ingest_low() -> Telemetry:
        async with session_factory() as s:
            d = await s.get(Drone, drone_id)
            assert d is not None
            return await TelemetryService(s, broadcaster=broadcaster).ingest_telemetry(
                path_drone_id=drone_id,
                authenticated_drone=d,
                payload=TelemetryIngestRequest(
                    recorded_at=datetime.now(UTC),
                    latitude=12.97,
                    longitude=77.59,
                    altitude_m=30.0,
                    battery_pct=5.0,
                ),
            )

    await asyncio.gather(*[_ingest_low() for _ in range(5)])
    async with session_factory() as s:
        active_low = (
            (
                await s.execute(
                    select(Alert).where(
                        Alert.drone_id == drone_id,
                        Alert.alert_type == AlertType.LOW_BATTERY.value,
                        Alert.resolved_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(active_low) == 1
        assert active_low[0].severity == AlertSeverity.CRITICAL.value


def test_ws_broadcasts_alert_updated_strictly_to_owner(
    db_engine,
    migrated_database: str,
    operator_a: User,
    operator_b: User,
) -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        api_key_pepper="alert-ws-test-pepper-at-least-32-chars-01",
        jwt_secret_key="alert-ws-test-jwt-secret-at-least-32-c-02",
        cors_allowed_origins=[_ALLOWED_ORIGIN],
        enable_offline_detector=False,
    )
    app = create_app(settings)
    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_settings] = lambda: settings

    secret = settings.jwt_secret_key.get_secret_value()
    tok_a, _ = create_access_token(
        subject=operator_a.id,
        secret_key=secret,
        algorithm="HS256",
        expires_delta=timedelta(minutes=30),
    )
    csrf_a = derive_csrf_token(tok_a, secret)
    tok_b, _ = create_access_token(
        subject=operator_b.id,
        secret_key=secret,
        algorithm="HS256",
        expires_delta=timedelta(minutes=30),
    )
    csrf_b = derive_csrf_token(tok_b, secret)

    with TestClient(app) as client:
        drone_a = client.post(
            "/api/v1/drones",
            json={"name": "WS-Alert-A", "serial_number": "SN-WSA-1"},
            headers={"X-CSRF-Token": csrf_a, "Cookie": f"{settings.auth_cookie_name}={tok_a}"},
        ).json()
        drone_b = client.post(
            "/api/v1/drones",
            json={"name": "WS-Alert-B", "serial_number": "SN-WSB-1"},
            headers={"X-CSRF-Token": csrf_b, "Cookie": f"{settings.auth_cookie_name}={tok_b}"},
        ).json()

        with (
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={tok_a}",
                },
            ) as ws_a,
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={tok_b}",
                },
            ) as ws_b,
        ):
            # Trigger telemetry + low_battery alert on owner A's drone.
            resp = client.post(
                f"/api/v1/drones/{drone_a['id']}/telemetry",
                json=_payload(18.0),
                headers={"X-Drone-API-Key": drone_a["api_key"]},
            )
            assert resp.status_code == 201

            first_msg = ws_a.receive_json()
            second_msg = ws_a.receive_json()
            assert {first_msg["type"], second_msg["type"]} == {
                "telemetry.updated",
                "alert.updated",
            }
            alert_event = first_msg if first_msg["type"] == "alert.updated" else second_msg
            assert alert_event["drone_id"] == drone_a["id"]
            assert alert_event["alert"]["severity"] == "warning"

            # Owner B must only see owner B's events (never owner A's alert).
            resp_b = client.post(
                f"/api/v1/drones/{drone_b['id']}/telemetry",
                json=_payload(90.0),
                headers={"X-Drone-API-Key": drone_b["api_key"]},
            )
            assert resp_b.status_code == 201
            b_msg = ws_b.receive_json()
            assert b_msg["type"] == "telemetry.updated"
            assert b_msg["drone_id"] == drone_b["id"]

            # Acknowledge owner A's alert and confirm owner A receives alert.updated.
            ack = client.patch(
                f"/api/v1/alerts/{alert_event['alert']['id']}/acknowledge",
                headers={"X-CSRF-Token": csrf_a, "Cookie": f"{settings.auth_cookie_name}={tok_a}"},
            )
            assert ack.status_code == 200
            ack_event = ws_a.receive_json()
            assert ack_event["type"] == "alert.updated"
            assert ack_event["alert"]["acknowledged"] is True


async def test_offline_detector_loop_cancels_cleanly_and_lifespan_manages_task(
    db_engine,
    migrated_database: str,
) -> None:
    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )
    broadcaster = TelemetryBroadcaster()
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        offline_detector_loop(
            session_factory,
            broadcaster,
            stop_event,
            check_interval_seconds=60.0,
            offline_after_seconds=15.0,
        )
    )
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        api_key_pepper="lifespan-test-pepper-at-least-32-chars-01",
        jwt_secret_key="lifespan-test-jwt-secret-at-least-32-c-02",
        enable_offline_detector=True,
        offline_check_interval_seconds=60.0,
    )
    app = create_app(settings)
    with TestClient(app):
        assert app.state.offline_detector_task is not None
        assert not app.state.offline_detector_task.done()
    assert app.state.offline_detector_task.done()
