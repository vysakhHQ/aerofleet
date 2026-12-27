"""Deterministic unit and regression tests for the AeroFleet PX4 MAVLink bridge."""

import asyncio
import json
import logging
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from config import BridgeSettings
from mavlink_bridge import (
    MAV_AUTOPILOT_INVALID,
    MAV_AUTOPILOT_PX4,
    MAV_COMP_ID_AUTOPILOT1,
    MAV_MODE_FLAG_SAFETY_ARMED,
    MAV_TYPE_GCS,
    MavlinkBridge,
    SecretRedactionFilter,
    TelemetrySender,
    VehicleTelemetryMapper,
    _default_mavlink_connect,
    decode_gps_fix_type,
    decode_px4_flight_mode,
)

# Import backend schema directly to guarantee payload compatibility with Milestone 1-5 contract.
BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

VALID_DRONE_ID = str(uuid.uuid4())
VALID_KEY = "af_0123456789ab_" + "B" * 43


class FakeMsg:
    def __init__(
        self,
        msg_type: str,
        sys_id: int = 1,
        comp_id: int = MAV_COMP_ID_AUTOPILOT1,
        **fields: object,
    ) -> None:
        self._type = msg_type
        self._sys_id = sys_id
        self._comp_id = comp_id
        for k, v in fields.items():
            setattr(self, k, v)

    def get_type(self) -> str:
        return self._type

    def get_srcSystem(self) -> int:
        return self._sys_id

    def get_srcComponent(self) -> int:
        return self._comp_id


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self._lock = threading.Lock()
        self.now = start

    def __call__(self) -> float:
        with self._lock:
            return self.now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds


def _make_settings(**overrides: object) -> BridgeSettings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "px4_api_base_url": "http://testserver",
        "px4_drone_id": VALID_DRONE_ID,
        "px4_drone_api_key": VALID_KEY,
        "px4_mavlink_url": "udpin:0.0.0.0:14540",
        "px4_send_interval_seconds": 0.1,
        "px4_max_state_age_seconds": 5.0,
        "px4_connection_timeout_seconds": 1.0,
        "px4_reconnect_base_delay_seconds": 0.05,
        "px4_reconnect_max_delay_seconds": 0.1,
        "px4_max_retries": 2,
        "px4_retry_base_delay_seconds": 0.05,
        "px4_retry_max_delay_seconds": 0.1,
        "px4_max_consecutive_auth_failures": 2,
    }
    defaults.update(overrides)
    return BridgeSettings(**defaults)


def test_flight_mode_and_gps_fix_decoding() -> None:
    assert decode_px4_flight_mode(1 << 16) == "MANUAL"
    assert decode_px4_flight_mode(2 << 16) == "ALTCTL"
    assert decode_px4_flight_mode((3 << 16) | (0 << 24)) == "POSCTL"
    assert decode_px4_flight_mode((3 << 16) | (1 << 24)) == "POSCTL_ORBIT"
    assert decode_px4_flight_mode((3 << 16) | (2 << 24)) == "POSCTL_SLOW"
    assert decode_px4_flight_mode((3 << 16) | (99 << 24)) == "POSCTL"
    assert decode_px4_flight_mode((4 << 16) | (4 << 24)) == "AUTO_MISSION"
    assert decode_px4_flight_mode((4 << 16) | (3 << 24)) == "AUTO_LOITER"
    assert decode_px4_flight_mode((4 << 16) | (5 << 24)) == "AUTO_RTL"
    # Sub-mode 7 (former AUTO_RTGS) was removed in PX4 and must fall back safely to AUTO.
    assert decode_px4_flight_mode((4 << 16) | (7 << 24)) == "AUTO"
    assert decode_px4_flight_mode((4 << 16) | (10 << 24)) == "AUTO_VTOL_TAKEOFF"
    assert decode_px4_flight_mode((4 << 16) | (11 << 24)) == "AUTO_EXTERNAL1"
    assert decode_px4_flight_mode((4 << 16) | (18 << 24)) == "AUTO_EXTERNAL8"
    assert decode_px4_flight_mode((4 << 16) | (19 << 24)) == "AUTO_GUIDED_COURSE"
    assert decode_px4_flight_mode((4 << 16) | (20 << 24)) == "AUTO_DESCEND"
    assert decode_px4_flight_mode(6 << 16) == "OFFBOARD"
    assert decode_px4_flight_mode(8 << 16) == "RATTITUDE_LEGACY"
    assert decode_px4_flight_mode(10 << 16) == "TERMINATION"
    assert decode_px4_flight_mode(11 << 16) == "ALTITUDE_CRUISE"
    assert decode_px4_flight_mode(12 << 16) == "MANUAL_PARKING"
    assert decode_px4_flight_mode(99 << 16) == "PX4_MODE_99"
    assert decode_gps_fix_type(0) == "NO_GPS"
    assert decode_gps_fix_type(3) == "3D_FIX"
    assert decode_gps_fix_type(6) == "RTK_FIXED"
    assert decode_gps_fix_type(99) is None


