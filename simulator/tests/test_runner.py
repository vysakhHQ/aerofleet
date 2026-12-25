"""Integration-style runner tests using MockTransport for all five concurrent drones."""

import asyncio
import uuid
from collections import Counter

import httpx

from aerofleet_sim.config import SimulatorSettings
from aerofleet_sim.runner import FleetSimulator


def _settings(**overrides: object) -> SimulatorSettings:
    data: dict[str, object] = {
        "_env_file": None,
        "sim_api_base_url": "http://api.local",
        "sim_api_v1_prefix": "/api/v1",
        "sim_interval_seconds": 0.1,
        "sim_duration_seconds": 0.35,
        "sim_max_retries": 1,
        "sim_retry_base_delay_seconds": 0.05,
        "sim_retry_max_delay_seconds": 0.1,
        "sim_random_seed": 42,
    }
    for idx in range(1, 6):
        data[f"sim_drone_{idx}_id"] = str(uuid.UUID(int=idx))
        data[f"sim_drone_{idx}_api_key"] = f"af_{idx:012x}_{'K' * 43}"
    data.update(overrides)
    return SimulatorSettings(**data)


async def test_runner_runs_five_drones_concurrently_until_duration() -> None:
    seen_ids: Counter[str] = Counter()
    seen_keys: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")
        seen_ids[parts[4]] += 1
        seen_keys.add(request.headers["X-Drone-API-Key"])
        return httpx.Response(201, json={"id": 1})

    sim = FleetSimulator(_settings(), transport=httpx.MockTransport(handler))
    stats = await sim.run()

    assert len(stats) == 5
    assert len(seen_ids) == 5
    assert len(seen_keys) == 5
    for s in stats:
        assert s.succeeded >= 2
        assert s.failed_retryable == 0
        assert s.failed_non_retryable == 0


async def test_runner_isolates_single_drone_auth_failure() -> None:
    failing_id = str(uuid.UUID(int=3))

    def handler(request: httpx.Request) -> httpx.Response:
        drone_id = request.url.path.split("/")[4]
        if drone_id == failing_id:
            return httpx.Response(401)
        return httpx.Response(201, json={"id": 1})

    sim = FleetSimulator(_settings(), transport=httpx.MockTransport(handler))
    stats = await sim.run()

    by_id = {str(s.drone_id): s for s in stats}
    assert by_id[failing_id].succeeded == 0
    assert by_id[failing_id].failed_non_retryable >= 2
    assert by_id[failing_id].retried == 0

    for idx in (1, 2, 4, 5):
        s = by_id[str(uuid.UUID(int=idx))]
        assert s.succeeded >= 2
        assert s.failed_non_retryable == 0


async def test_runner_honors_external_stop_event() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"id": 1})

    stop_event = asyncio.Event()
    sim = FleetSimulator(
        _settings(sim_duration_seconds=0.0, sim_interval_seconds=0.1),
        transport=httpx.MockTransport(handler),
    )
    task = asyncio.create_task(sim.run(stop_event=stop_event))
    await asyncio.sleep(0.18)
    stop_event.set()
    stats = await asyncio.wait_for(task, timeout=2.0)

    assert len(stats) == 5
    assert all(s.succeeded >= 1 for s in stats)
