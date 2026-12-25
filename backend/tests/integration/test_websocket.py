"""Integration tests for WebSocket JWT cookie auth, origin checks, isolation, and cleanup."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.api.deps import get_db_session
from app.api.v1 import ws as ws_module
from app.core.config import Settings, get_settings
from app.core.realtime import TelemetryBroadcaster
from app.core.security import create_access_token, derive_csrf_token, hash_password
from app.main import create_app
from app.models.drone import Drone
from app.models.telemetry import Telemetry
from app.models.user import User, UserRole
from app.schemas.telemetry import TelemetryIngestRequest
from app.services.telemetry_service import TelemetryService

_ALLOWED_ORIGIN = "http://127.0.0.1:5173"
_TEST_PEPPER = "ws-integration-test-pepper-at-least-32-chars"
_TEST_JWT_SECRET = "ws-integration-test-jwt-secret-at-least-32-c"


def _make_settings(
    db_url: str,
    *,
    cors_origins: list[str] | None = None,
    ws_revalidation_interval_seconds: float = 30.0,
) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=db_url,
        api_key_pepper=_TEST_PEPPER,
        jwt_secret_key=_TEST_JWT_SECRET,
        cors_allowed_origins=cors_origins if cors_origins is not None else [_ALLOWED_ORIGIN],
        ws_revalidation_interval_seconds=ws_revalidation_interval_seconds,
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


def _mint_cookie_and_csrf(user_id: uuid.UUID, settings: Settings) -> tuple[str, str]:
    secret = settings.jwt_secret_key.get_secret_value()
    token, _ = create_access_token(
        subject=user_id,
        secret_key=secret,
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=30),
    )
    return token, derive_csrf_token(token, secret)


def test_ws_rejects_missing_expired_tampered_and_query_tokens(
    db_engine,
    migrated_database: str,
    operator_a: User,
) -> None:
    settings = _make_settings(migrated_database)
    app = _bind_app(db_engine, settings)
    valid_token, _ = _mint_cookie_and_csrf(operator_a.id, settings)
    now = datetime.now(UTC)
    expired_token = jwt.encode(
        {
            "sub": str(operator_a.id),
            "iat": int((now - timedelta(minutes=10)).timestamp()),
            "exp": int((now - timedelta(seconds=5)).timestamp()),
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    tampered_token = valid_token[:-1] + ("A" if valid_token[-1] != "A" else "B")

    with TestClient(app) as client:
        with (
            pytest.raises(WebSocketDisconnect) as exc_missing,
            client.websocket_connect("/api/v1/ws/telemetry", headers={"Origin": _ALLOWED_ORIGIN}),
        ):
            pass
        assert exc_missing.value.code == 4401

        with (
            pytest.raises(WebSocketDisconnect) as exc_query,
            client.websocket_connect(
                f"/api/v1/ws/telemetry?token={valid_token}",
                headers={"Origin": _ALLOWED_ORIGIN},
            ),
        ):
            pass
        assert exc_query.value.code == 4401

        for bad_token in (expired_token, tampered_token):
            with (
                pytest.raises(WebSocketDisconnect) as exc_bad,
                client.websocket_connect(
                    "/api/v1/ws/telemetry",
                    headers={
                        "Origin": _ALLOWED_ORIGIN,
                        "Cookie": f"{settings.auth_cookie_name}={bad_token}",
                    },
                ),
            ):
                pass
            assert exc_bad.value.code == 4401


def test_ws_rejects_invalid_empty_and_null_origin(
    db_engine,
    migrated_database: str,
    operator_a: User,
) -> None:
    settings = _make_settings(migrated_database)
    app = _bind_app(db_engine, settings)
    token, _ = _mint_cookie_and_csrf(operator_a.id, settings)

    with TestClient(app) as client:
        for origin in ("https://evil.example.com", "null", ""):
            with (
                pytest.raises(WebSocketDisconnect) as exc_info,
                client.websocket_connect(
                    "/api/v1/ws/telemetry",
                    headers={
                        "Origin": origin,
                        "Cookie": f"{settings.auth_cookie_name}={token}",
                    },
                ),
            ):
                pass
            assert exc_info.value.code == 4403

        # Non-browser client omitting Origin header completely is still permitted.
        with client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={"Cookie": f"{settings.auth_cookie_name}={token}"},
        ) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}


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

    settings = _make_settings(migrated_database)
    inactive_token, _ = _mint_cookie_and_csrf(inactive.id, settings)
    viewer_token, _ = _mint_cookie_and_csrf(viewer.id, settings)
    app = _bind_app(db_engine, settings)

    with TestClient(app) as client:
        with (
            pytest.raises(WebSocketDisconnect) as exc_inactive,
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={inactive_token}",
                },
            ),
        ):
            pass
        assert exc_inactive.value.code == 4401

        with (
            pytest.raises(WebSocketDisconnect) as exc_viewer,
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={viewer_token}",
                },
            ),
        ):
            pass
        assert exc_viewer.value.code == 4403


def test_ws_delivers_live_telemetry_ping_pong_and_isolates_owners(
    db_engine,
    migrated_database: str,
    operator_a: User,
    operator_b: User,
) -> None:
    settings = _make_settings(migrated_database)
    app = _bind_app(db_engine, settings)
    token_a, csrf_a = _mint_cookie_and_csrf(operator_a.id, settings)
    token_b, csrf_b = _mint_cookie_and_csrf(operator_b.id, settings)

    with TestClient(app) as client:
        drone_a = client.post(
            "/api/v1/drones",
            json={"name": "WS-Alpha-01", "serial_number": "SN-WS-A1", "model": "PX4-X500"},
            headers={
                "X-CSRF-Token": csrf_a,
                "Cookie": f"{settings.auth_cookie_name}={token_a}",
            },
        )
        assert drone_a.status_code == 201
        drone_a_body = drone_a.json()

        drone_b = client.post(
            "/api/v1/drones",
            json={"name": "WS-Bravo-01", "serial_number": "SN-WS-B1", "model": "PX4-X500"},
            headers={
                "X-CSRF-Token": csrf_b,
                "Cookie": f"{settings.auth_cookie_name}={token_b}",
            },
        )
        assert drone_b.status_code == 201
        drone_b_body = drone_b.json()

        with (
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={token_a}",
                },
            ) as ws_a,
            client.websocket_connect(
                "/api/v1/ws/telemetry",
                headers={
                    "Origin": _ALLOWED_ORIGIN,
                    "Cookie": f"{settings.auth_cookie_name}={token_b}",
                },
            ) as ws_b,
        ):
            ws_a.send_json({"type": "ping"})
            assert ws_a.receive_json() == {"type": "pong"}

            ingest_a = client.post(
                f"/api/v1/drones/{drone_a_body['id']}/telemetry",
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
                headers={"X-Drone-API-Key": drone_a_body["api_key"]},
            )
            assert ingest_a.status_code == 201
            persisted_a = ingest_a.json()

            event_a = ws_a.receive_json()
            assert event_a["type"] == "telemetry.updated"
            assert event_a["drone_id"] == drone_a_body["id"]
            assert event_a["last_seen_at"] == persisted_a["received_at"]
            assert event_a["telemetry"] == persisted_a

            # Ingest for operator_b and confirm ws_b receives ONLY operator_b's event
            # (never operator_a's earlier message).
            ingest_b = client.post(
                f"/api/v1/drones/{drone_b_body['id']}/telemetry",
                json={
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "latitude": 12.9816,
                    "longitude": 77.6046,
                    "altitude_m": 55.0,
                    "battery_pct": 85.0,
                },
                headers={"X-Drone-API-Key": drone_b_body["api_key"]},
            )
            assert ingest_b.status_code == 201
            event_b = ws_b.receive_json()
            assert event_b["drone_id"] == drone_b_body["id"]

        # Verify broadcaster removes both sockets after disconnect.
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
            self.alert_called = False

        async def publish_telemetry(self, owner_id: uuid.UUID, record: Telemetry) -> None:
            self.called = True

        async def publish_alert(self, owner_id: uuid.UUID, alert) -> None:
            self.alert_called = True

    spy = _SpyBroadcaster()
    service = TelemetryService(db_session, broadcaster=spy)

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
                    battery_pct=5.0,
                ),
            )
    finally:
        db_session.commit = original_commit  # type: ignore[method-assign]
        await db_session.rollback()

    assert spy.called is False
    assert spy.alert_called is False
    persisted = (
        (await db_session.execute(select(Telemetry).where(Telemetry.drone_id == drone_id)))
        .scalars()
        .all()
    )
    assert persisted == []


def test_cors_preflight_allows_configured_origin_csrf_header_and_blocks_unknown(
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
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type,X-CSRF-Token",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == _ALLOWED_ORIGIN
        assert "x-csrf-token" in allowed.headers.get("access-control-allow-headers", "").lower()

        blocked = client.options(
            "/api/v1/drones",
            headers={
                "Origin": "https://attacker.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in blocked.headers


def test_ws_closes_when_jwt_expires_while_connected(
    db_engine,
    migrated_database: str,
    operator_a: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(migrated_database, ws_revalidation_interval_seconds=0.05)
    app = _bind_app(db_engine, settings)
    token, _ = _mint_cookie_and_csrf(operator_a.id, settings)
    fake_now = datetime.now(UTC)
    monkeypatch.setattr(ws_module, "_utc_now", lambda: fake_now)

    with TestClient(app) as client:
        with client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={
                "Origin": _ALLOWED_ORIGIN,
                "Cookie": f"{settings.auth_cookie_name}={token}",
            },
        ) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            # Advance server clock past the 30-minute JWT expiry deterministically.
            fake_now = fake_now + timedelta(minutes=31)
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_text()
            assert exc_info.value.code == 4401

        assert asyncio.run(app.state.broadcaster.connection_count()) == 0


def test_ws_closes_on_deactivation_and_role_downgrade_while_valid_stays_open(
    db_engine,
    migrated_database: str,
    operator_a: User,
) -> None:
    settings = _make_settings(migrated_database, ws_revalidation_interval_seconds=0.05)
    app = _bind_app(db_engine, settings)
    token, csrf_token = _mint_cookie_and_csrf(operator_a.id, settings)
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )

    async def _set_user_state(*, is_active: bool, role: str) -> None:
        async with session_factory() as s:
            user = await s.get(User, operator_a.id)
            assert user is not None
            user.is_active = is_active
            user.role = role
            await s.commit()

    with TestClient(app) as client:
        drone_resp = client.post(
            "/api/v1/drones",
            json={"name": "Reval-01", "serial_number": "SN-REVAL-01"},
            headers={
                "X-CSRF-Token": csrf_token,
                "Cookie": f"{settings.auth_cookie_name}={token}",
            },
        )
        assert drone_resp.status_code == 201
        drone = drone_resp.json()

        # 1. Valid operator stays connected across multiple revalidation intervals.
        with client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={
                "Origin": _ALLOWED_ORIGIN,
                "Cookie": f"{settings.auth_cookie_name}={token}",
            },
        ) as ws:
            import time

            time.sleep(0.18)
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            ingest = client.post(
                f"/api/v1/drones/{drone['id']}/telemetry",
                json={
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "latitude": 12.97,
                    "longitude": 77.59,
                    "altitude_m": 40.0,
                    "battery_pct": 82.0,
                },
                headers={"X-Drone-API-Key": drone["api_key"]},
            )
            assert ingest.status_code == 201
            assert ws.receive_json()["drone_id"] == drone["id"]

            # 2. Downgrading role to viewer closes the open socket with 4403.
            asyncio.run(_set_user_state(is_active=True, role=UserRole.VIEWER.value))
            with pytest.raises(WebSocketDisconnect) as exc_role:
                ws.receive_text()
            assert exc_role.value.code == 4403

        assert asyncio.run(app.state.broadcaster.connection_count()) == 0

        # 3. Deactivating an active operator closes the open socket with 4401.
        asyncio.run(_set_user_state(is_active=True, role=UserRole.OPERATOR.value))
        with client.websocket_connect(
            "/api/v1/ws/telemetry",
            headers={
                "Origin": _ALLOWED_ORIGIN,
                "Cookie": f"{settings.auth_cookie_name}={token}",
            },
        ) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            asyncio.run(_set_user_state(is_active=False, role=UserRole.OPERATOR.value))
            with pytest.raises(WebSocketDisconnect) as exc_inactive:
                ws.receive_text()
            assert exc_inactive.value.code == 4401

        assert asyncio.run(app.state.broadcaster.connection_count()) == 0