def test_mapper_converts_real_mavlink_messages_and_matches_backend_schema() -> None:
    from app.schemas.telemetry import TelemetryIngestRequest

    clock = FakeClock()
    mapper = VehicleTelemetryMapper(target_system=1, monotonic_fn=clock)

    # GCS heartbeat and non-autopilot component ID must be ignored.
    assert (
        mapper.apply_message(
            FakeMsg("HEARTBEAT", type=MAV_TYPE_GCS, autopilot=0, base_mode=0, custom_mode=0)
        )
        is False
    )
    assert (
        mapper.apply_message(
            FakeMsg(
                "HEARTBEAT",
                comp_id=191,
                type=2,
                autopilot=MAV_AUTOPILOT_PX4,
                base_mode=MAV_MODE_FLAG_SAFETY_ARMED,
                custom_mode=6 << 16,
            )
        )
        is False
    )
    # Wrong system ID must be ignored.
    assert (
        mapper.apply_message(
            FakeMsg("HEARTBEAT", sys_id=2, type=2, autopilot=MAV_AUTOPILOT_PX4, base_mode=128)
        )
        is False
    )

    assert mapper.apply_message(
        FakeMsg(
            "HEARTBEAT",
            type=2,
            autopilot=MAV_AUTOPILOT_PX4,
            base_mode=MAV_MODE_FLAG_SAFETY_ARMED,
            custom_mode=(4 << 16) | (4 << 24),
        )
    )
    assert mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=6, satellites_visible=16))
    assert mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=1000,
            lat=473977420,
            lon=85455940,
            alt=520500,
            relative_alt=32100,
            vx=300,
            vy=400,
            vz=-150,
            hdg=35999,
        )
    )
    assert mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=78, voltage_battery=16200))

    built = mapper.build_payload(max_state_age_seconds=5.0)
    assert built is not None
    version, payload = built
    validated = TelemetryIngestRequest.model_validate(payload)
    assert validated.latitude == pytest.approx(47.397742)
    assert validated.longitude == pytest.approx(8.545594)
    assert validated.altitude_m == pytest.approx(520.5)
    assert validated.ground_speed_mps == pytest.approx(5.0)
    assert validated.vertical_speed_mps == pytest.approx(1.5)
    assert validated.heading_deg == pytest.approx(359.99)
    assert validated.battery_pct == 78.0
    assert validated.battery_voltage_v == pytest.approx(16.2)
    assert validated.flight_mode == "AUTO_MISSION"
    assert validated.armed is True
    assert validated.gps_satellites == 16
    assert validated.gps_fix_type == "RTK_FIXED"
    assert validated.signal_strength_dbm is None

    # Duplicate GLOBAL_POSITION_INT with identical time_boot_ms must not duplicate submissions.
    mapper.mark_position_sent(version)
    assert mapper.build_payload(max_state_age_seconds=5.0) is None
    assert (
        mapper.apply_message(
            FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=1000,
                lat=473977420,
                lon=85455940,
                alt=520500,
                relative_alt=32100,
                vx=0,
                vy=0,
                vz=0,
                hdg=65535,
            )
        )
        is False
    )
    assert mapper.stats.duplicate_positions_skipped == 1


def test_gps_freshness_no_fix_and_legitimate_zero_coordinates() -> None:
    clock = FakeClock()
    mapper = VehicleTelemetryMapper(monotonic_fn=clock, max_state_age_seconds=5.0)

    # Position without any GPS_RAW_INT message must not be published.
    assert mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=10,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=80, voltage_battery=16000))
    assert mapper.build_payload() is None

    # Dead-reckoned non-(0,0) coordinates with NO_FIX must be rejected.
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=1, satellites_visible=0))
    assert mapper.build_payload() is None

    # Legitimate (0, 0) coordinate and zero altitude/battery with a real 3D fix are preserved.
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=0))
    mapper.apply_message(
        FakeMsg("GLOBAL_POSITION_INT", time_boot_ms=20, lat=0, lon=0, alt=0, relative_alt=0)
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=0, voltage_battery=13200))
    built = mapper.build_payload()
    assert built is not None
    assert built[1]["latitude"] == 0.0
    assert built[1]["longitude"] == 0.0
    assert built[1]["altitude_m"] == 0.0
    assert built[1]["battery_pct"] == 0.0
    assert built[1]["gps_satellites"] == 0

    # Stale GPS_RAW_INT clears fix_type and satellites and blocks publication.
    clock.advance(6.0)
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=30,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=79, voltage_battery=15900))
    assert mapper.build_payload() is None
    assert mapper.state.gps_fix_type is None
    assert mapper.state.gps_satellites is None


