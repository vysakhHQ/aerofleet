"""Integration tests for register/login/me/logout, cookies, CSRF/Origin, and isolation."""

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models.alert import Alert, AlertSeverity
from app.models.user import User, UserRole

_ALLOWED_ORIGIN = "http://127.0.0.1:5173"
_EVIL_ORIGIN = "https://evil.example.com"
_TEST_PEPPER = "auth-api-test-pepper-at-least-32-chars-00001"
_TEST_JWT_SECRET = "auth-api-test-jwt-secret-at-least-32-chars-2"


def _make_settings(
    migrated_database: str,
    *,
    app_env: str = "test",
    cors_origins: list[str] | None = None,
    samesite: str = "lax",
    cookie_secure: bool | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        app_env=app_env,
        database_url=migrated_database,
        api_key_pepper=_TEST_PEPPER,
        jwt_secret_key=_TEST_JWT_SECRET,
        cors_allowed_origins=cors_origins if cors_origins is not None else [_ALLOWED_ORIGIN],
        auth_cookie_samesite=samesite,
        auth_cookie_secure=cookie_secure,
    )


def _bind_client(
    db_engine,
    settings: Settings,
    *,
    base_url: str = "http://testserver",
) -> AsyncClient:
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
    return AsyncClient(transport=ASGITransport(app=app), base_url=base_url)


def _find_set_cookie(headers: list[str], name: str) -> str:
    prefix = f"{name}="
    matches = [hdr for hdr in headers if hdr.startswith(prefix)]
    assert matches, f"Missing Set-Cookie header for {name!r}; got {headers}"
    return matches[-1]


async def test_register_assigns_operator_sets_httponly_cookie_and_hashes_password(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database)
    async with _bind_client(db_engine, settings) as client:
        resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "  New.Operator@Example.COM ",
                "full_name": " New Operator ",
                "password": "very-strong-password-123",
            },
            headers={"Origin": _ALLOWED_ORIGIN},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["user"]["email"] == "new.operator@example.com"
        assert body["user"]["full_name"] == "New Operator"
        assert body["user"]["role"] == UserRole.OPERATOR.value
        assert body["user"]["is_active"] is True
        assert "password_hash" not in body["user"]
        assert "access_token" not in body
        assert body["csrf_token"]
        assert body["expires_at"]

        set_cookies = resp.headers.get_list("set-cookie")
        auth_cookie = _find_set_cookie(set_cookies, settings.auth_cookie_name)
        assert "httponly" in auth_cookie.lower()
        assert "samesite=lax" in auth_cookie.lower()
        assert "path=/api/v1" in auth_cookie.lower()
        assert "secure" not in auth_cookie.lower()

        csrf_cookie = _find_set_cookie(set_cookies, settings.csrf_cookie_name)
        assert "httponly" not in csrf_cookie.lower()
        assert "samesite=lax" in csrf_cookie.lower()

        db_user = (
            await db_session.execute(select(User).where(User.email == "new.operator@example.com"))
        ).scalar_one()
        assert db_user.password_hash.startswith("$argon2id$")
        assert db_user.password_hash != "very-strong-password-123"

        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["user"]["id"] == str(db_user.id)
        assert me_resp.json()["csrf_token"] == body["csrf_token"]


async def test_register_rejects_duplicate_email_role_override_and_short_password(
    db_engine,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database)
    async with _bind_client(db_engine, settings) as client:
        role_override = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "attacker@example.com",
                "full_name": "Role Spoofer",
                "password": "very-strong-password-123",
                "role": "admin",
            },
        )
        assert role_override.status_code == 422

        short_pw = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "short@example.com",
                "full_name": "Short Password",
                "password": "short",
            },
        )
        assert short_pw.status_code == 422

        first = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "dup@example.com",
                "full_name": "First User",
                "password": "very-strong-password-123",
            },
        )
        assert first.status_code == 201

        duplicate = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "DUP@example.com",
                "full_name": "Second User",
                "password": "another-strong-password-456",
            },
        )
        assert duplicate.status_code == 409


async def test_login_generic_errors_for_bad_credentials_and_inactive_user(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    active_user = User(
        id=uuid.uuid4(),
        email="active@example.com",
        full_name="Active User",
        password_hash=hash_password("correct-password-123"),
        role=UserRole.OPERATOR.value,
        is_active=True,
    )
    inactive_user = User(
        id=uuid.uuid4(),
        email="inactive@example.com",
        full_name="Inactive User",
        password_hash=hash_password("correct-password-123"),
        role=UserRole.OPERATOR.value,
        is_active=False,
    )
    db_session.add_all([active_user, inactive_user])
    await db_session.commit()

    settings = _make_settings(migrated_database)
    async with _bind_client(db_engine, settings) as client:
        unknown_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "missing@example.com", "password": "correct-password-123"},
        )
        wrong_pw_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "active@example.com", "password": "wrong-password-123"},
        )
        inactive_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "inactive@example.com", "password": "correct-password-123"},
        )
        assert (
            unknown_resp.status_code
            == wrong_pw_resp.status_code
            == inactive_resp.status_code
            == 401
        )
        assert (
            unknown_resp.json()["error"]["message"]
            == wrong_pw_resp.json()["error"]["message"]
            == inactive_resp.json()["error"]["message"]
            == "Invalid email or password."
        )

        ok_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "active@example.com", "password": "correct-password-123"},
        )
        assert ok_resp.status_code == 200
        assert "access_token" not in ok_resp.json()
        assert ok_resp.json()["user"]["email"] == "active@example.com"


