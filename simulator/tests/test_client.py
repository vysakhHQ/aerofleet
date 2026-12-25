"""Unit tests for TelemetryClient headers, retries, fail-fast errors, and log redaction."""

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from aerofleet_sim.client import TelemetryClient
from aerofleet_sim.logging_utils import SecretRedactionFilter
from aerofleet_sim.models import DroneConfig, DroneStats, MissionPattern, TelemetryPayload

_TEST_KEY = "af_0123456789ab_" + "Z" * 43


def _drone() -> DroneConfig:
    return DroneConfig(
        index=1,
        name="Atlas-01",
        drone_id=uuid.UUID(int=1),
        api_key=SecretStr(_TEST_KEY),
        mission=MissionPattern.ORBIT,
    )


def _payload() -> TelemetryPayload:
    return TelemetryPayload(
        recorded_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
        latitude=12.9716,
        longitude=77.5946,
        altitude_m=60.0,
        heading_deg=90.0,
        ground_speed_mps=8.5,
        vertical_speed_mps=0.0,
        battery_pct=88.0,
        battery_voltage_v=24.5,
        flight_mode="AUTO_MISSION",
        armed=True,
        gps_satellites=15,
        gps_fix_type="RTK_FIXED",
        signal_strength_dbm=-55,
    )


async def test_client_sends_exact_path_header_and_payload() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(201, json={"id": 1})

    drone = _drone()
    stop_event = asyncio.Event()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=2,
            retry_base_delay_seconds=0.05,
            retry_max_delay_seconds=0.1,
        )
        outcome = await client.send(drone, _payload(), stop_event=stop_event)

    assert outcome.succeeded is True
    assert outcome.status_code == 201
    assert outcome.attempts == 1
    assert outcome.retries == 0

    req = captured[0]
    assert req.method == "POST"
    assert str(req.url) == f"http://api.local/api/v1/drones/{drone.drone_id}/telemetry"
    assert req.headers["X-Drone-API-Key"] == _TEST_KEY
    body = json.loads(req.content)
    assert "drone_id" not in body
    assert "received_at" not in body
    assert body["recorded_at"] == "2026-12-25T12:00:00Z"


async def test_client_retries_transient_errors_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("timed out")
        if calls == 2:
            return httpx.Response(503)
        return httpx.Response(201)

    stop_event = asyncio.Event()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=3,
            retry_base_delay_seconds=0.01,
            retry_max_delay_seconds=0.05,
            seed=1,
        )
        outcome = await client.send(_drone(), _payload(), stop_event=stop_event)

    assert calls == 3
    assert outcome.succeeded is True
    assert outcome.attempts == 3
    assert outcome.retries == 2


async def test_client_stops_after_max_retries_on_500() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    stop_event = asyncio.Event()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=2,
            retry_base_delay_seconds=0.01,
            retry_max_delay_seconds=0.02,
            seed=1,
        )
        outcome = await client.send(_drone(), _payload(), stop_event=stop_event)

    assert calls == 3
    assert outcome.succeeded is False
    assert outcome.retryable_failure is True
    assert outcome.status_code == 500
    assert outcome.retries == 2


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
async def test_client_fails_fast_without_retry_on_client_errors(status_code: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code)

    stop_event = asyncio.Event()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=3,
            retry_base_delay_seconds=0.05,
            retry_max_delay_seconds=0.1,
        )
        outcome = await client.send(_drone(), _payload(), stop_event=stop_event)

    assert calls == 1
    assert outcome.succeeded is False
    assert outcome.retryable_failure is False
    assert outcome.status_code == status_code
    assert outcome.retries == 0


async def test_client_aborts_backoff_promptly_on_shutdown() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    stop_event = asyncio.Event()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=3,
            retry_base_delay_seconds=10.0,
            retry_max_delay_seconds=10.0,
        )
        task = asyncio.create_task(client.send(_drone(), _payload(), stop_event=stop_event))
        await asyncio.sleep(0.05)
        stop_event.set()
        outcome = await asyncio.wait_for(task, timeout=1.0)

    assert outcome.succeeded is False
    assert outcome.error_message == "cancelled_during_backoff"
    assert outcome.cancelled is True
    assert outcome.retries == 0
    assert outcome.retryable_failure is False
    assert outcome.attempts == 1


async def test_client_cancellation_during_backoff_preserves_stats_counters() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    drone = _drone()
    stats = DroneStats(name=drone.name, drone_id=drone.drone_id)
    stop_event = asyncio.Event()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = TelemetryClient(
            http_client,
            api_base_url="http://api.local",
            api_v1_prefix="/api/v1",
            max_retries=3,
            retry_base_delay_seconds=5.0,
            retry_max_delay_seconds=5.0,
        )
        task = asyncio.create_task(client.send(drone, _payload(), stop_event=stop_event))
        await asyncio.sleep(0.05)
        stop_event.set()
        outcome = await asyncio.wait_for(task, timeout=1.0)

    stats.record(outcome)
    assert calls == 1
    assert outcome.cancelled is True
    assert outcome.attempts == 1
    assert outcome.retries == 0
    assert outcome.retryable_failure is False
    assert stats.attempted == 1
    assert stats.succeeded == 0
    assert stats.retried == 0
    assert stats.failed_retryable == 0
    assert stats.failed_non_retryable == 0


def test_secret_redaction_filter_masks_api_keys() -> None:
    custom_secret = "non-standard-secret-token-xyz"
    filt = SecretRedactionFilter(extra_secrets=[custom_secret])
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Header failed with %s and %s",
        args=(_TEST_KEY, custom_secret),
        exc_info=None,
    )
    assert filt.filter(record) is True
    rendered = record.getMessage()
    assert _TEST_KEY not in rendered
    assert custom_secret not in rendered
    assert "af_[REDACTED]" in rendered
    assert "[REDACTED]" in rendered