def test_sentinels_stale_voltage_heading_precedence_and_voltages_ext() -> None:
    clock = FakeClock()
    mapper = VehicleTelemetryMapper(monotonic_fn=clock, max_state_age_seconds=5.0)

    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=12))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=100,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
            vx=200,
            vy=0,
            vz=-100,
            hdg=12345,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=85, voltage_battery=16400))

    # VFR_HUD must not overwrite fresh higher-resolution GLOBAL_POSITION_INT heading/kinematics.
    assert (
        mapper.apply_message(FakeMsg("VFR_HUD", heading=120, groundspeed=99.0, climb=50.0)) is False
    )
    assert mapper.state.heading_deg == pytest.approx(123.45)
    assert mapper.state.ground_speed_mps == pytest.approx(2.0)
    assert mapper.state.vertical_speed_mps == pytest.approx(1.0)

    # Explicit sentinels clear stale heading, battery_pct, and voltage.
    assert (
        mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=-1, voltage_battery=65535))
        is False
    )
    assert mapper.state.battery_pct is None
    assert mapper.state.battery_voltage_v is None

    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=200,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
            hdg=65535,
        )
    )
    assert mapper.state.heading_deg is None

    # After global heading ages out, VFR_HUD may supply fallback heading.
    clock.advance(6.0)
    assert mapper.apply_message(FakeMsg("VFR_HUD", heading=275, groundspeed=3.5, climb=-0.5))
    assert mapper.state.heading_deg == pytest.approx(275.0)
    assert mapper.state.ground_speed_mps == pytest.approx(3.5)

    # BATTERY_STATUS with all 10 base cells valid includes non-zero voltages_ext entries.
    base_10 = [3900] * 10
    assert mapper.apply_message(
        FakeMsg(
            "BATTERY_STATUS",
            id=0,
            battery_remaining=70,
            voltages=base_10,
            voltages_ext=[3850, 3850, 0, 0],
        )
    )
    assert mapper.state.battery_voltage_v == pytest.approx(46.7)

    # When base voltages contain unused 65535 slots, voltages_ext must be ignored.
    partial_base = [4000, 4050, 4020] + [65535] * 7
    assert mapper.apply_message(
        FakeMsg(
            "BATTERY_STATUS",
            id=0,
            battery_remaining=64,
            voltages=partial_base,
            voltages_ext=[9999, 0, 0, 0],
        )
    )
    assert mapper.state.battery_voltage_v == pytest.approx(12.07)

    # Stale voltage must NOT pair with newer battery_pct.
    clock.advance(6.0)
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=12))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=300,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
            hdg=1000,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=60, voltage_battery=65535))
    built = mapper.build_payload()
    assert built is not None
    assert built[1]["battery_pct"] == 60.0
    assert built[1]["battery_voltage_v"] is None

    # Cross-stream unknown sentinel from BATTERY_STATUS must NOT clear SYS_STATUS voltage.
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=60, voltage_battery=15000))
    assert mapper.state.battery_voltage_v == pytest.approx(15.0)
    assert (
        mapper.apply_message(
            FakeMsg("BATTERY_STATUS", id=0, battery_remaining=59, voltages=[65535] * 10)
        )
        is True
    )
    assert mapper.state.battery_voltage_v == pytest.approx(15.0)

    # Same-source invalid BATTERY_STATUS voltages DO clear voltage set by BATTERY_STATUS.
    assert mapper.apply_message(
        FakeMsg(
            "BATTERY_STATUS",
            id=0,
            battery_remaining=58,
            voltages=[4000, 4000, 4000, 4000] + [65535] * 6,
        )
    )
    assert mapper.state.battery_voltage_v == pytest.approx(16.0)
    assert (
        mapper.apply_message(
            FakeMsg("BATTERY_STATUS", id=0, battery_remaining=57, voltages=[65535] * 10)
        )
        is True
    )
    assert mapper.state.battery_voltage_v is None

    # Reverse arrival order: SYS_STATUS sentinels must NOT clear valid BATTERY_STATUS readings.
    assert (
        mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=-1, voltage_battery=65535))
        is False
    )
    assert mapper.state.battery_pct == pytest.approx(57.0)
    mapper.apply_message(
        FakeMsg(
            "BATTERY_STATUS",
            id=0,
            battery_remaining=56,
            voltages=[3900, 3900, 3900, 3900] + [65535] * 6,
        )
    )
    assert (
        mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=-1, voltage_battery=65535))
        is False
    )
    assert mapper.state.battery_pct == pytest.approx(56.0)
    assert mapper.state.battery_voltage_v == pytest.approx(15.6)

    # Originating BATTERY_STATUS stream stops -> voltage and battery expire independently.
    clock.advance(6.0)
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=10))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=400,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    assert mapper.build_payload() is None
    assert mapper.state.battery_pct is None
    assert mapper.state.battery_pct_source is None


def test_vfr_hud_fallback_expiry_and_omitted_satellites() -> None:
    clock = FakeClock()
    mapper = VehicleTelemetryMapper(monotonic_fn=clock, max_state_age_seconds=5.0)

    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=12))
    assert mapper.state.gps_satellites == 12
    # Explicitly absent satellites_visible must clear stale count.
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3))
    assert mapper.state.gps_satellites is None

    # Populate VFR_HUD fallback values and verify they expire after max_state_age_seconds.
    mapper.apply_message(FakeMsg("VFR_HUD", heading=210, groundspeed=4.2, climb=0.8))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=10,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=80, voltage_battery=16000))
    built = mapper.build_payload()
    assert built is not None
    assert built[1]["heading_deg"] == pytest.approx(210.0)
    assert built[1]["ground_speed_mps"] == pytest.approx(4.2)

    clock.advance(6.0)
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=9))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=20,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=79, voltage_battery=15900))
    built_after = mapper.build_payload()
    assert built_after is not None
    assert built_after[1]["heading_deg"] is None
    assert built_after[1]["ground_speed_mps"] is None
    assert built_after[1]["vertical_speed_mps"] is None


def test_recorded_at_captured_at_position_reception() -> None:
    clock = FakeClock()
    utc_now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=UTC)
    mapper = VehicleTelemetryMapper(
        monotonic_fn=clock,
        utc_now_fn=lambda: utc_now,
        max_state_age_seconds=5.0,
    )
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=12))
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=80, voltage_battery=16000))
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=100,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )

    utc_now = utc_now + timedelta(seconds=3)
    first = mapper.build_payload()
    utc_now = utc_now + timedelta(seconds=1)
    second = mapper.build_payload()
    assert first is not None and second is not None
    assert first[1]["recorded_at"] == "2026-12-26T06:00:00+00:00"
    assert second[1]["recorded_at"] == "2026-12-26T06:00:00+00:00"

    # A new GLOBAL_POSITION_INT captures the new reception timestamp.
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=200,
            lat=473977500,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )
    )
    third = mapper.build_payload()
    assert third is not None
    assert third[1]["recorded_at"] == "2026-12-26T06:00:04+00:00"


