"""Asynchronous PX4 SITL + MAVLink telemetry bridge for AeroFleet.

Connects to exactly one MAVLink vehicle using pymavlink. A receiver task drains
MAVLink frames continuously without waiting for HTTP I/O, while a publisher task
snapshots fresh validated state at a fixed interval and posts it via X-Drone-API-Key.
"""

import asyncio
import logging
import math
import random
import re
import signal
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from config import BridgeSettings, get_settings

logger = logging.getLogger(__name__)

MAV_MODE_FLAG_SAFETY_ARMED = 0x80
MAV_TYPE_GCS = 6
MAV_AUTOPILOT_INVALID = 8
MAV_AUTOPILOT_PX4 = 12
MAV_COMP_ID_AUTOPILOT1 = 1

_API_KEY_PATTERN = re.compile(r"af_[0-9a-f]{12}_[A-Za-z0-9_-]+")

# Mapped from PX4 src/modules/commander/px4_custom_mode.h.
_PX4_MAIN_MODES: dict[int, str] = {
    1: "MANUAL",
    2: "ALTCTL",
    3: "POSCTL",
    4: "AUTO",
    5: "ACRO",
    6: "OFFBOARD",
    7: "STABILIZED",
    8: "RATTITUDE_LEGACY",
    10: "TERMINATION",
    11: "ALTITUDE_CRUISE",
    12: "MANUAL_PARKING",
}

_PX4_POSCTL_SUB_MODES: dict[int, str] = {
    0: "POSCTL",
    1: "POSCTL_ORBIT",
    2: "POSCTL_SLOW",
}

# Sub-mode 7 (former AUTO_RTGS) was removed in PX4 on 2020-03-05 and is reserved/unused.
_PX4_AUTO_SUB_MODES: dict[int, str] = {
    1: "AUTO_READY",
    2: "AUTO_TAKEOFF",
    3: "AUTO_LOITER",
    4: "AUTO_MISSION",
    5: "AUTO_RTL",
    6: "AUTO_LAND",
    8: "AUTO_FOLLOW_TARGET",
    9: "AUTO_PRECLAND",
    10: "AUTO_VTOL_TAKEOFF",
    11: "AUTO_EXTERNAL1",
    12: "AUTO_EXTERNAL2",
    13: "AUTO_EXTERNAL3",
    14: "AUTO_EXTERNAL4",
    15: "AUTO_EXTERNAL5",
    16: "AUTO_EXTERNAL6",
    17: "AUTO_EXTERNAL7",
    18: "AUTO_EXTERNAL8",
    19: "AUTO_GUIDED_COURSE",
    20: "AUTO_DESCEND",
}

_GPS_FIX_TYPES: dict[int, str] = {
    0: "NO_GPS",
    1: "NO_FIX",
    2: "2D_FIX",
    3: "3D_FIX",
    4: "DGPS",
    5: "RTK_FLOAT",
    6: "RTK_FIXED",
    7: "STATIC",
    8: "PPP",
}

_NO_FIX_STATES = frozenset({None, "NO_GPS", "NO_FIX"})
_VALID_GPS_FIXES = frozenset(
    {"2D_FIX", "3D_FIX", "DGPS", "RTK_FLOAT", "RTK_FIXED", "STATIC", "PPP"}
)
_UINT16_MAX = 65535
_UINT8_MAX = 255
_UINT32_MOD = 1 << 32
_OUT_OF_ORDER_WINDOW_MS = 60_000
_MAX_HEADING_CDEG = 36_000
_BATTERY_BASE_CELL_COUNT = 10


