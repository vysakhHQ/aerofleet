"""Bounded GPS, attitude, battery, and RF simulation model for five drones."""

import math
import random
from datetime import UTC, datetime

from aerofleet_sim.models import DroneConfig, FlightPhase, MissionPattern, TelemetryPayload

_EARTH_RADIUS_M = 6_371_000.0
_TAKEOFF_RATE_MPS = 3.0
_LANDING_RATE_MPS = 2.5
_MIN_BATTERY_BEFORE_RTL = 22.0
_MIN_BATTERY_FLOOR = 10.0
_RECHARGE_RATE_PCT_PER_SEC = 4.0
_LIPO_6S_EMPTY_V = 19.8
_LIPO_6S_FULL_V = 25.2

_INITIAL_BATTERY_PCT = (98.0, 92.0, 86.0, 80.0, 74.0)
_CRUISE_ALTITUDE_M = (65.0, 80.0, 55.0, 95.0, 70.0)
_BATTERY_DRAIN_PCT_PER_SEC = (0.20, 0.24, 0.22, 0.18, 0.26)
_ANGULAR_SPEED_RAD_PER_SEC = (0.14, 0.12, 0.11, 0.08, 0.10)
_ANCHOR_ANGLES_RAD = (0.0, 1.2566, 2.5133, 3.7699, 5.0265)  # evenly spaced around home


def _offset_meters_to_lat_lon(
    home_lat: float,
    home_lon: float,
    north_m: float,
    east_m: float,
) -> tuple[float, float]:
    """Convert local north/east meter offsets into clamped WGS-84 coordinates."""
    delta_lat = math.degrees(north_m / _EARTH_RADIUS_M)
    lat = max(-90.0, min(90.0, home_lat + delta_lat))
    cos_lat = max(math.cos(math.radians(lat)), 1e-6)
    delta_lon = math.degrees(east_m / (_EARTH_RADIUS_M * cos_lat))
    lon = home_lon + delta_lon
    # Wrap longitude into [-180, 180] cleanly near the antimeridian.
    if lon > 180.0:
        lon -= 360.0
    elif lon < -180.0:
        lon += 360.0
    lon = max(-180.0, min(180.0, lon))
    return lat, lon


def _clamp_heading(heading_deg: float) -> float:
    rounded = round(heading_deg % 360.0, 2)
    return 0.0 if rounded >= 360.0 or rounded < 0.0 else rounded