def test_heading_boundaries_and_normalization() -> None:
    from app.schemas.telemetry import TelemetryIngestRequest

    clock = FakeClock()
    mapper = VehicleTelemetryMapper(monotonic_fn=clock, max_state_age_seconds=5.0)
    mapper.apply_message(FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=12))
    mapper.apply_message(FakeMsg("SYS_STATUS", battery_remaining=80, voltage_battery=16000))

    # Float centidegree 35999.6 rounds to 360.0 -> must normalize to 0.0 (lt=360.0).
    mapper.apply_message(
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=10,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
            hdg=35999.6,
        )
    )
    built = mapper.build_payload()
    assert built is not None
    validated = TelemetryIngestRequest.model_validate(built[1])
    assert validated.heading_deg == 0.0

    # Out-of-spec centidegrees (36000 and 65534) and unknown sentinel (65535) yield None.
    for bad_hdg in (36000, 65534, 65535):
        mapper.apply_message(
            FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=10 + bad_hdg,
                lat=473977420,
                lon=85455940,
                alt=500000,
                relative_alt=10000,
                hdg=bad_hdg,
            )
        )
        assert mapper.state.heading_deg is None


def test_out_of_order_reboot_wraparound_and_multi_system_warning(caplog) -> None:
    clock = FakeClock()
    mapper = VehicleTelemetryMapper(target_system=0, monotonic_fn=clock, max_state_age_seconds=5.0)

    def pos(boot_ms: int, sys_id: int = 1):
        return FakeMsg(
            "GLOBAL_POSITION_INT",
            sys_id=sys_id,
            time_boot_ms=boot_ms,
            lat=473977420,
            lon=85455940,
            alt=500000,
            relative_alt=10000,
        )

    assert mapper.apply_message(pos(10_000)) is True
    # Small backward jump within active stream is rejected as out-of-order.
    assert mapper.apply_message(pos(9_500)) is False
    assert mapper.stats.out_of_order_positions_skipped == 1

    # Advance beyond 60s before jumping near uint32 max so it is a forward jump, not backward.
    assert mapper.apply_message(pos(120_000)) is True
    assert mapper.apply_message(pos((1 << 32) - 100)) is True
    assert mapper.apply_message(pos(200)) is True
    # Delayed packet just before wraparound is rejected as out-of-order.
    assert mapper.apply_message(pos((1 << 32) - 50)) is False
    assert mapper.stats.out_of_order_positions_skipped == 2

    # Vehicle reboot (large backward jump OR after gap > max_state_age_seconds) is accepted.
    assert mapper.apply_message(pos(120_000)) is True
    assert mapper.apply_message(pos(500)) is True
    clock.advance(6.0)
    assert mapper.apply_message(pos(100)) is True

    # Multiple vehicle system IDs with PX4_TARGET_SYSTEM=0 warn once.
    with caplog.at_level(logging.WARNING):
        assert mapper.apply_message(pos(200, sys_id=2)) is True
        assert mapper.apply_message(pos(300, sys_id=3)) is True
    warnings = [r.message for r in caplog.records if "multiple system IDs" in r.message]
    assert len(warnings) == 1


def test_mapper_never_fabricates_missing_or_invalid_values() -> None:
    clock = FakeClock()
    mapper = VehicleTelemetryMapper(monotonic_fn=clock)

    assert (
        mapper.apply_message(
            FakeMsg("GLOBAL_POSITION_INT", time_boot_ms=10, lat=0, lon=0, alt=0, relative_alt=0)
        )
        is False
    )
    assert mapper.apply_message(FakeMsg("BAD_DATA")) is False
    assert (
        mapper.apply_message(
            FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=30,
                lat=999_000_0000,
                lon=0,
                alt=0,
                relative_alt=0,
            )
        )
        is False
    )
    assert mapper.stats.malformed_messages == 2
    assert mapper.build_payload(max_state_age_seconds=5.0) is None


