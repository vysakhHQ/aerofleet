"""Integration tests for development operator role and active-state authorization."""

import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models.user import User, UserRole


async def _create_client_for_user(
    db_engine,
    migrated_database: str,
    email: str,
) -> tuple[AsyncClient, Settings]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        api_key_pepper="role-auth-test-pepper-minimum-32-chars-123456",
        enable_dev_operator_context=True,
        dev_operator_email=email,
    )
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
    return AsyncClient(transport=transport, base_url="http://testserver"), settings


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
    await _seed_user(db_session, email=email, role=role, is_active=True)

    client, _ = await _create_client_for_user(db_engine, migrated_database, email)
    async with client:
        resp = await client.get("/api/v1/drones")
        assert resp.status_code == 200
        assert resp.json()["total"] == 0


async def test_active_viewer_is_rejected_with_403(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
) -> None:
    email = "active-viewer@example.com"
    await _seed_user(db_session, email=email, role=UserRole.VIEWER, is_active=True)

    client, _ = await _create_client_for_user(db_engine, migrated_database, email)
    async with client:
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
async def test_inactive_users_are_rejected_with_401(
    db_engine,
    db_session: AsyncSession,
    migrated_database: str,
    role: UserRole,
) -> None:
    email = f"inactive-{role.value}@example.com"
    await _seed_user(db_session, email=email, role=role, is_active=False)

    client, _ = await _create_client_for_user(db_engine, migrated_database, email)
    async with client:
        resp = await client.get("/api/v1/drones")
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "authentication_failed"