class DroneFlightSimulator:
    """Produces bounded, physically plausible telemetry samples for a single drone."""

    def __init__(
        self,
        drone: DroneConfig,
        *,
        home_lat: float,
        home_lon: float,
        max_radius_m: float,
        seed: int | None = None,
    ) -> None:
        self._drone = drone
        self._home_lat = home_lat
        self._home_lon = home_lon
        self._max_radius_m = max_radius_m
        self._rng = random.Random(seed)  # noqa: S311 - non-cryptographic simulation jitter

        idx = drone.index - 1
        anchor_angle = _ANCHOR_ANGLES_RAD[idx % len(_ANCHOR_ANGLES_RAD)]
        anchor_dist = max_radius_m * 0.25
        self._anchor_east_m = anchor_dist * math.cos(anchor_angle)
        self._anchor_north_m = anchor_dist * math.sin(anchor_angle)
        self._pattern_radius_m = max_radius_m * 0.50

        self._cruise_alt_m = _CRUISE_ALTITUDE_M[idx % len(_CRUISE_ALTITUDE_M)]
        self._drain_rate = _BATTERY_DRAIN_PCT_PER_SEC[idx % len(_BATTERY_DRAIN_PCT_PER_SEC)]
        self._omega = _ANGULAR_SPEED_RAD_PER_SEC[idx % len(_ANGULAR_SPEED_RAD_PER_SEC)]

        self._phase = FlightPhase.TAKEOFF
        self._mission_time_s = 0.0
        self._east_m, self._north_m = self._pattern_target(0.0)
        self._alt_m = 0.0
        self._heading_deg = _clamp_heading(idx * 72.0)
        self._battery_pct = _INITIAL_BATTERY_PCT[idx % len(_INITIAL_BATTERY_PCT)]
        self._satellites = 14

    def _pattern_target(self, t: float) -> tuple[float, float]:
        r = self._pattern_radius_m
        w = self._omega
        mission = self._drone.mission

        if mission == MissionPattern.ORBIT:
            east = self._anchor_east_m + r * math.cos(w * t)
            north = self._anchor_north_m + r * math.sin(w * t)
        elif mission == MissionPattern.FIGURE_EIGHT:
            east = self._anchor_east_m + r * math.sin(w * t)
            north = self._anchor_north_m + (r * 0.5) * math.sin(2.0 * w * t)
        elif mission == MissionPattern.CORRIDOR:
            east = self._anchor_east_m + r * math.sin(w * t)
            north = self._anchor_north_m + (r * 0.25) * math.cos(0.35 * w * t)
        elif mission == MissionPattern.HOVER_DRIFT:
            drift = r * 0.12
            east = self._anchor_east_m + drift * math.cos(w * t)
            north = self._anchor_north_m + drift * math.sin(0.8 * w * t)
        else:  # PERIMETER (smooth rounded square path)
            phase = (w * t) % (2.0 * math.pi)
            side = phase / (math.pi / 2.0)
            edge = int(side)
            frac = side - edge
            half = r * 0.7
            if edge == 0:
                dx, dy = -half + 2.0 * half * frac, -half
            elif edge == 1:
                dx, dy = half, -half + 2.0 * half * frac
            elif edge == 2:
                dx, dy = half - 2.0 * half * frac, half
            else:
                dx, dy = -half, half - 2.0 * half * frac
            east = self._anchor_east_m + dx
            north = self._anchor_north_m + dy

        # Hard clamp within the configured horizontal radius around home.
        dist = math.hypot(east, north)
        if dist > self._max_radius_m:
            scale = self._max_radius_m / dist
            east *= scale
            north *= scale
        return east, north

    def _flight_mode_label(self) -> str:
        if self._phase == FlightPhase.TAKEOFF:
            return "TAKEOFF"
        if self._phase == FlightPhase.RTL:
            return "RTL"
        if self._phase == FlightPhase.LAND:
            return "LAND"
        if self._phase == FlightPhase.RECHARGING:
            return "STANDBY"
        if self._drone.mission == MissionPattern.HOVER_DRIFT:
            return "POSCTL"
        return "AUTO_MISSION"

    def step(
        self,
        dt_seconds: float,
        *,
        recorded_at: datetime | None = None,
    ) -> TelemetryPayload:
        """Advance state by dt_seconds and return a validated TelemetryPayload."""
        dt = max(0.05, dt_seconds)
        prev_east, prev_north, prev_alt = self._east_m, self._north_m, self._alt_m

        armed = True
        if self._phase == FlightPhase.TAKEOFF:
            self._alt_m = min(self._cruise_alt_m, self._alt_m + _TAKEOFF_RATE_MPS * dt)
            self._battery_pct = max(_MIN_BATTERY_FLOOR, self._battery_pct - self._drain_rate * dt)
            if self._alt_m >= self._cruise_alt_m - 0.1:
                self._phase = FlightPhase.CRUISE
        elif self._phase == FlightPhase.CRUISE:
            self._mission_time_s += dt
            self._east_m, self._north_m = self._pattern_target(self._mission_time_s)
            alt_wave = 5.0 * math.sin(0.25 * self._mission_time_s)
            self._alt_m = max(5.0, min(150.0, self._cruise_alt_m + alt_wave))
            self._battery_pct = max(_MIN_BATTERY_FLOOR, self._battery_pct - self._drain_rate * dt)
            if self._battery_pct <= _MIN_BATTERY_BEFORE_RTL:
                self._phase = FlightPhase.RTL
        elif self._phase == FlightPhase.RTL:
            dx = self._anchor_east_m - self._east_m
            dy = self._anchor_north_m - self._north_m
            dist = math.hypot(dx, dy)
            step_m = 10.0 * dt
            if dist <= step_m or dist < 1.0:
                self._east_m, self._north_m = self._anchor_east_m, self._anchor_north_m
                self._phase = FlightPhase.LAND
            else:
                self._east_m += (dx / dist) * step_m
                self._north_m += (dy / dist) * step_m
            self._battery_pct = max(_MIN_BATTERY_FLOOR, self._battery_pct - self._drain_rate * dt)
        elif self._phase == FlightPhase.LAND:
            self._alt_m = max(0.0, self._alt_m - _LANDING_RATE_MPS * dt)
            self._battery_pct = max(
                _MIN_BATTERY_FLOOR, self._battery_pct - (self._drain_rate * 0.5) * dt
            )
            if self._alt_m <= 0.05:
                self._alt_m = 0.0
                self._phase = FlightPhase.RECHARGING
        else:  # RECHARGING
            armed = False
            self._alt_m = 0.0
            self._battery_pct = min(100.0, self._battery_pct + _RECHARGE_RATE_PCT_PER_SEC * dt)
            if self._battery_pct >= 99.5:
                self._battery_pct = 100.0
                self._phase = FlightPhase.TAKEOFF

        d_east = self._east_m - prev_east
        d_north = self._north_m - prev_north
        d_alt = self._alt_m - prev_alt

        horiz_dist_m = math.hypot(d_east, d_north)
        ground_speed_mps = round(max(0.0, horiz_dist_m / dt), 2)
        vertical_speed_mps = round(d_alt / dt, 2)

        if horiz_dist_m > 0.01:
            self._heading_deg = _clamp_heading(math.degrees(math.atan2(d_east, d_north)))
        elif (
            self._phase == FlightPhase.CRUISE and self._drone.mission == MissionPattern.HOVER_DRIFT
        ):
            self._heading_deg = _clamp_heading(self._heading_deg + 10.0 * dt)

        lat, lon = _offset_meters_to_lat_lon(
            self._home_lat,
            self._home_lon,
            self._north_m,
            self._east_m,
        )

        # Gentle GPS satellite oscillation within [10, 18].
        self._satellites = max(10, min(18, self._satellites + self._rng.choice((-1, 0, 0, 1))))
        gps_fix_type = "RTK_FIXED" if self._satellites >= 14 else "3D_FIX"

        dist_from_home = math.hypot(self._east_m, self._north_m)
        ratio = min(1.0, dist_from_home / self._max_radius_m)
        signal_dbm = -45 - int(ratio * 45) + self._rng.randint(-3, 3)
        signal_dbm = max(-150, min(0, signal_dbm))

        voltage = _LIPO_6S_EMPTY_V + (self._battery_pct / 100.0) * (
            _LIPO_6S_FULL_V - _LIPO_6S_EMPTY_V
        )

        ts = recorded_at.astimezone(UTC) if recorded_at is not None else datetime.now(UTC)

        return TelemetryPayload(
            recorded_at=ts,
            latitude=round(lat, 6),
            longitude=round(lon, 6),
            altitude_m=round(self._alt_m, 2),
            heading_deg=self._heading_deg,
            ground_speed_mps=ground_speed_mps,
            vertical_speed_mps=vertical_speed_mps,
            battery_pct=round(self._battery_pct, 2),
            battery_voltage_v=round(voltage, 2),
            flight_mode=self._flight_mode_label(),
            armed=armed,
            gps_satellites=self._satellites,
            gps_fix_type=gps_fix_type,
            signal_strength_dbm=signal_dbm,
        )
