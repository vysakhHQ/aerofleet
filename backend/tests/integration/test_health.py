"""Integration tests for health and readiness probes."""

from httpx import AsyncClient


async def test_liveness_and_request_id(api_client: AsyncClient) -> None:
    resp = await api_client.get("/api/v1/health", headers={"X-Request-ID": "req-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] == "req-123"
    body = resp.json()
    assert body["status"] == "ok"
    assert body["environment"] == "test"


async def test_readiness_connects_to_postgres(api_client: AsyncClient) -> None:
    resp = await api_client.get("/api/v1/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "connected"}