async def test_sender_header_retries_retry_after_and_fail_fast() -> None:
    calls = 0
    seen_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        seen_headers.append(request.headers.get("X-Drone-API-Key"))
        if calls == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "0.15"},
                json={"error": "rate_limited"},
            )
        return httpx.Response(201, json={"id": 1})

    started = time.monotonic()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sender = TelemetrySender(
            client,
            ingest_url=f"http://testserver/api/v1/drones/{VALID_DRONE_ID}/telemetry",
            api_key=VALID_KEY,
            max_retries=2,
            retry_base_delay_seconds=0.01,
            retry_max_delay_seconds=0.25,
        )
        res = await sender.send({"test": 1}, stop_event=asyncio.Event())
        elapsed = time.monotonic() - started
        assert res.succeeded is True
        assert res.retries == 1
        assert elapsed >= 0.12
        assert seen_headers == [VALID_KEY, VALID_KEY]

    # Retry-After is capped at retry_max_delay_seconds.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(503))
    ) as c:
        sender = TelemetrySender(
            c,
            ingest_url=f"http://testserver/api/v1/drones/{VALID_DRONE_ID}/telemetry",
            api_key=VALID_KEY,
            max_retries=1,
            retry_base_delay_seconds=0.01,
            retry_max_delay_seconds=0.06,
        )
        assert sender._backoff(0, retry_after=999.0) == pytest.approx(0.06)

    # Non-retryable 401 fails immediately without retrying.
    auth_calls = 0

    def fail_401(_request: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        auth_calls += 1
        return httpx.Response(401, json={"error": "unauthorized"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_401)) as client:
        sender = TelemetrySender(
            client,
            ingest_url=f"http://testserver/api/v1/drones/{VALID_DRONE_ID}/telemetry",
            api_key=VALID_KEY,
            max_retries=3,
            retry_base_delay_seconds=0.01,
            retry_max_delay_seconds=0.05,
        )
        res = await sender.send({"test": 1}, stop_event=asyncio.Event())
        assert res.succeeded is False
        assert res.status_code == 401
        assert res.retryable_failure is False
        assert auth_calls == 1


async def test_bridge_reconnects_submits_telemetry_and_shuts_down_cleanly() -> None:
    posted: list[dict] = []
    sent_event = asyncio.Event()
    stop_event = asyncio.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Drone-API-Key") == VALID_KEY
        posted.append(json.loads(request.content.decode("utf-8")))
        sent_event.set()
        stop_event.set()
        return httpx.Response(201, json={"id": len(posted)})

    messages = [
        FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14),
        FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400),
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=500,
            lat=473977420,
            lon=85455940,
            alt=490000,
            relative_alt=5000,
            vx=100,
            vy=0,
            vz=-50,
            hdg=9000,
        ),
    ]

    connect_attempts = 0
    closed_count = 0

    class FakeConn:
        def __init__(self, fail_first: bool) -> None:
            self._fail = fail_first
            self._idx = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            if self._fail:
                raise OSError("link dropped")
            if self._idx < len(messages):
                msg = messages[self._idx]
                self._idx += 1
                return msg
            time.sleep(0.02)
            return None

        def close(self) -> None:
            nonlocal closed_count
            closed_count += 1

    def fake_connect(_url: str):
        nonlocal connect_attempts
        connect_attempts += 1
        if connect_attempts == 1:
            raise ConnectionError("mavlink unavailable")
        return FakeConn(fail_first=connect_attempts == 2)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(px4_send_interval_seconds=0.1),
                connect_fn=fake_connect,
                http_client=client,
            ).run(stop_event=stop_event),
            timeout=5.0,
        )

    assert sent_event.is_set()
    assert connect_attempts == 3
    assert stats.reconnects == 2
    assert stats.sent_ok == 1
    assert closed_count == 2
    assert len(posted) == 1
    assert posted[0]["battery_pct"] == 88.0
    assert posted[0]["latitude"] == pytest.approx(47.397742)


async def test_receiver_keeps_consuming_while_publisher_retries_and_does_not_mark_failed_sent() -> (
    None
):
    stop_event = asyncio.Event()
    rx_during_retry = 0
    http_attempts = 0
    in_first_failure = asyncio.Event()
    posted_lats: list[float] = []

    async def slow_retry_handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_attempts
        http_attempts += 1
        body = json.loads(request.content.decode("utf-8"))
        if http_attempts == 1:
            in_first_failure.set()
            await asyncio.sleep(0.35)
            return httpx.Response(503, json={"error": "temporary"})
        posted_lats.append(body["latitude"])
        stop_event.set()
        return httpx.Response(201, json={"id": http_attempts})

    class StreamingConn:
        def __init__(self) -> None:
            self._tick = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            nonlocal rx_during_retry
            self._tick += 1
            if in_first_failure.is_set() and not stop_event.is_set():
                rx_during_retry += 1
            time.sleep(0.02)
            if self._tick == 1:
                return FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14)
            if self._tick == 2:
                return FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400)
            return FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=self._tick * 50,
                lat=473977420 + self._tick * 100,
                lon=85455940,
                alt=490000,
                relative_alt=5000,
                hdg=9000,
            )

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_retry_handler)) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(
                    px4_send_interval_seconds=0.1,
                    px4_max_retries=1,
                    px4_retry_base_delay_seconds=0.05,
                    px4_retry_max_delay_seconds=0.1,
                ),
                connect_fn=lambda _url: StreamingConn(),
                http_client=client,
            ).run(stop_event=stop_event),
            timeout=5.0,
        )

    assert rx_during_retry >= 5
    assert http_attempts == 2
    assert stats.retries == 1
    assert stats.sent_ok == 1
    assert len(posted_lats) == 1

    # Verify failed retryable sample is NOT marked sent: same position is retried on next tick.
    retry_stop = asyncio.Event()
    retry_attempts = 0
    retry_lats: list[float] = []
    retry_recorded_ats: list[str] = []

    def fail_then_ok(request: httpx.Request) -> httpx.Response:
        nonlocal retry_attempts
        retry_attempts += 1
        body = json.loads(request.content.decode("utf-8"))
        retry_lats.append(body["latitude"])
        retry_recorded_ats.append(body["recorded_at"])
        if retry_attempts == 1:
            return httpx.Response(503)
        retry_stop.set()
        return httpx.Response(201, json={"id": 2})

    single_pos_msgs = [
        FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14),
        FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400),
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=500,
            lat=473977420,
            lon=85455940,
            alt=490000,
            relative_alt=5000,
        ),
    ]

    class SinglePosConn:
        def __init__(self) -> None:
            self._idx = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            if self._idx < len(single_pos_msgs):
                msg = single_pos_msgs[self._idx]
                self._idx += 1
                return msg
            time.sleep(0.02)
            return None

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_then_ok)) as client:
        pub_stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(
                    px4_send_interval_seconds=0.1,
                    px4_max_retries=0,
                ),
                connect_fn=lambda _url: SinglePosConn(),
                http_client=client,
            ).run(stop_event=retry_stop),
            timeout=5.0,
        )
    assert retry_attempts == 2
    assert retry_lats == [pytest.approx(47.397742), pytest.approx(47.397742)]
    assert retry_recorded_ats[0] == retry_recorded_ats[1]
    assert pub_stats.sent_failed_retryable == 1
    assert pub_stats.sent_ok == 1