async def test_production_and_cross_site_cookie_flags(
    db_engine,
    migrated_database: str,
) -> None:
    prod_settings = _make_settings(
        migrated_database,
        app_env="production",
        cors_origins=["https://dashboard.otherdomain.example"],
        samesite="none",
        cookie_secure=True,
    )
    async with _bind_client(
        db_engine, prod_settings, base_url="https://api.aerofleet.example"
    ) as client:
        resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "prod-op@example.com",
                "full_name": "Prod Operator",
                "password": "prod-strong-password-123",
            },
            headers={"Origin": "https://dashboard.otherdomain.example"},
        )
        assert resp.status_code == 201
        auth_cookie = _find_set_cookie(
            resp.headers.get_list("set-cookie"), prod_settings.auth_cookie_name
        )
        assert "httponly" in auth_cookie.lower()
        assert "secure" in auth_cookie.lower()
        assert "samesite=none" in auth_cookie.lower()

        csrf_token = resp.json()["csrf_token"]
        create_resp = await client.post(
            "/api/v1/drones",
            json={"name": "CrossSite-01", "serial_number": "SN-CS-01"},
            headers={
                "Origin": "https://dashboard.otherdomain.example",
                "X-CSRF-Token": csrf_token,
            },
        )
        assert create_resp.status_code == 201


