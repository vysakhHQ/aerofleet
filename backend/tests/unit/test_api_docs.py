"""Unit tests verifying API documentation visibility by environment."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

VALID_DB = "postgresql+asyncpg://aerofleet:strong-unit-test-pw-123@localhost:5432/aerofleet"
VALID_PEPPER = "a-very-strong-random-pepper-value-with-32-plus-chars"
VALID_JWT_SECRET = "a-different-strong-jwt-secret-with-32-plus-chars"


def _build_settings(app_env: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env=app_env,
        database_url=VALID_DB,
        api_key_pepper=VALID_PEPPER,
        jwt_secret_key=VALID_JWT_SECRET,
        enable_offline_detector=False,
    )


@pytest.mark.parametrize("env", ["production", "staging"])
async def test_api_docs_disabled_in_production_and_staging(env: str) -> None:
    app = create_app(_build_settings(env))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            resp = await client.get(path)
            assert resp.status_code == 404, f"{path} should be disabled in {env}"
        health = await client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"


@pytest.mark.parametrize("env", ["development", "test"])
async def test_api_docs_enabled_in_development_and_test(env: str) -> None:
    app = create_app(_build_settings(env))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            resp = await client.get(path)
            assert resp.status_code == 200, f"{path} should be enabled in {env}"
        health = await client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