async def test_bridge_stops_after_consecutive_auth_failures() -> None:
    calls = 0

    def always_401(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "invalid_key"})

    class StaticVehicleConn:
        def __init__(self) -> None:
            self._tick = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            self._tick += 1
            time.sleep(0.01)
            if self._tick == 1:
                return FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14)
            if self._tick == 2:
                return FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400)
            return FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=self._tick * 50,
                lat=473977420,
                lon=85455940,
                alt=490000,
                relative_alt=5000,
            )

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(always_401)) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(
                    px4_send_interval_seconds=0.1,
                    px4_retry_base_delay_seconds=0.05,
                    px4_retry_max_delay_seconds=0.05,
                    px4_max_consecutive_auth_failures=2,
                ),
                connect_fn=lambda _url: StaticVehicleConn(),
                http_client=client,
            ).run(),
            timeout=5.0,
        )

    assert calls == 2
    assert stats.auth_failures == 2
    assert stats.sent_failed_non_retryable == 2


async def test_incomplete_telemetry_is_not_built_per_mavlink_frame() -> None:
    stop_event = asyncio.Event()
    rx_frames = 0

    class NoBatteryConn:
        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            nonlocal rx_frames
            rx_frames += 1
            time.sleep(0.01)
            if rx_frames > 15:
                stop_event.set()
                return None
            return FakeMsg(
                "GLOBAL_POSITION_INT",
                time_boot_ms=rx_frames * 20,
                lat=473977420,
                lon=85455940,
                alt=490000,
                relative_alt=5000,
            )

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(201))
    ) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(px4_send_interval_seconds=1.0),
                connect_fn=lambda _url: NoBatteryConn(),
                http_client=client,
            ).run(stop_event=stop_event),
            timeout=5.0,
        )

    assert stats.messages_received >= 15
    assert stats.incomplete_skips <= 2


async def test_cancellation_waits_for_recv_worker_and_closes_http_client() -> None:
    recv_active = threading.Event()
    recv_exited = threading.Event()
    close_after_recv_exit: list[bool] = []
    client_closed = False

    class BlockingRecvConn:
        def __init__(self) -> None:
            self._tick = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            self._tick += 1
            if self._tick == 1:
                return FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14)
            if self._tick == 2:
                return FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400)
            if self._tick == 3:
                return FakeMsg(
                    "GLOBAL_POSITION_INT",
                    time_boot_ms=100,
                    lat=473977420,
                    lon=85455940,
                    alt=490000,
                    relative_alt=5000,
                )
            recv_active.set()
            time.sleep(0.25)
            recv_exited.set()
            return None

        def close(self) -> None:
            close_after_recv_exit.append(recv_exited.is_set())

    class TrackingClient(httpx.AsyncClient):
        async def aclose(self) -> None:
            nonlocal client_closed
            client_closed = True
            await super().aclose()

    bridge = MavlinkBridge(
        settings=_make_settings(
            px4_send_interval_seconds=0.1,
            px4_retry_base_delay_seconds=5.0,
            px4_retry_max_delay_seconds=10.0,
        ),
        connect_fn=lambda _url: BlockingRecvConn(),
    )
    orig_client_cls = httpx.AsyncClient
    try:
        # Patch temporarily inside this unit test to assert owned-client closure on cancel.
        import mavlink_bridge

        mavlink_bridge.httpx.AsyncClient = TrackingClient  # type: ignore[misc]
        task = asyncio.create_task(bridge.run())
        await asyncio.to_thread(recv_active.wait, 2.0)
        assert recv_active.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        mavlink_bridge.httpx.AsyncClient = orig_client_cls  # type: ignore[misc]

    assert close_after_recv_exit == [True]
    assert client_closed is True


