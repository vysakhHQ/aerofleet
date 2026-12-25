"""Integration tests for WebSocket live telemetry, auth, isolation, and cleanup."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.realtime import TelemetryBroadcaster
from app.core.security import hash_password
from app.main import create_app
from app.models.drone import Drone
from app.models.telemetry import Telemetry
from app.models.user import User, UserRole
from app.schemas.telemetry import TelemetryIngestRequest
from app.services.telemetry_service import TelemetryService

_ALLOWED_ORIGIN = "http://127.0.0.1:5173"


def _make_settings(
    db_url: str,
    *,
    dev_email: str | None = "operator-a@example.com",
    enabled: bool = True,
    cors_origins: list[str] | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=db_url,
        api_key_pepper="ws-integration-test-pepper-at-least-32-chars",
        enable_dev_operator_context=enabled,
        dev_operator_email=dev_email,
        cors_allowed_origins=cors_origins if cors_origins is not None else [_ALLOWED_ORIGIN],
    )


def _bind_app(db_engine, settings: Settings):
    app = create_app(settings)
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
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
    return app


def test_ws_rejects_disabled_dev_context(db_engine, migrated_database: str) -> None:
    settings = _make_settings(migrated_database, enabled=False)
    app = _bind_app(db_engine, settings)

    with (
        TestClient(app) as client,
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect("/api/v1/ws/telemetry", headers={"Origin": _ALLOWED_ORIGIN}),
    ):
        pass

    assert exc_info.value.code == 4401


def test_ws_rejects_invalid_origin(
    db_engine,
    migrated_database: str,
    operator_a: User,
) -> None:
    settings = _make_settings(migrated_database, dev_email=operator_a.email)
    app = _bind_app(db_engine, settings)

    with (
        TestClient(app) as client,
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={"Origin": "https://evil.example.com"},
        ),
    ):
        pass

    assert exc_info.value.code == 4403


async def test_ws_rejects_inactive_user_and_viewer_role(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    inactive = User(
        id=uuid.uuid4(),
        email="inactive-ws@example.com",
        full_name="Inactive WS",
        password_hash=hash_password("ws-test-password-inactive"),
        role=UserRole.OPERATOR.value,
        is_active=False,
    )
    viewer = User(
        id=uuid.uuid4(),
        email="viewer-ws@example.com",
        full_name="Viewer WS",
        password_hash=hash_password("ws-test-password-viewer"),
        role=UserRole.VIEWER.value,
        is_active=True,
    )
    db_session.add_all([inactive, viewer])
    await db_session.commit()

    inactive_app = _bind_app(db_engine, _make_settings(migrated_database, dev_email=inactive.email))
    with (
        TestClient(inactive_app) as client,
        pytest.raises(WebSocketDisconnect) as exc_inactive,
        client.websocket_connect("/api/v1/ws/telemetry", headers={"Origin": _ALLOWED_ORIGIN}),
    ):
        pass
    assert exc_inactive.value.code == 4401

    viewer_app = _bind_app(db_engine, _make_settings(migrated_database, dev_email=viewer.email))
    with (
        TestClient(viewer_app) as client,
        pytest.raises(WebSocketDisconnect) as exc_viewer,
        client.websocket_connect("/api/v1/ws/telemetry", headers={"Origin": _ALLOWED_ORIGIN}),
    ):
        pass
    assert exc_viewer.value.code == 4403


def test_ws_delivers_live_telemetry_ping_pong_and_cleans_up(
    db_engine,
    migrated_database: str,
    operator_a: User,
) -> None:
    settings = _make_settings(migrated_database, dev_email=operator_a.email)
    app = _bind_app(db_engine, settings)

    with TestClient(app) as client:
        drone_resp = client.post(
            "/api/v1/drones",
            json={"name": "WS-Alpha-01", "serial_number": "SN-WS-A1", "model": "PX4-X500"},
        )
        assert drone_resp.status_code == 201
        drone = drone_resp.json()

        with client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={"Origin": _ALLOWED_ORIGIN},
        ) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            ingest_resp = client.post(
                f"/api/v1/drones/{drone['id']}/telemetry",
                json={
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                    "altitude_m": 62.5,
                    "heading_deg": 180.0,
                    "ground_speed_mps": 9.2,
                    "vertical_speed_mps": 0.4,
                    "battery_pct": 91.5,
                    "battery_voltage_v": 24.7,
                    "flight_mode": "AUTO_MISSION",
                    "armed": True,
                    "gps_satellites": 15,
                    "gps_fix_type": "RTK_FIXED",
                    "signal_strength_dbm": -56,
                },
                headers={"X-Drone-API-Key": drone["api_key"]},
            )
            assert ingest_resp.status_code == 201
            persisted = ingest_resp.json()

            event = ws.receive_json()
            assert event["type"] == "telemetry.updated"
            assert event["drone_id"] == drone["id"]
            assert event["last_seen_at"] == persisted["received_at"]
            assert event["telemetry"] == persisted

        # Verify broadcaster removes the socket after disconnect.
        remaining = asyncio.run(app.state.broadcaster.connection_count())
        assert remaining == 0


async def test_ws_cross_owner_isolation_and_dead_socket_pruning(
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    class _FakeWebSocket:
        def __init__(self, *, fail: bool = False) -> None:
            self.messages: list[dict] = []
            self._fail = fail

        async def send_json(self, data: dict) -> None:
            if self._fail:
                raise RuntimeError("socket closed")
            self.messages.append(data)

    drone_a = Drone(
        owner_id=operator_a.id,
        name="Iso-A",
        serial_number="SN-ISO-A",
        api_key_prefix="111122223333",
        api_key_hash="0" * 64,
    )
    db_session.add(drone_a)
    await db_session.flush()

    record = Telemetry(
        drone_id=drone_a.id,
        recorded_at=datetime.now(UTC),
        latitude=12.97,
        longitude=77.59,
        altitude_m=50.0,
        battery_pct=80.0,
    )
    db_session.add(record)
    await db_session.commit()
    await db_session.refresh(record)

    broadcaster = TelemetryBroadcaster()
    ws_a_live = _FakeWebSocket()
    ws_a_dead = _FakeWebSocket(fail=True)
    ws_b = _FakeWebSocket()

    await broadcaster.connect(operator_a.id, ws_a_live)
    await broadcaster.connect(operator_a.id, ws_a_dead)
    await broadcaster.connect(operator_b.id, ws_b)

    await broadcaster.publish_telemetry(operator_a.id, record)

    assert len(ws_a_live.messages) == 1
    assert ws_a_live.messages[0]["drone_id"] == str(drone_a.id)
    assert ws_b.messages == []
    assert await broadcaster.connection_count(operator_a.id) == 1
    assert await broadcaster.connection_count(operator_b.id) == 1


async def test_telemetry_service_does_not_broadcast_on_failed_commit(
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone = Drone(
        owner_id=operator_a.id,
        name="Commit-Guard",
        serial_number="SN-COMMIT-G",
        api_key_prefix="444455556666",
        api_key_hash="0" * 64,
    )
    db_session.add(drone)
    await db_session.commit()
    await db_session.refresh(drone)
    drone_id = drone.id

    class _SpyBroadcaster(TelemetryBroadcaster):
        def __init__(self) -> None:
            super().__init__()
            self.called = False

        async def publish_telemetry(self, owner_id: uuid.UUID, record: Telemetry) -> None:
            self.called = True

    spy = _SpyBroadcaster()
    service = TelemetryService(db_session, broadcaster=spy)

    # Confirm failing commit never triggers broadcast.
    original_commit = db_session.commit

    async def failing_commit() -> None:
        raise RuntimeError("simulated commit failure")

    db_session.commit = failing_commit  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="simulated commit failure"):
            await service.ingest_telemetry(
                path_drone_id=drone_id,
                authenticated_drone=drone,
                payload=TelemetryIngestRequest(
                    recorded_at=datetime.now(UTC),
                    latitude=12.97,
                    longitude=77.59,
                    altitude_m=40.0,
                    battery_pct=90.0,
                ),
            )
    finally:
        db_session.commit = original_commit  # type: ignore[method-assign]
        await db_session.rollback()

    assert spy.called is False
    persisted = (
        (await db_session.execute(select(Telemetry).where(Telemetry.drone_id == drone_id)))
        .scalars()
        .all()
    )
    assert persisted == []


def test_cors_preflight_allows_configured_origin_and_blocks_unknown(
    db_engine,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database, cors_origins=[_ALLOWED_ORIGIN])
    app = _bind_app(db_engine, settings)

    with TestClient(app) as client:
        allowed = client.options(
            "/api/v1/drones",
            headers={
                "Origin": _ALLOWED_ORIGIN,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == _ALLOWED_ORIGIN

        blocked = client.options(
            "/api/v1/drones",
            headers={
                "Origin": "https://attacker.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in blocked.headers
