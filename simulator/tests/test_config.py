"""Unit tests for five-drone simulator configuration validation."""

import uuid

import pytest
from pydantic import ValidationError

from aerofleet_sim.config import SimulatorSettings


def _valid_kwargs(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "_env_file": None,
        "sim_api_base_url": "http://127.0.0.1:8000/",
        "sim_api_v1_prefix": "/api/v1/",
    }
    for idx in range(1, 6):
        data[f"sim_drone_{idx}_id"] = str(uuid.UUID(int=idx))
        data[f"sim_drone_{idx}_api_key"] = f"af_{idx:012x}_{'A' * 43}"
    data.update(overrides)
    return data


def test_valid_five_drone_configuration() -> None:
    cfg = SimulatorSettings(**_valid_kwargs())
    assert cfg.sim_api_base_url == "http://127.0.0.1:8000"
    assert cfg.sim_api_v1_prefix == "/api/v1"

    drones = cfg.build_drone_configs()
    assert len(drones) == 5
    assert len({d.drone_id for d in drones}) == 5
    assert len({d.mission for d in drones}) == 5
    for drone in drones:
        assert drone.api_key.get_secret_value() not in repr(drone)
        assert drone.api_key.get_secret_value() not in repr(cfg)


def test_missing_drone_rejected() -> None:
    kwargs = _valid_kwargs()
    del kwargs["sim_drone_5_id"]
    with pytest.raises(ValidationError):
        SimulatorSettings(**kwargs)

    kwargs_key = _valid_kwargs()
    del kwargs_key["sim_drone_3_api_key"]
    with pytest.raises(ValidationError):
        SimulatorSettings(**kwargs_key)


def test_duplicate_drone_ids_rejected() -> None:
    with pytest.raises(ValidationError, match="unique"):
        SimulatorSettings(**_valid_kwargs(sim_drone_2_id=str(uuid.UUID(int=1))))


def test_duplicate_api_keys_rejected() -> None:
    dup_key = f"af_{1:012x}_{'A' * 43}"
    with pytest.raises(ValidationError, match="unique"):
        SimulatorSettings(**_valid_kwargs(sim_drone_4_api_key=dup_key))


@pytest.mark.parametrize(
    "bad_key",
    ["", "   ", "CHANGE_ME_DRONE_1_API_KEY", "change_me_placeholder"],
)
def test_empty_or_placeholder_api_key_rejected(bad_key: str) -> None:
    with pytest.raises(ValidationError):
        SimulatorSettings(**_valid_kwargs(sim_drone_1_api_key=bad_key))


@pytest.mark.parametrize(
    "overrides",
    [
        {"sim_api_base_url": "ftp://127.0.0.1:8000"},
        {"sim_api_v1_prefix": "api/v1"},
        {"sim_interval_seconds": 0.01},
        {"sim_request_timeout_seconds": 0.1},
        {"sim_retry_base_delay_seconds": 5.0, "sim_retry_max_delay_seconds": 2.0},
        {"sim_home_lat": 95.0},
        {"sim_home_lon": -181.0},
        {"sim_max_radius_m": 10.0},
    ],
)
def test_invalid_runtime_parameters_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SimulatorSettings(**_valid_kwargs(**overrides))