async def test_cancellation_during_reconnect_closes_late_connection() -> None:
    connect_started = threading.Event()
    late_closed = False

    class LateConn:
        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            return None

        def close(self) -> None:
            nonlocal late_closed
            late_closed = True

    def slow_connect(_url: str):
        connect_started.set()
        time.sleep(0.2)
        return LateConn()

    task = asyncio.create_task(
        MavlinkBridge(settings=_make_settings(), connect_fn=slow_connect).run()
    )
    await asyncio.to_thread(connect_started.wait, 2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert late_closed is True


async def test_sender_cancellation_during_retry_backoff() -> None:
    stop_event = asyncio.Event()

    def always_503(_request: httpx.Request) -> httpx.Response:
        stop_event.set()
        return httpx.Response(503, json={"error": "temporary"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(always_503)) as client:
        sender = TelemetrySender(
            client,
            ingest_url=f"http://testserver/api/v1/drones/{VALID_DRONE_ID}/telemetry",
            api_key=VALID_KEY,
            max_retries=3,
            retry_base_delay_seconds=5.0,
            retry_max_delay_seconds=10.0,
        )
        res = await sender.send({"test": 1}, stop_event=stop_event)
        assert res.succeeded is False
        assert res.cancelled is True
        assert res.retries == 0
        assert res.retryable_failure is False


async def test_auth_counter_not_reset_by_422_or_503_and_rejected_payload_suppressed() -> None:
    statuses = [401, 422, 503, 401]
    seen_calls: list[tuple[int, float, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        status_code = statuses[len(seen_calls)]
        seen_calls.append((status_code, body["latitude"], body["battery_pct"]))
        return httpx.Response(status_code)

    msgs = [
        FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14),
        FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400),
        FakeMsg(
            "GLOBAL_POSITION_INT",
            time_boot_ms=100,
            lat=473977420,
            lon=85455940,
            alt=490000,
            relative_alt=5000,
        ),
    ]

    class SequenceConn:
        def __init__(self) -> None:
            self._idx = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            if self._idx < len(msgs):
                msg = msgs[self._idx]
                self._idx += 1
                return msg
            if len(seen_calls) == 2:
                # Changing battery on the same version allows recovery from prior 422.
                return FakeMsg("SYS_STATUS", battery_remaining=87, voltage_battery=16300)
            time.sleep(0.01)
            return None

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(
                    px4_send_interval_seconds=0.1,
                    px4_max_retries=0,
                    px4_retry_base_delay_seconds=0.05,
                    px4_retry_max_delay_seconds=0.05,
                    px4_max_consecutive_auth_failures=2,
                ),
                connect_fn=lambda _url: SequenceConn(),
                http_client=client,
            ).run(),
            timeout=5.0,
        )

    assert [code for code, _, _ in seen_calls] == [401, 422, 503, 401]
    assert stats.auth_failures == 2
    assert stats.sent_failed_non_retryable == 3
    assert stats.sent_failed_retryable == 1

    # Identical permanently rejected 422 payload is NOT re-posted until a newer position arrives.
    rej_stop = asyncio.Event()
    rej_calls: list[tuple[float, float]] = []
    send_new_pos = threading.Event()

    def rej_then_ok(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        rej_calls.append((body["latitude"], body["battery_pct"]))
        if len(rej_calls) == 1:
            return httpx.Response(422)
        rej_stop.set()
        return httpx.Response(201, json={"id": 1})

    class RejectRecoveryConn:
        def __init__(self) -> None:
            self._idx = 0
            self._sent_new = False

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            if self._idx < len(msgs):
                msg = msgs[self._idx]
                self._idx += 1
                return msg
            if send_new_pos.is_set() and not self._sent_new:
                self._sent_new = True
                return FakeMsg(
                    "GLOBAL_POSITION_INT",
                    time_boot_ms=200,
                    lat=473977600,
                    lon=85455940,
                    alt=490000,
                    relative_alt=5000,
                )
            time.sleep(0.01)
            return None

        def close(self) -> None:
            pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(rej_then_ok)) as client:
        bridge_task = asyncio.create_task(
            MavlinkBridge(
                settings=_make_settings(px4_send_interval_seconds=0.1, px4_max_retries=0),
                connect_fn=lambda _url: RejectRecoveryConn(),
                http_client=client,
            ).run(stop_event=rej_stop)
        )
        # Wait multiple publish intervals; identical 422 payload must still be sent only once.
        await asyncio.sleep(0.35)
        assert len(rej_calls) == 1
        send_new_pos.set()
        rej_stats = await asyncio.wait_for(bridge_task, timeout=3.0)

    assert len(rej_calls) == 2
    assert rej_calls[1][0] == pytest.approx(47.39776)
    assert rej_stats.sent_failed_non_retryable == 1
    assert rej_stats.sent_ok == 1


async def test_cancellation_during_http_retry_backoff_closes_conn_and_client() -> None:
    saw_503 = asyncio.Event()
    backoff_entered = asyncio.Event()
    conn_closed = False
    client_closed = False

    class BackoffTrackingEvent(asyncio.Event):
        async def wait(self) -> bool:
            if saw_503.is_set():
                backoff_entered.set()
            return await super().wait()

    class StaticConn:
        def __init__(self) -> None:
            self._idx = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            self._idx += 1
            if self._idx == 1:
                return FakeMsg("GPS_RAW_INT", fix_type=3, satellites_visible=14)
            if self._idx == 2:
                return FakeMsg("SYS_STATUS", battery_remaining=88, voltage_battery=16400)
            if self._idx == 3:
                return FakeMsg(
                    "GLOBAL_POSITION_INT",
                    time_boot_ms=100,
                    lat=473977420,
                    lon=85455940,
                    alt=490000,
                    relative_alt=5000,
                )
            time.sleep(0.02)
            return None

        def close(self) -> None:
            nonlocal conn_closed
            conn_closed = True

    class TrackingClient(httpx.AsyncClient):
        def __init__(self, *args: object, **kwargs: object) -> None:
            kwargs["transport"] = httpx.MockTransport(
                lambda _r: (saw_503.set(), httpx.Response(503, json={"error": "temporary"}))[1]
            )
            super().__init__(*args, **kwargs)  # type: ignore[arg-type]

        async def aclose(self) -> None:
            nonlocal client_closed
            client_closed = True
            await super().aclose()

    import mavlink_bridge

    orig_client_cls = httpx.AsyncClient
    stop_event = BackoffTrackingEvent()
    bridge = MavlinkBridge(
        settings=_make_settings(
            px4_send_interval_seconds=0.1,
            px4_max_retries=3,
            px4_retry_base_delay_seconds=10.0,
            px4_retry_max_delay_seconds=10.0,
        ),
        connect_fn=lambda _url: StaticConn(),
    )
    try:
        mavlink_bridge.httpx.AsyncClient = TrackingClient  # type: ignore[misc]
        task = asyncio.create_task(bridge.run(stop_event=stop_event))
        await asyncio.wait_for(backoff_entered.wait(), timeout=3.0)
        assert saw_503.is_set()
        assert not task.done()
        started_cancel = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2.0)
        cancel_elapsed = time.monotonic() - started_cancel
    finally:
        mavlink_bridge.httpx.AsyncClient = orig_client_cls  # type: ignore[misc]

    assert cancel_elapsed < 1.5
    assert conn_closed is True
    assert client_closed is True
    assert bridge.stats.retries == 0
    assert bridge.stats.sent_failed_retryable == 0


