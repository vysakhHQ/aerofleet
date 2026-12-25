"""Pytest configuration and shared fixtures for unit and PostgreSQL integration tests."""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_db_session
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, derive_csrf_token, hash_password
from app.main import create_app
from app.models.user import User, UserRole

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_PEPPER = "test-only-pepper-value-minimum-32-chars-123456"
TEST_JWT_SECRET = "test-only-jwt-secret-minimum-32-chars-abcdef"

# Ensure unit tests can import app modules cleanly even without a local .env file.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://aerofleet:placeholder@localhost:5432/aerofleet_test",
)
os.environ.setdefault("API_KEY_PEPPER", TEST_PEPPER)
os.environ.setdefault("JWT_SECRET_KEY", TEST_JWT_SECRET)


def get_test_database_url() -> str | None:
    """Return configured PostgreSQL test database URL, if provided."""
    url = os.environ.get("TEST_DATABASE_URL")
    return url if url else None


@pytest.fixture(scope="session")
def pg_database_url() -> str:
    """Provide the real PostgreSQL TEST_DATABASE_URL or fail loudly."""
    url = get_test_database_url()
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; PostgreSQL integration tests skipped.")
    return url


@pytest.fixture(scope="session")
def alembic_config(pg_database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", pg_database_url)
    return cfg


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> str:
    """Ensure schema is migrated to head once for the integration test session."""
    command.upgrade(alembic_config, "head")
    return alembic_config.get_main_option("sqlalchemy.url") or ""


@pytest.fixture
async def db_engine(migrated_database: str):
    """Create a per-test NullPool async engine to avoid cross-loop asyncpg issues."""
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    try:
        yield engine
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE alerts, telemetry, drones, users RESTART IDENTITY CASCADE")
            )
        await engine.dispose()


@pytest.fixture
async def db_session(db_engine) -> AsyncIterator[AsyncSession]:
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        yield session


@pytest.fixture
def test_settings(migrated_database: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=migrated_database,
        test_database_url=migrated_database,
        api_key_pepper=TEST_PEPPER,
        jwt_secret_key=TEST_JWT_SECRET,
    )


@pytest.fixture
async def operator_a(db_session: AsyncSession) -> User:
    user = User(
        id=uuid.uuid4(),
        email="operator-a@example.com",
        full_name="Operator Alpha",
        password_hash=hash_password("strong-test-password-alpha"),
        role=UserRole.OPERATOR.value,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def operator_b(db_session: AsyncSession) -> User:
    user = User(
        id=uuid.uuid4(),
        email="operator-b@example.com",
        full_name="Operator Bravo",
        password_hash=hash_password("strong-test-password-bravo"),
        role=UserRole.OPERATOR.value,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


def mint_session_credentials(user_id: uuid.UUID, settings: Settings) -> tuple[str, str]:
    """Mint a real signed JWT and HMAC-bound CSRF token for integration test clients."""
    secret = settings.jwt_secret_key.get_secret_value()
    token, _ = create_access_token(
        subject=user_id,
        secret_key=secret,
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=settings.jwt_access_token_expire_minutes),
    )
    csrf_token = derive_csrf_token(token, secret)
    return token, csrf_token


@pytest.fixture
async def api_client(
    db_engine,
    test_settings: Settings,
    operator_a: User,
) -> AsyncIterator[AsyncClient]:
    """Async HTTPX client authenticated as operator_a via HttpOnly JWT cookie and CSRF header."""
    app = create_app(test_settings)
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
    app.dependency_overrides[get_settings] = lambda: test_settings

    token, csrf_token = mint_session_credentials(operator_a.id, test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        client.cookies.set(
            test_settings.auth_cookie_name,
            token,
            path=test_settings.auth_cookie_path,
        )
        client.headers["X-CSRF-Token"] = csrf_token
        yield client