async def test_csrf_and_origin_enforcement_on_state_changing_endpoints(
    db_engine,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database)
    async with _bind_client(db_engine, settings) as client:
        # Disallowed Origin / null Origin / Referer on register and login.
        evil_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "blocked@example.com",
                "full_name": "Blocked",
                "password": "very-strong-password-123",
            },
            headers={"Origin": _EVIL_ORIGIN},
        )
        assert evil_reg.status_code == 403
        assert evil_reg.json()["error"]["code"] == "csrf_origin_denied"

        null_origin = await client.post(
            "/api/v1/auth/login",
            json={"email": "x@example.com", "password": "very-strong-password-123"},
            headers={"Origin": "null"},
        )
        assert null_origin.status_code == 403
        assert null_origin.json()["error"]["code"] == "csrf_origin_denied"

        evil_referer = await client.post(
            "/api/v1/auth/login",
            json={"email": "x@example.com", "password": "very-strong-password-123"},
            headers={"Referer": "https://evil.example.com/attack.html"},
        )
        assert evil_referer.status_code == 403
        assert evil_referer.json()["error"]["code"] == "csrf_origin_denied"

        # Register legitimately from allowed origin.
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "csrf-op@example.com",
                "full_name": "CSRF Operator",
                "password": "very-strong-password-123",
            },
            headers={"Origin": _ALLOWED_ORIGIN},
        )
        assert reg.status_code == 201
        csrf_token = reg.json()["csrf_token"]

        # Mutation without CSRF header fails.
        no_csrf = await client.post(
            "/api/v1/drones",
            json={"name": "No-CSRF", "serial_number": "SN-NO-CSRF"},
            headers={"Origin": _ALLOWED_ORIGIN},
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "csrf_token_invalid"

        # Mutation with forged CSRF header fails.
        bad_csrf = await client.post(
            "/api/v1/drones",
            json={"name": "Bad-CSRF", "serial_number": "SN-BAD-CSRF"},
            headers={"Origin": _ALLOWED_ORIGIN, "X-CSRF-Token": "forged-value"},
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["error"]["code"] == "csrf_token_invalid"

        # Mutation with raw Latin-1 non-ASCII CSRF header byte must return 403, never HTTP 500.
        non_ascii_csrf = await client.post(
            "/api/v1/drones",
            json={"name": "NonAscii-CSRF", "serial_number": "SN-NONASCII-CSRF"},
            headers=[(b"origin", _ALLOWED_ORIGIN.encode("ascii")), (b"x-csrf-token", b"\xe9")],
        )
        assert non_ascii_csrf.status_code == 403
        assert non_ascii_csrf.json()["error"]["code"] == "csrf_token_invalid"

        # Mutation with valid CSRF header but evil Origin fails.
        evil_origin_mut = await client.post(
            "/api/v1/drones",
            json={"name": "Evil-Origin", "serial_number": "SN-EVIL-ORIG"},
            headers={"Origin": _EVIL_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert evil_origin_mut.status_code == 403
        assert evil_origin_mut.json()["error"]["code"] == "csrf_origin_denied"

        # Logout with valid session requires valid CSRF token and allowed Origin.
        bad_logout = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": _ALLOWED_ORIGIN},
        )
        assert bad_logout.status_code == 403
        assert bad_logout.json()["error"]["code"] == "csrf_token_invalid"

        # Session remains active after rejected logout.
        assert (await client.get("/api/v1/auth/me")).status_code == 200

        # Valid logout clears cookies and subsequent /auth/me returns 401.
        ok_logout = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": _ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert ok_logout.status_code == 204
        assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_logout_allows_clearing_expired_cookie(
    db_engine,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database)
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    async with _bind_client(db_engine, settings) as client:
        client.cookies.set(settings.auth_cookie_name, expired, path=settings.auth_cookie_path)
        resp = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": _ALLOWED_ORIGIN},
        )
        assert resp.status_code == 204


async def test_get_me_csrf_cookie_max_age_does_not_exceed_jwt_lifetime(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    user = User(
        id=uuid.uuid4(),
        email="ttl-check@example.com",
        full_name="TTL User",
        password_hash=hash_password("ttl-strong-password-123"),
        role=UserRole.OPERATOR.value,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()

    settings = _make_settings(migrated_database)
    now = datetime.now(UTC)
    short_lived_token = jwt.encode(
        {
            "sub": str(user.id),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=120)).timestamp()),
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm="HS256",
    )

    async with _bind_client(db_engine, settings) as client:
        client.cookies.set(
            settings.auth_cookie_name, short_lived_token, path=settings.auth_cookie_path
        )
        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        csrf_cookie = _find_set_cookie(
            me_resp.headers.get_list("set-cookie"), settings.csrf_cookie_name
        )
        match = re.search(r"max-age=(\d+)", csrf_cookie, flags=re.IGNORECASE)
        assert match is not None
        max_age = int(match.group(1))
        assert 0 < max_age <= 120


async def test_drone_api_key_ingestion_unaffected_and_cross_user_isolation(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    settings = _make_settings(migrated_database)
    async with (
        _bind_client(db_engine, settings) as client_a,
        _bind_client(db_engine, settings) as client_b,
        _bind_client(db_engine, settings) as drone_client,
    ):
        reg_a = await client_a.post(
            "/api/v1/auth/register",
            json={
                "email": "alpha-owner@example.com",
                "full_name": "Alpha Owner",
                "password": "alpha-strong-password-123",
            },
        )
        reg_b = await client_b.post(
            "/api/v1/auth/register",
            json={
                "email": "bravo-owner@example.com",
                "full_name": "Bravo Owner",
                "password": "bravo-strong-password-123",
            },
        )
        csrf_a = reg_a.json()["csrf_token"]
        csrf_b = reg_b.json()["csrf_token"]

        created = await client_a.post(
            "/api/v1/drones",
            json={"name": "Alpha-Isolated", "serial_number": "SN-ISO-AUTH-1"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert created.status_code == 201
        drone = created.json()

        payload = {
            "recorded_at": datetime.now(UTC).isoformat(),
            "latitude": 12.9716,
            "longitude": 77.5946,
            "altitude_m": 45.0,
            "battery_pct": 88.0,
        }

        # Drone client with NO JWT cookie, NO CSRF token, NO Origin succeeds via X-Drone-API-Key.
        ingest_ok = await drone_client.post(
            f"/api/v1/drones/{drone['id']}/telemetry",
            json=payload,
            headers={"X-Drone-API-Key": drone["api_key"]},
        )
        assert ingest_ok.status_code == 201

        # Owner JWT cookie + CSRF alone MUST NOT satisfy telemetry ingestion auth.
        jwt_only = await client_a.post(
            f"/api/v1/drones/{drone['id']}/telemetry",
            json=payload,
            headers={"X-CSRF-Token": csrf_a},
        )
        assert jwt_only.status_code == 401

        # Seed alert owned by Alpha and verify Bravo is completely isolated.
        alert = Alert(
            drone_id=uuid.UUID(drone["id"]),
            alert_type="low_battery",
            severity=AlertSeverity.WARNING.value,
            message="Alpha battery alert",
        )
        db_session.add(alert)
        await db_session.commit()
        await db_session.refresh(alert)

        assert (await client_b.get(f"/api/v1/drones/{drone['id']}")).status_code == 404
        assert (
            await client_b.patch(
                f"/api/v1/drones/{drone['id']}",
                json={"model": "Hijack"},
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 404
        assert (
            await client_b.delete(
                f"/api/v1/drones/{drone['id']}",
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 404
        assert (
            await client_b.get(f"/api/v1/drones/{drone['id']}/telemetry/latest")
        ).status_code == 404
        assert (await client_b.get("/api/v1/alerts", params={"drone_id": drone["id"]})).json()[
            "total"
        ] == 0
        assert (
            await client_b.patch(
                f"/api/v1/alerts/{alert.id}/acknowledge",
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 404