class SecretRedactionFilter(logging.Filter):
    """Redact AeroFleet API keys from all log records."""

    def __init__(self, extra_secrets: Sequence[str] = ()) -> None:
        super().__init__()
        self._extra_secrets = tuple(sorted({s for s in extra_secrets if s}, key=len, reverse=True))

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _API_KEY_PATTERN.sub("af_[REDACTED]", message)
        for secret in self._extra_secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[REDACTED]")
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(level: str = "INFO", extra_secrets: Sequence[str] = ()) -> None:
    """Configure root logging with API-key redaction."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())
    redaction_filter = SecretRedactionFilter(extra_secrets=extra_secrets)

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S%z",
            )
        )
        handler.addFilter(redaction_filter)
        root_logger.addHandler(handler)
        return

    for handler in root_logger.handlers:
        handler.filters = [f for f in handler.filters if not isinstance(f, SecretRedactionFilter)]
        handler.addFilter(redaction_filter)


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_heading_deg(value: float) -> float:
    """Round heading to 2 decimal places while guaranteeing [0.0, 360.0)."""
    rounded = round(value % 360.0, 2)
    if rounded >= 360.0 or rounded < 0.0 or rounded == 0.0:
        return 0.0
    return rounded


def _parse_retry_after_seconds(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def decode_px4_flight_mode(custom_mode: int) -> str | None:
    """Decode a PX4 HEARTBEAT custom_mode bitfield into an AeroFleet flight_mode string."""
    if not _is_strict_int(custom_mode) or custom_mode < 0:
        return None
    main_mode = (custom_mode >> 16) & 0xFF
    sub_mode = (custom_mode >> 24) & 0xFF
    if main_mode == 4:
        return _PX4_AUTO_SUB_MODES.get(sub_mode, "AUTO")
    if main_mode == 3:
        return _PX4_POSCTL_SUB_MODES.get(sub_mode, "POSCTL")
    label = _PX4_MAIN_MODES.get(main_mode)
    if label is not None:
        return label
    return f"PX4_MODE_{main_mode}"[:40]


def decode_gps_fix_type(fix_type: int) -> str | None:
    """Map MAVLink GPS_FIX_TYPE integer to AeroFleet gps_fix_type label."""
    if not _is_strict_int(fix_type):
        return None
    return _GPS_FIX_TYPES.get(fix_type)


@dataclass(slots=True)
class BridgeStats:
    """Runtime statistics logged periodically and on shutdown."""

    messages_received: int = 0
    malformed_messages: int = 0
    duplicate_positions_skipped: int = 0
    out_of_order_positions_skipped: int = 0
    incomplete_skips: int = 0
    sent_ok: int = 0
    sent_failed_retryable: int = 0
    sent_failed_non_retryable: int = 0
    auth_failures: int = 0
    retries: int = 0
    reconnects: int = 0


@dataclass(slots=True)
class VehicleState:
    """Latest validated telemetry accumulated from MAVLink messages (never fabricated)."""

    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    heading_deg: float | None = None
    ground_speed_mps: float | None = None
    vertical_speed_mps: float | None = None
    battery_pct: float | None = None
    battery_voltage_v: float | None = None
    flight_mode: str | None = None
    armed: bool | None = None
    gps_satellites: int | None = None
    gps_fix_type: str | None = None

    last_position_at: float | None = None
    last_position_recorded_at: datetime | None = None
    last_position_boot_ms: int | None = None
    last_global_heading_at: float | None = None
    last_global_kinematics_at: float | None = None
    last_vfr_heading_at: float | None = None
    last_vfr_kinematics_at: float | None = None
    last_battery_at: float | None = None
    battery_pct_source: str | None = None
    last_voltage_at: float | None = None
    battery_voltage_source: str | None = None
    last_heartbeat_at: float | None = None
    last_gps_raw_at: float | None = None
    position_version: int = 0
    last_sent_position_version: int = 0


class VehicleTelemetryMapper:
    """Consumes MAVLink messages safely and builds AeroFleet telemetry payloads."""

    def __init__(
        self,
        *,
        target_system: int = 1,
        use_relative_altitude: bool = False,
        max_state_age_seconds: float = 5.0,
        monotonic_fn: Callable[[], float] = time.monotonic,
        utc_now_fn: Callable[[], datetime] | None = None,
        stats: BridgeStats | None = None,
    ) -> None:
        self._target_system = target_system
        self._use_relative_altitude = use_relative_altitude
        self._max_state_age_seconds = max_state_age_seconds
        self._monotonic = monotonic_fn
        self._utc_now = utc_now_fn if utc_now_fn is not None else lambda: datetime.now(UTC)
        self.stats = stats if stats is not None else BridgeStats()
        self.state = VehicleState()
        self._seen_vehicle_systems: set[int] = set()
        self._warned_multi_system = False

    def _record_vehicle_system(self, src_system: int | None) -> None:
        if self._target_system != 0 or src_system is None:
            return
        self._seen_vehicle_systems.add(src_system)
        if len(self._seen_vehicle_systems) > 1 and not self._warned_multi_system:
            self._warned_multi_system = True
            logger.warning(
                "PX4_TARGET_SYSTEM=0 received vehicle telemetry from multiple system IDs (%s); "
                "configure an explicit PX4_TARGET_SYSTEM to avoid mixing vehicle state.",
                sorted(self._seen_vehicle_systems),
            )

    def apply_message(self, msg: Any) -> bool:
        """Parse one MAVLink message into VehicleState; return True if accepted."""
        try:
            msg_type = msg.get_type()
        except Exception:  # noqa: BLE001 - guard against malformed message objects
            self.stats.malformed_messages += 1
            return False

        if not isinstance(msg_type, str) or msg_type == "BAD_DATA":
            if msg_type == "BAD_DATA":
                self.stats.malformed_messages += 1
            return False

        src_system: int | None = None
        try:
            get_src_system = getattr(msg, "get_srcSystem", None)
            if callable(get_src_system):
                src_system = int(get_src_system())
            elif self._target_system != 0:
                raise AttributeError("Missing get_srcSystem")
        except Exception:  # noqa: BLE001
            self.stats.malformed_messages += 1
            return False

        if self._target_system != 0 and src_system != self._target_system:
            return False

        now_mono = self._monotonic()

        try:
            if msg_type == "HEARTBEAT":
                accepted = self._handle_heartbeat(msg, now_mono, src_system)
                if accepted:
                    self.stats.messages_received += 1
                return accepted
            if msg_type == "GLOBAL_POSITION_INT":
                self._record_vehicle_system(src_system)
                accepted = self._handle_global_position(msg, now_mono)
                self.stats.messages_received += 1
                return accepted
            if msg_type == "GPS_RAW_INT":
                self._record_vehicle_system(src_system)
                accepted = self._handle_gps_raw(msg, now_mono)
                self.stats.messages_received += 1
                return accepted
            if msg_type == "SYS_STATUS":
                self._record_vehicle_system(src_system)
                accepted = self._handle_sys_status(msg, now_mono)
                self.stats.messages_received += 1
                return accepted
            if msg_type == "BATTERY_STATUS":
                self._record_vehicle_system(src_system)
                accepted = self._handle_battery_status(msg, now_mono)
                self.stats.messages_received += 1
                return accepted
            if msg_type == "VFR_HUD":
                self._record_vehicle_system(src_system)
                accepted = self._handle_vfr_hud(msg, now_mono)
                self.stats.messages_received += 1
                return accepted
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            self.stats.malformed_messages += 1
            logger.debug("Ignoring malformed %s message (%s).", msg_type, type(exc).__name__)
            return False

        self.stats.messages_received += 1
        return False

    def _handle_heartbeat(self, msg: Any, now_mono: float, src_system: int | None) -> bool:
        mav_type = getattr(msg, "type", None)
        autopilot = getattr(msg, "autopilot", None)
        # Ignore ground-control stations and non-autopilot components.
        if mav_type == MAV_TYPE_GCS or autopilot == MAV_AUTOPILOT_INVALID:
            return False

        get_src_comp = getattr(msg, "get_srcComponent", None)
        if callable(get_src_comp):
            src_comp = get_src_comp()
            if _is_strict_int(src_comp) and src_comp != MAV_COMP_ID_AUTOPILOT1:
                return False

        base_mode = getattr(msg, "base_mode", None)
        if not _is_strict_int(base_mode):
            raise ValueError("Invalid base_mode")
        self._record_vehicle_system(src_system)
        self.state.armed = bool(base_mode & MAV_MODE_FLAG_SAFETY_ARMED)

        if autopilot == MAV_AUTOPILOT_PX4:
            custom_mode = getattr(msg, "custom_mode", None)
            if custom_mode is not None:
                self.state.flight_mode = decode_px4_flight_mode(custom_mode)
        self.state.last_heartbeat_at = now_mono
        return True

    def _handle_global_position(self, msg: Any, now_mono: float) -> bool:
        raw_lat = getattr(msg, "lat", None)
        raw_lon = getattr(msg, "lon", None)
        raw_alt = getattr(msg, "relative_alt" if self._use_relative_altitude else "alt", None)
        if not (
            _is_finite_number(raw_lat) and _is_finite_number(raw_lon) and _is_finite_number(raw_alt)
        ):
            raise ValueError("Non-finite position fields")

        lat = float(raw_lat) / 1e7
        lon = float(raw_lon) / 1e7
        alt_m = float(raw_alt) / 1000.0
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and -500.0 <= alt_m <= 20_000.0):
            raise ValueError("Position out of AeroFleet schema bounds")

        # Never accept Null Island when GPS fix has not been acquired.
        if lat == 0.0 and lon == 0.0 and self.state.gps_fix_type in _NO_FIX_STATES:
            return False

        boot_ms = getattr(msg, "time_boot_ms", None)
        if (
            _is_strict_int(boot_ms)
            and boot_ms >= 0
            and self.state.last_position_boot_ms is not None
        ):
            boot_u32 = boot_ms % _UINT32_MOD
            last_u32 = self.state.last_position_boot_ms % _UINT32_MOD
            if boot_u32 == last_u32:
                self.stats.duplicate_positions_skipped += 1
                return False
            forward_delta = (boot_u32 - last_u32) % _UINT32_MOD
            recent_position = (
                self.state.last_position_at is not None
                and (now_mono - self.state.last_position_at) <= self._max_state_age_seconds
            )
            # Treat small backward deltas as out-of-order UDP packets; larger jumps or gaps
            # beyond max_state_age_seconds are accepted as vehicle reboot / uint32 wraparound.
            if recent_position and forward_delta > (_UINT32_MOD - _OUT_OF_ORDER_WINDOW_MS):
                self.stats.out_of_order_positions_skipped += 1
                return False

        self.state.latitude = lat
        self.state.longitude = lon
        self.state.altitude_m = alt_m

        raw_vx = getattr(msg, "vx", None)
        raw_vy = getattr(msg, "vy", None)
        raw_vz = getattr(msg, "vz", None)
        kinematics_updated = False
        if _is_finite_number(raw_vx) and _is_finite_number(raw_vy):
            self.state.ground_speed_mps = math.hypot(float(raw_vx) / 100.0, float(raw_vy) / 100.0)
            kinematics_updated = True
        if _is_finite_number(raw_vz):
            # MAVLink NED vz is positive downward; AeroFleet vertical_speed_mps is positive upward.
            self.state.vertical_speed_mps = -(float(raw_vz) / 100.0)
            kinematics_updated = True
        if kinematics_updated:
            self.state.last_global_kinematics_at = now_mono

        raw_hdg = getattr(msg, "hdg", None)
        if _is_finite_number(raw_hdg) and 0.0 <= float(raw_hdg) < _MAX_HEADING_CDEG:
            self.state.heading_deg = (float(raw_hdg) / 100.0) % 360.0
            self.state.last_global_heading_at = now_mono
        elif raw_hdg is not None:
            # Unknown sentinel (65535) or out-of-spec centidegree value clears stale heading.
            self.state.heading_deg = None
            self.state.last_global_heading_at = None

        if _is_strict_int(boot_ms) and boot_ms >= 0:
            self.state.last_position_boot_ms = boot_ms % _UINT32_MOD
        self.state.last_position_at = now_mono
        self.state.last_position_recorded_at = self._utc_now().astimezone(UTC)
        self.state.position_version += 1
        return True

    def _handle_gps_raw(self, msg: Any, now_mono: float) -> bool:
        fix = decode_gps_fix_type(getattr(msg, "fix_type", None))
        self.state.gps_fix_type = fix

        sats = getattr(msg, "satellites_visible", None)
        if _is_strict_int(sats) and 0 <= sats <= 64:
            self.state.gps_satellites = sats
        else:
            # Clear stale satellite count if absent, unknown (255), or out of schema range.
            self.state.gps_satellites = None

        self.state.last_gps_raw_at = now_mono
        return True

    def _handle_sys_status(self, msg: Any, now_mono: float) -> bool:
        updated = False
        remaining = getattr(msg, "battery_remaining", None)
        if _is_strict_int(remaining) and 0 <= remaining <= 100:
            self.state.battery_pct = float(remaining)
            self.state.last_battery_at = now_mono
            self.state.battery_pct_source = "SYS_STATUS"
            updated = True
        elif (
            _is_strict_int(remaining)
            and remaining == -1
            and self.state.battery_pct_source == "SYS_STATUS"
        ):
            self.state.battery_pct = None
            self.state.last_battery_at = None
            self.state.battery_pct_source = None

        voltage_mv = getattr(msg, "voltage_battery", None)
        if _is_strict_int(voltage_mv) and 0 < voltage_mv < _UINT16_MAX:
            self.state.battery_voltage_v = float(voltage_mv) / 1000.0
            self.state.last_voltage_at = now_mono
            self.state.battery_voltage_source = "SYS_STATUS"
            updated = True
        elif (
            _is_strict_int(voltage_mv)
            and voltage_mv in (0, _UINT16_MAX)
            and self.state.battery_voltage_source == "SYS_STATUS"
        ):
            self.state.battery_voltage_v = None
            self.state.last_voltage_at = None
            self.state.battery_voltage_source = None
        return updated

    def _handle_battery_status(self, msg: Any, now_mono: float) -> bool:
        battery_id = getattr(msg, "id", 0)
        if not _is_strict_int(battery_id) or battery_id != 0:
            return False

        updated = False
        remaining = getattr(msg, "battery_remaining", None)
        if _is_strict_int(remaining) and 0 <= remaining <= 100:
            self.state.battery_pct = float(remaining)
            self.state.last_battery_at = now_mono
            self.state.battery_pct_source = "BATTERY_STATUS"
            updated = True
        elif (
            _is_strict_int(remaining)
            and remaining == -1
            and self.state.battery_pct_source == "BATTERY_STATUS"
        ):
            self.state.battery_pct = None
            self.state.last_battery_at = None
            self.state.battery_pct_source = None

        voltages = getattr(msg, "voltages", None)
        if isinstance(voltages, (list, tuple)):
            valid_cells = [
                float(v) for v in voltages if _is_finite_number(v) and 0 < float(v) < _UINT16_MAX
            ]
            if valid_cells:
                all_base_valid = (
                    len(voltages) >= _BATTERY_BASE_CELL_COUNT
                    and len(valid_cells) >= _BATTERY_BASE_CELL_COUNT
                    and all(
                        _is_finite_number(v) and 0 < float(v) < _UINT16_MAX
                        for v in voltages[:_BATTERY_BASE_CELL_COUNT]
                    )
                )
                if all_base_valid:
                    voltages_ext = getattr(msg, "voltages_ext", None)
                    if isinstance(voltages_ext, (list, tuple)):
                        valid_cells.extend(
                            float(v)
                            for v in voltages_ext
                            if _is_finite_number(v) and 0 < float(v) < _UINT16_MAX
                        )
                self.state.battery_voltage_v = sum(valid_cells) / 1000.0
                self.state.last_voltage_at = now_mono
                self.state.battery_voltage_source = "BATTERY_STATUS"
                updated = True
            elif self.state.battery_voltage_source == "BATTERY_STATUS":
                self.state.battery_voltage_v = None
                self.state.last_voltage_at = None
                self.state.battery_voltage_source = None
        return updated

    def _is_fresh(self, timestamp: float | None, now_mono: float) -> bool:
        return timestamp is not None and (now_mono - timestamp) <= self._max_state_age_seconds

    def _handle_vfr_hud(self, msg: Any, now_mono: float) -> bool:
        updated = False
        if not self._is_fresh(self.state.last_global_kinematics_at, now_mono):
            kin_updated = False
            gs = getattr(msg, "groundspeed", None)
            if _is_finite_number(gs) and float(gs) >= 0.0:
                self.state.ground_speed_mps = float(gs)
                kin_updated = True
                updated = True
            climb = getattr(msg, "climb", None)
            if _is_finite_number(climb):
                self.state.vertical_speed_mps = float(climb)
                kin_updated = True
                updated = True
            if kin_updated:
                self.state.last_vfr_kinematics_at = now_mono

        if not self._is_fresh(self.state.last_global_heading_at, now_mono):
            hdg = getattr(msg, "heading", None)
            if _is_finite_number(hdg) and 0.0 <= float(hdg) <= 360.0:
                self.state.heading_deg = float(hdg) % 360.0
                self.state.last_vfr_heading_at = now_mono
                updated = True
            elif hdg is not None:
                self.state.heading_deg = None
                self.state.last_vfr_heading_at = None
        return updated

    def build_payload(
        self,
        *,
        max_state_age_seconds: float | None = None,
        now_mono: float | None = None,
        recorded_at: datetime | None = None,
    ) -> tuple[int, dict[str, Any]] | None:
        """Build an AeroFleet TelemetryIngestRequest payload if fresh valid data exists.

        Returns None when required GPS, GPS fix, or battery data is missing/stale,
        or when the current GLOBAL_POSITION_INT sample was already published.
        """
        st = self.state
        max_age = (
            self._max_state_age_seconds if max_state_age_seconds is None else max_state_age_seconds
        )
        current_mono = self._monotonic() if now_mono is None else now_mono

        if st.position_version == 0 or st.position_version == st.last_sent_position_version:
            return None

        if (
            st.latitude is None
            or st.longitude is None
            or st.altitude_m is None
            or st.last_position_at is None
            or (current_mono - st.last_position_at) > max_age
        ):
            self.stats.incomplete_skips += 1
            return None

        gps_fresh = (
            st.last_gps_raw_at is not None and (current_mono - st.last_gps_raw_at) <= max_age
        )
        if not gps_fresh:
            st.gps_fix_type = None
            st.gps_satellites = None
            self.stats.incomplete_skips += 1
            return None

        if st.gps_fix_type not in _VALID_GPS_FIXES:
            self.stats.incomplete_skips += 1
            return None

        if (
            st.battery_pct is None
            or st.last_battery_at is None
            or (current_mono - st.last_battery_at) > max_age
        ):
            if st.last_battery_at is not None and (current_mono - st.last_battery_at) > max_age:
                st.battery_pct = None
                st.last_battery_at = None
                st.battery_pct_source = None
            self.stats.incomplete_skips += 1
            return None

        voltage_v: float | None = None
        if st.battery_voltage_v is not None:
            if st.last_voltage_at is not None and (current_mono - st.last_voltage_at) <= max_age:
                voltage_v = round(st.battery_voltage_v, 3)
            else:
                st.battery_voltage_v = None
                st.last_voltage_at = None
                st.battery_voltage_source = None

        global_kin_fresh = (
            st.last_global_kinematics_at is not None
            and (current_mono - st.last_global_kinematics_at) <= max_age
        )
        vfr_kin_fresh = (
            st.last_vfr_kinematics_at is not None
            and (current_mono - st.last_vfr_kinematics_at) <= max_age
        )
        if not global_kin_fresh and not vfr_kin_fresh:
            st.ground_speed_mps = None
            st.vertical_speed_mps = None
            st.last_vfr_kinematics_at = None

        global_hdg_fresh = (
            st.last_global_heading_at is not None
            and (current_mono - st.last_global_heading_at) <= max_age
        )
        vfr_hdg_fresh = (
            st.last_vfr_heading_at is not None
            and (current_mono - st.last_vfr_heading_at) <= max_age
        )
        heading_deg: float | None = None
        if st.heading_deg is not None:
            if global_hdg_fresh or vfr_hdg_fresh:
                heading_deg = _normalize_heading_deg(st.heading_deg)
            else:
                st.heading_deg = None
                st.last_vfr_heading_at = None

        flight_mode = st.flight_mode
        armed = st.armed
        if st.last_heartbeat_at is not None and (current_mono - st.last_heartbeat_at) > max_age:
            st.flight_mode = None
            st.armed = None
            flight_mode = None
            armed = None

        captured_at = (
            recorded_at
            if recorded_at is not None
            else (
                st.last_position_recorded_at
                if st.last_position_recorded_at is not None
                else self._utc_now()
            )
        )
        ts = captured_at.astimezone(UTC)
        payload: dict[str, Any] = {
            "recorded_at": ts.isoformat(),
            "latitude": round(st.latitude, 7),
            "longitude": round(st.longitude, 7),
            "altitude_m": round(st.altitude_m, 3),
            "heading_deg": heading_deg,
            "ground_speed_mps": (
                round(st.ground_speed_mps, 3) if st.ground_speed_mps is not None else None
            ),
            "vertical_speed_mps": (
                round(st.vertical_speed_mps, 3) if st.vertical_speed_mps is not None else None
            ),
            "battery_pct": round(st.battery_pct, 2),
            "battery_voltage_v": voltage_v,
            "flight_mode": flight_mode,
            "armed": armed,
            "gps_satellites": st.gps_satellites,
            "gps_fix_type": st.gps_fix_type,
            # MAVLink RADIO_STATUS.rssi is unitless (0..254), not guaranteed dBm.
            "signal_strength_dbm": None,
        }
        return st.position_version, payload

    def mark_position_sent(self, version: int) -> None:
        if version > self.state.last_sent_position_version:
            self.state.last_sent_position_version = version


class MavlinkConnectionLike(Protocol):
    def recv_match(self, *, blocking: bool = True, timeout: float = 0.25) -> Any: ...
    def close(self) -> None: ...


def _default_mavlink_connect(url: str) -> MavlinkConnectionLike:
    from pymavlink import mavutil

    # pymavlink only honors autoreconnect for stream/serial transports, not UDP sockets.
    lowered = url.lower()
    if lowered.startswith(("tcp:", "uds:", "unix:", "serial:")) or url.startswith("/"):
        return mavutil.mavlink_connection(url, autoreconnect=True, source_system=255)
    return mavutil.mavlink_connection(url, source_system=255)


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code < 600


def _is_permanent_rejection_status(status_code: int | None) -> bool:
    return (
        status_code is not None and 400 <= status_code < 500 and status_code not in (401, 403, 429)
    )


def _payload_fingerprint(version: int, payload: dict[str, Any]) -> tuple[int, tuple[Any, ...]]:
    return (
        version,
        tuple(sorted((k, v) for k, v in payload.items() if k != "recorded_at")),
    )


def _is_auth_status(status_code: int | None) -> bool:
    return status_code in (401, 403)


async def _await_shielded(awaitable: Awaitable[Any]) -> Any:
    """Await a task/coroutine to completion even if caller receives repeated cancellations."""
    task = asyncio.ensure_future(awaitable)
    while not task.done():
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


@dataclass(slots=True)
class SendResult:
    succeeded: bool
    status_code: int | None
    retries: int
    retryable_failure: bool
    cancelled: bool = False


class TelemetrySender:
    """Async HTTP client sending MAVLink-derived samples via X-Drone-API-Key."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        ingest_url: str,
        api_key: str,
        max_retries: int,
        retry_base_delay_seconds: float,
        retry_max_delay_seconds: float,
        rng: random.Random | None = None,
    ) -> None:
        self._http = http_client
        self._ingest_url = ingest_url
        self._api_key = api_key
        self._max_retries = max_retries
        self._base_delay = retry_base_delay_seconds
        self._max_delay = retry_max_delay_seconds
        self._rng = rng if rng is not None else random.Random()  # noqa: S311

    def _backoff(self, attempt: int, *, retry_after: float | None = None) -> float:
        exp_delay = self._base_delay * (2**attempt)
        jitter = self._rng.uniform(0.0, self._base_delay * 0.25)
        computed = min(self._max_delay, exp_delay + jitter)
        if retry_after is not None:
            return min(self._max_delay, max(computed, retry_after))
        return computed

    async def send(self, payload: dict[str, Any], *, stop_event: asyncio.Event) -> SendResult:
        headers = {"X-Drone-API-Key": self._api_key}
        retries = 0
        last_status: int | None = None
        last_error: str | None = None

        for attempt in range(self._max_retries + 1):
            retry_after: float | None = None
            try:
                response = await self._http.post(self._ingest_url, json=payload, headers=headers)
                last_status = response.status_code
                if 200 <= response.status_code < 300:
                    return SendResult(
                        succeeded=True,
                        status_code=last_status,
                        retries=retries,
                        retryable_failure=False,
                    )
                if not _is_retryable_status(response.status_code):
                    logger.error(
                        "Non-retryable HTTP %d submitting PX4 telemetry (not retrying).",
                        response.status_code,
                    )
                    return SendResult(
                        succeeded=False,
                        status_code=last_status,
                        retries=retries,
                        retryable_failure=False,
                    )
                retry_after = _parse_retry_after_seconds(response.headers.get("Retry-After"))
                last_error = f"HTTP {response.status_code}"
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_status = None
                last_error = type(exc).__name__

            if attempt >= self._max_retries:
                break

            delay = self._backoff(attempt, retry_after=retry_after)
            logger.warning(
                "Transient ingest error (%s); retry %d/%d in %.2fs.",
                last_error,
                retries + 1,
                self._max_retries,
                delay,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
                return SendResult(
                    succeeded=False,
                    status_code=last_status,
                    retries=retries,
                    retryable_failure=False,
                    cancelled=True,
                )
            except TimeoutError:
                retries += 1

        logger.error(
            "Exhausted %d retries submitting PX4 telemetry (%s).", self._max_retries, last_error
        )
        return SendResult(
            succeeded=False,
            status_code=last_status,
            retries=retries,
            retryable_failure=True,
        )


@dataclass(slots=True)
class MavlinkBridge:
    """Lifecycle controller bridging one MAVLink vehicle stream to AeroFleet REST API."""

    settings: BridgeSettings
    connect_fn: Callable[[str], MavlinkConnectionLike] = _default_mavlink_connect
    http_client: httpx.AsyncClient | None = None
    monotonic_fn: Callable[[], float] = time.monotonic
    stats: BridgeStats = field(default_factory=BridgeStats)

    def _reconnect_delay(self, attempt: int, rng: random.Random) -> float:
        exp_delay = self.settings.px4_reconnect_base_delay_seconds * (2 ** min(attempt, 8))
        jitter = rng.uniform(0.0, self.settings.px4_reconnect_base_delay_seconds * 0.25)
        return min(self.settings.px4_reconnect_max_delay_seconds, exp_delay + jitter)

    async def _sleep_or_stop(self, delay: float, stop_event: asyncio.Event) -> bool:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            return True
        except TimeoutError:
            return False

    async def _close_conn_safely(
        self,
        conn: MavlinkConnectionLike | None,
        active_recv_task: asyncio.Task[Any] | None,
    ) -> None:
        if active_recv_task is not None and not active_recv_task.done():
            with suppress(Exception):
                await _await_shielded(active_recv_task)
        if conn is not None:
            with suppress(Exception):
                await _await_shielded(asyncio.to_thread(conn.close))

    async def _receive_loop(
        self,
        mapper: VehicleTelemetryMapper,
        event: asyncio.Event,
    ) -> None:
        rng = random.Random()  # noqa: S311
        reconnect_attempt = 0
        conn: MavlinkConnectionLike | None = None
        active_connect_task: asyncio.Task[MavlinkConnectionLike] | None = None
        active_recv_task: asyncio.Task[Any] | None = None
        last_message_at = self.monotonic_fn()

        try:
            while not event.is_set():
                if conn is None:
                    active_connect_task = asyncio.create_task(
                        asyncio.to_thread(self.connect_fn, self.settings.px4_mavlink_url)
                    )
                    try:
                        conn = await asyncio.shield(active_connect_task)
                        active_connect_task = None
                        last_message_at = self.monotonic_fn()
                        if reconnect_attempt > 0:
                            self.stats.reconnects += 1
                            logger.info("Reconnected to MAVLink endpoint.")
                        else:
                            logger.info("MAVLink socket opened; waiting for vehicle telemetry.")
                        reconnect_attempt = 0
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        active_connect_task = None
                        if event.is_set():
                            break
                        delay = self._reconnect_delay(reconnect_attempt, rng)
                        reconnect_attempt += 1
                        logger.warning(
                            "Failed to connect to MAVLink (%s); retrying in %.2fs.",
                            type(exc).__name__,
                            delay,
                        )
                        if await self._sleep_or_stop(delay, event):
                            break
                        continue

                active_recv_task = asyncio.create_task(
                    asyncio.to_thread(conn.recv_match, blocking=True, timeout=0.25)
                )
                try:
                    msg = await asyncio.shield(active_recv_task)
                    active_recv_task = None
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    active_recv_task = None
                    logger.warning("MAVLink receive error (%s); closing link.", type(exc).__name__)
                    await self._close_conn_safely(conn, None)
                    conn = None
                    if event.is_set():
                        break
                    delay = self._reconnect_delay(reconnect_attempt, rng)
                    reconnect_attempt += 1
                    if await self._sleep_or_stop(delay, event):
                        break
                    continue

                if event.is_set():
                    break

                now_mono = self.monotonic_fn()
                valid_rx = False
                if msg is not None:
                    prev_rx = self.stats.messages_received
                    mapper.apply_message(msg)
                    valid_rx = self.stats.messages_received > prev_rx

                if valid_rx:
                    last_message_at = now_mono
                    continue

                if (now_mono - last_message_at) >= self.settings.px4_connection_timeout_seconds:
                    logger.warning(
                        "No valid target MAVLink traffic for %.1fs; reconnecting.",
                        self.settings.px4_connection_timeout_seconds,
                    )
                    await self._close_conn_safely(conn, None)
                    conn = None
                    delay = self._reconnect_delay(reconnect_attempt, rng)
                    reconnect_attempt += 1
                    if await self._sleep_or_stop(delay, event):
                        break
        finally:
            if active_connect_task is not None and not active_connect_task.done():
                late_conn: MavlinkConnectionLike | None = None
                with suppress(Exception):
                    late_conn = await _await_shielded(active_connect_task)
                if late_conn is not None and conn is None:
                    conn = late_conn
            await self._close_conn_safely(conn, active_recv_task)

    async def _publish_loop(
        self,
        mapper: VehicleTelemetryMapper,
        sender: TelemetrySender,
        event: asyncio.Event,
    ) -> None:
        consecutive_auth_failures = 0
        last_rejected_fingerprint: tuple[int, tuple[Any, ...]] | None = None
        interval = self.settings.px4_send_interval_seconds
        max_auth_failures = self.settings.px4_max_consecutive_auth_failures

        while not event.is_set():
            now_mono = self.monotonic_fn()
            built = mapper.build_payload(now_mono=now_mono)
            if built is not None:
                version, payload = built
                fingerprint = _payload_fingerprint(version, payload)
                if fingerprint == last_rejected_fingerprint:
                    if await self._sleep_or_stop(interval, event):
                        break
                    continue

                result = await sender.send(payload, stop_event=event)
                self.stats.retries += result.retries
                if result.succeeded:
                    mapper.mark_position_sent(version)
                    consecutive_auth_failures = 0
                    last_rejected_fingerprint = None
                    self.stats.sent_ok += 1
                    logger.debug(
                        "Submitted telemetry (v=%d, lat=%.6f, lon=%.6f, alt=%.1f, batt=%.1f).",
                        version,
                        payload["latitude"],
                        payload["longitude"],
                        payload["altitude_m"],
                        payload["battery_pct"],
                    )
                elif not result.cancelled:
                    if result.retryable_failure:
                        # Do not reset consecutive_auth_failures on non-2xx outcomes.
                        self.stats.sent_failed_retryable += 1
                    else:
                        self.stats.sent_failed_non_retryable += 1
                        if _is_auth_status(result.status_code):
                            self.stats.auth_failures += 1
                            consecutive_auth_failures += 1
                            if consecutive_auth_failures >= max_auth_failures:
                                logger.error(
                                    "Stopping bridge after %d consecutive HTTP 401/403 responses; "
                                    "verify PX4_DRONE_ID and PX4_DRONE_API_KEY.",
                                    consecutive_auth_failures,
                                )
                                event.set()
                                break
                            if await self._sleep_or_stop(
                                self.settings.px4_retry_max_delay_seconds, event
                            ):
                                break
                            continue
                        if _is_permanent_rejection_status(result.status_code):
                            # Suppress repeating the exact same rejected payload for this version;
                            # a newer position version or updated payload fields will be sent.
                            last_rejected_fingerprint = fingerprint

            if await self._sleep_or_stop(interval, event):
                break

    async def _duration_watchdog(self, duration_seconds: float, event: asyncio.Event) -> None:
        if not await self._sleep_or_stop(duration_seconds, event):
            logger.info("Configured duration (%.1fs) reached; shutting down.", duration_seconds)
            event.set()

    async def run(self, *, stop_event: asyncio.Event | None = None) -> BridgeStats:
        """Run receiver and publisher tasks concurrently until stop_event or duration elapses."""
        event = stop_event if stop_event is not None else asyncio.Event()
        owns_client = self.http_client is None
        client = (
            self.http_client
            if self.http_client is not None
            else httpx.AsyncClient(
                timeout=httpx.Timeout(self.settings.px4_http_timeout_seconds),
                trust_env=False,
            )
        )
        sender = TelemetrySender(
            client,
            ingest_url=self.settings.ingest_url,
            api_key=self.settings.px4_drone_api_key.get_secret_value(),
            max_retries=self.settings.px4_max_retries,
            retry_base_delay_seconds=self.settings.px4_retry_base_delay_seconds,
            retry_max_delay_seconds=self.settings.px4_retry_max_delay_seconds,
        )
        mapper = VehicleTelemetryMapper(
            target_system=self.settings.px4_target_system,
            use_relative_altitude=self.settings.px4_use_relative_altitude,
            max_state_age_seconds=self.settings.px4_max_state_age_seconds,
            monotonic_fn=self.monotonic_fn,
            stats=self.stats,
        )

        logger.info(
            "Starting PX4 MAVLink bridge (drone_id=%s, mavlink=%s, target_system=%d).",
            self.settings.px4_drone_id,
            self.settings.px4_mavlink_url,
            self.settings.px4_target_system,
        )

        rx_task = asyncio.create_task(self._receive_loop(mapper, event), name="px4-mavlink-rx")
        pub_task = asyncio.create_task(
            self._publish_loop(mapper, sender, event), name="px4-http-pub"
        )
        watchdog_task: asyncio.Task[None] | None = None
        if self.settings.px4_duration_seconds > 0:
            watchdog_task = asyncio.create_task(
                self._duration_watchdog(self.settings.px4_duration_seconds, event),
                name="px4-duration-watchdog",
            )
        managed_tasks = [t for t in (rx_task, pub_task, watchdog_task) if t is not None]

        try:
            await asyncio.gather(*managed_tasks)
        except asyncio.CancelledError:
            event.set()
            for task in managed_tasks:
                if not task.done():
                    task.cancel()
            with suppress(Exception):
                await _await_shielded(asyncio.gather(*managed_tasks, return_exceptions=True))
            raise
        finally:
            event.set()
            for task in managed_tasks:
                if not task.done():
                    task.cancel()
            with suppress(Exception):
                await _await_shielded(asyncio.gather(*managed_tasks, return_exceptions=True))
            if owns_client:
                with suppress(Exception):
                    await _await_shielded(client.aclose())
            logger.info(
                "Bridge stopped (rx=%d, malformed=%d, dup_skip=%d, ooo_skip=%d, "
                "incomplete_skip=%d, sent_ok=%d, retry_fail=%d, non_retry_fail=%d, "
                "auth_fail=%d, retries=%d, reconnects=%d).",
                self.stats.messages_received,
                self.stats.malformed_messages,
                self.stats.duplicate_positions_skipped,
                self.stats.out_of_order_positions_skipped,
                self.stats.incomplete_skips,
                self.stats.sent_ok,
                self.stats.sent_failed_retryable,
                self.stats.sent_failed_non_retryable,
                self.stats.auth_failures,
                self.stats.retries,
                self.stats.reconnects,
            )
        return self.stats


def _install_signal_handlers(stop_event: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
    def _handle_signal(_signum: int, _frame: object) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError, ValueError):
            signal.signal(sig, _handle_signal)


async def _async_main() -> None:
    settings = get_settings()
    configure_logging(
        level=settings.px4_log_level,
        extra_secrets=(settings.px4_drone_api_key.get_secret_value(),),
    )
    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event, asyncio.get_running_loop())
    await MavlinkBridge(settings=settings).run(stop_event=stop_event)


def main() -> None:
    """CLI entrypoint for `python -m mavlink_bridge`."""
    with suppress(KeyboardInterrupt):
        asyncio.run(_async_main())


if __name__ == "__main__":
    main()
