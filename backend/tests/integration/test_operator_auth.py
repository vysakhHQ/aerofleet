"""Integration tests for JWT cookie role, active-state, and token rejection rules."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, derive_csrf_token, hash_password
from app.main import create_app
from app.models.user import User, UserRole

_TEST_PEPPER = "role-auth-test-pepper-minimum-32-chars-123456"
_TEST_JWT_SECRET = "role-auth-test-jwt-secret-minimum-32-chars-789"


def _make_settings(migrated_database: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        api_key_pepper=_TEST_PEPPER,
        jwt_secret_key=_TEST_JWT_SECRET,
    )


def _bind_client(db_engine, settings: Settings) -> AsyncClient:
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
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://testserver")


def _attach_session(client: AsyncClient, settings: Settings, token: str) -> None:
    client.cookies.set(settings.auth_cookie_name, token, path=settings.auth_cookie_path)
    client.headers["X-CSRF-Token"] = derive_csrf_token(
        token, settings.jwt_secret_key.get_secret_value()
    )


async def _seed_user(
    db_session: AsyncSession,
    *,
    email: str,
    role: UserRole,
    is_active: bool,
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        full_name=f"Test {role.value}",
        password_hash=hash_password("strong-role-test-password"),
        role=role.value,
        is_active=is_active,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.mark.parametrize("role", [UserRole.OPERATOR, UserRole.ADMIN])
async def test_active_authorized_roles_are_accepted(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
    role: UserRole,
) -> None:
    email = f"active-{role.value}@example.com"
    user = await _seed_user(db_session, email=email, role=role, is_active=True)
    settings = _make_settings(migrated_database)
    token, _ = create_access_token(
        subject=user.id,
        secret_key=settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=30),
    )

    async with _bind_client(db_engine, settings) as client:
        _attach_session(client, settings, token)
        resp = await client.get("/api/v1/drones")
        assert resp.status_code == 200
        assert resp.json()["total"] == 0


async def test_active_viewer_can_read_me_but_rejected_on_operator_routes(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    user = await _seed_user(
        db_session,
        email="active-viewer@example.com",
        role=UserRole.VIEWER,
        is_active=True,
    )
    settings = _make_settings(migrated_database)
    token, _ = create_access_token(
        subject=user.id,
        secret_key=settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=30),
    )

    async with _bind_client(db_engine, settings) as client:
        _attach_session(client, settings, token)

        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["user"]["role"] == "viewer"

        list_resp = await client.get("/api/v1/drones")
        assert list_resp.status_code == 403
        assert list_resp.json()["error"]["code"] == "forbidden"

        create_resp = await client.post(
            "/api/v1/drones",
            json={"name": "Viewer-Denied", "serial_number": "SN-VIEWER-1"},
        )
        assert create_resp.status_code == 403

        alerts_resp = await client.get("/api/v1/alerts")
        assert alerts_resp.status_code == 403


@pytest.mark.parametrize("role", [UserRole.OPERATOR, UserRole.ADMIN, UserRole.VIEWER])
async def test_inactive_users_with_valid_jwt_are_rejected_with_401(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
    role: UserRole,
) -> None:
    user = await _seed_user(
        db_session,
        email=f"inactive-{role.value}@example.com",
        role=role,
        is_active=False,
    )
    settings = _make_settings(migrated_database)
    token, _ = create_access_token(
        subject=user.id,
        secret_key=settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=30),
    )

    async with _bind_client(db_engine, settings) as client:
        _attach_session(client, settings, token)
        assert (await client.get("/api/v1/drones")).status_code == 401
        assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_invalid_expired_bearer_and_query_tokens_are_rejected(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    user = await _seed_user(
        db_session,
        email="valid-token-user@example.com",
        role=UserRole.OPERATOR,
        is_active=True,
    )
    settings = _make_settings(migrated_database)
    secret = settings.jwt_secret_key.get_secret_value()
    valid_token, _ = create_access_token(
        subject=user.id,
        secret_key=secret,
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=30),
    )
    now = datetime.now(UTC)
    expired_token = jwt.encode(
        {
            "sub": str(user.id),
            "iat": int((now - timedelta(minutes=10)).timestamp()),
            "exp": int((now - timedelta(seconds=5)).timestamp()),
        },
        secret,
        algorithm="HS256",
    )
    tampered_token = valid_token[:-1] + ("A" if valid_token[-1] != "A" else "B")

    async with _bind_client(db_engine, settings) as client:
        assert (await client.get("/api/v1/drones")).status_code == 401

        # Bearer headers and URL query-string tokens must never be accepted.
        assert (
            await client.get(
                "/api/v1/drones",
                headers={"Authorization": f"Bearer {valid_token}"},
            )
        ).status_code == 401
        assert (await client.get(f"/api/v1/drones?token={valid_token}")).status_code == 401

        client.cookies.set(settings.auth_cookie_name, expired_token, path=settings.auth_cookie_path)
        assert (await client.get("/api/v1/drones")).status_code == 401
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        client.cookies.set(
            settings.auth_cookie_name, tampered_token, path=settings.auth_cookie_path
        )
        assert (await client.get("/api/v1/drones")).status_code == 401


async def test_legacy_dev_operator_env_vars_never_act_as_fallback(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_user(
        db_session,
        email="legacy-dev@example.com",
        role=UserRole.OPERATOR,
        is_active=True,
    )
    monkeypatch.setenv("ENABLE_DEV_OPERATOR_CONTEXT", "true")
    monkeypatch.setenv("DEV_OPERATOR_EMAIL", "legacy-dev@example.com")
    settings = _make_settings(migrated_database)

    async with _bind_client(db_engine, settings) as client:
        assert (await client.get("/api/v1/drones")).status_code == 401
        client.cookies.set(
            settings.auth_cookie_name,
            "not-a-valid-jwt",
            path=settings.auth_cookie_path,
        )
        assert (await client.get("/api/v1/drones")).status_code == 401