async def test_bridge_timeout_ignores_bad_data_and_other_systems() -> None:
    clock = FakeClock()
    connect_attempts = 0
    closed_count = 0
    stop_event = asyncio.Event()

    class NoiseConn:
        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            clock.advance(0.6)
            if connect_attempts == 1:
                return FakeMsg("BAD_DATA")
            if connect_attempts == 2:
                stop_event.set()
                return FakeMsg("HEARTBEAT", sys_id=2, type=2, autopilot=MAV_AUTOPILOT_PX4)
            return None

        def close(self) -> None:
            nonlocal closed_count
            closed_count += 1

    def fake_connect(_url: str):
        nonlocal connect_attempts
        connect_attempts += 1
        return NoiseConn()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(201, json={"id": 1}))
    ) as client:
        stats = await MavlinkBridge(
            settings=_make_settings(px4_connection_timeout_seconds=1.0),
            connect_fn=fake_connect,
            http_client=client,
            monotonic_fn=clock,
        ).run(stop_event=stop_event)

    assert connect_attempts == 2
    assert stats.reconnects == 1
    assert stats.malformed_messages == 2
    assert stats.messages_received == 0
    assert closed_count == 2


async def test_rejected_heartbeats_do_not_refresh_link_liveness() -> None:
    clock = FakeClock()
    connect_attempts = 0
    stop_event = asyncio.Event()
    seq = [
        FakeMsg(
            "HEARTBEAT",
            sys_id=1,
            comp_id=191,
            type=2,
            autopilot=MAV_AUTOPILOT_PX4,
            base_mode=MAV_MODE_FLAG_SAFETY_ARMED,
        ),
        FakeMsg(
            "HEARTBEAT",
            sys_id=1,
            comp_id=1,
            type=MAV_TYPE_GCS,
            autopilot=MAV_AUTOPILOT_PX4,
            base_mode=0,
        ),
        FakeMsg(
            "HEARTBEAT",
            sys_id=1,
            comp_id=1,
            type=2,
            autopilot=MAV_AUTOPILOT_INVALID,
            base_mode=0,
        ),
    ]

    class RejectedHeartbeatConn:
        def __init__(self) -> None:
            self._idx = 0

        def recv_match(self, *, blocking: bool = True, timeout: float = 0.25):
            clock.advance(0.6)
            if connect_attempts == 1:
                msg = seq[self._idx % len(seq)]
                self._idx += 1
                return msg
            stop_event.set()
            return None

        def close(self) -> None:
            pass

    def fake_connect(_url: str):
        nonlocal connect_attempts
        connect_attempts += 1
        return RejectedHeartbeatConn()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(201, json={"id": 1}))
    ) as client:
        stats = await asyncio.wait_for(
            MavlinkBridge(
                settings=_make_settings(px4_connection_timeout_seconds=1.0),
                connect_fn=fake_connect,
                http_client=client,
                monotonic_fn=clock,
            ).run(stop_event=stop_event),
            timeout=5.0,
        )

    assert connect_attempts == 2
    assert stats.reconnects == 1
    assert stats.messages_received == 0


def test_default_mavlink_connect_skips_autoreconnect_for_udp(monkeypatch) -> None:
    from pymavlink import mavutil

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_mavlink_connection(url: str, **kwargs: object):
        calls.append((url, kwargs))
        return object()

    monkeypatch.setattr(mavutil, "mavlink_connection", fake_mavlink_connection)
    _default_mavlink_connect("udpin:0.0.0.0:14540")
    _default_mavlink_connect("tcp:127.0.0.1:5760")
    assert calls[0] == ("udpin:0.0.0.0:14540", {"source_system": 255})
    assert calls[1] == ("tcp:127.0.0.1:5760", {"autoreconnect": True, "source_system": 255})


def test_secret_redaction_filter_masks_api_keys() -> None:
    flt = SecretRedactionFilter(extra_secrets=(VALID_KEY,))
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed using key %s",
        args=(VALID_KEY,),
        exc_info=None,
    )
    assert flt.filter(record) is True
    assert VALID_KEY not in record.getMessage()
    assert "af_[REDACTED]" in record.getMessage()
