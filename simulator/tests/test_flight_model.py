"""Unit tests for bounded flight simulation, telemetry fields, and lifecycle."""

import math
import uuid
from datetime import UTC, datetime

from pydantic import SecretStr

from aerofleet_sim.flight_model import DroneFlightSimulator
from aerofleet_sim.models import DroneConfig, MissionPattern

_EXPECTED_PAYLOAD_KEYS = {
    "recorded_at",
    "latitude",
    "longitude",
    "altitude_m",
    "heading_deg",
    "ground_speed_mps",
    "vertical_speed_mps",
    "battery_pct",
    "battery_voltage_v",
    "flight_mode",
    "armed",
    "gps_satellites",
    "gps_fix_type",
    "signal_strength_dbm",
}


def _approx_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_r = 6_371_000.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2.0))
    return earth_r * math.hypot(d_lat, d_lon)


def test_all_five_missions_stay_within_bounds_and_match_backend_keys() -> None:
    home_lat, home_lon, max_radius_m = 12.9716, 77.5946, 600.0
    missions = tuple(MissionPattern)

    for idx, mission in enumerate(missions, start=1):
        drone = DroneConfig(
            index=idx,
            name=f"Atlas-0{idx}",
            drone_id=uuid.UUID(int=idx),
            api_key=SecretStr(f"af_{idx:012x}_{'B' * 43}"),
            mission=mission,
        )
        sim = DroneFlightSimulator(
            drone,
            home_lat=home_lat,
            home_lon=home_lon,
            max_radius_m=max_radius_m,
            seed=100 + idx,
        )

        positions: set[tuple[float, float]] = set()
        altitudes: set[float] = set()
        batteries: list[float] = []
        modes: set[str] = set()

        for _ in range(120):
            sample = sim.step(1.0)
            api_dict = sample.to_api_dict()
            assert set(api_dict.keys()) == _EXPECTED_PAYLOAD_KEYS
            assert "drone_id" not in api_dict
            assert "received_at" not in api_dict
            assert api_dict["recorded_at"].endswith("Z")

            assert -90.0 <= sample.latitude <= 90.0
            assert -180.0 <= sample.longitude <= 180.0
            assert 0.0 <= sample.altitude_m <= 150.0
            assert 0.0 <= sample.heading_deg < 360.0
            assert sample.ground_speed_mps >= 0.0
            assert 10.0 <= sample.battery_pct <= 100.0
            assert 19.0 <= sample.battery_voltage_v <= 26.0
            assert 10 <= sample.gps_satellites <= 18
            assert -150 <= sample.signal_strength_dbm <= 0

            dist = _approx_distance_m(home_lat, home_lon, sample.latitude, sample.longitude)
            assert dist <= max_radius_m + 2.0  # tiny allowance for rounding

            positions.add((sample.latitude, sample.longitude))
            altitudes.add(sample.altitude_m)
            batteries.append(sample.battery_pct)
            modes.add(sample.flight_mode)

        assert len(positions) > 10
        assert len(altitudes) > 5
        assert batteries[-1] < batteries[0]
        assert "TAKEOFF" in modes


def test_battery_cycle_transitions_through_rtl_land_recharge_and_relaunch() -> None:
    drone = DroneConfig(
        index=1,
        name="Atlas-01",
        drone_id=uuid.UUID(int=1),
        api_key=SecretStr("af_000000000001_" + "C" * 43),
        mission=MissionPattern.ORBIT,
    )
    sim = DroneFlightSimulator(
        drone,
        home_lat=12.9716,
        home_lon=77.5946,
        max_radius_m=500.0,
        seed=7,
    )

    seen_modes: set[str] = set()
    saw_disarmed = False
    for _ in range(500):
        sample = sim.step(1.0)
        seen_modes.add(sample.flight_mode)
        if not sample.armed:
            saw_disarmed = True

    assert {"TAKEOFF", "AUTO_MISSION", "RTL", "LAND", "STANDBY"}.issubset(seen_modes)
    assert saw_disarmed is True


def test_deterministic_with_same_seed_and_utc_timestamp() -> None:
    drone = DroneConfig(
        index=2,
        name="Atlas-02",
        drone_id=uuid.UUID(int=2),
        api_key=SecretStr("af_000000000002_" + "D" * 43),
        mission=MissionPattern.FIGURE_EIGHT,
    )
    ts = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
    s1 = DroneFlightSimulator(drone, home_lat=0.0, home_lon=0.0, max_radius_m=300.0, seed=42)
    s2 = DroneFlightSimulator(drone, home_lat=0.0, home_lon=0.0, max_radius_m=300.0, seed=42)
    assert s1.step(1.0, recorded_at=ts).to_api_dict() == s2.step(1.0, recorded_at=ts).to_api_dict()


def test_takeoff_to_cruise_transition_has_no_position_jump_or_speed_spike() -> None:
    home_lat, home_lon, max_radius_m = 12.9716, 77.5946, 800.0
    for idx, mission in enumerate(MissionPattern, start=1):
        drone = DroneConfig(
            index=idx,
            name=f"Atlas-0{idx}",
            drone_id=uuid.UUID(int=idx),
            api_key=SecretStr(f"af_{idx:012x}_{'E' * 43}"),
            mission=mission,
        )
        sim = DroneFlightSimulator(
            drone,
            home_lat=home_lat,
            home_lon=home_lon,
            max_radius_m=max_radius_m,
            seed=200 + idx,
        )

        samples = [sim.step(1.0) for _ in range(60)]
        cruise_idx = next(
            i
            for i, sample in enumerate(samples)
            if sample.flight_mode in {"AUTO_MISSION", "POSCTL"}
        )
        assert cruise_idx >= 1
        assert cruise_idx + 2 < len(samples)

        last_stationary = samples[cruise_idx]
        first_moving_cruise = samples[cruise_idx + 1]
        second_moving_cruise = samples[cruise_idx + 2]

        transition_dist_m = _approx_distance_m(
            last_stationary.latitude,
            last_stationary.longitude,
            first_moving_cruise.latitude,
            first_moving_cruise.longitude,
        )
        cruise_step_dist_m = _approx_distance_m(
            first_moving_cruise.latitude,
            first_moving_cruise.longitude,
            second_moving_cruise.latitude,
            second_moving_cruise.longitude,
        )
        assert transition_dist_m <= cruise_step_dist_m * 1.25 + 1.0
        assert first_moving_cruise.ground_speed_mps <= (
            second_moving_cruise.ground_speed_mps * 1.25 + 1.0
        )
