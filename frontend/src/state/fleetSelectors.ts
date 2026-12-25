import type { AppEnvConfig } from "../config/env";
import type { DroneResponse, LiveLinkStatus, TelemetryResponse } from "../types/api";
import type { FleetState } from "./fleetReducer";

export interface FleetSummaryMetrics {
  totalDrones: number;
  onlineCount: number;
  activeFlightCount: number;
  staleCount: number;
  offlineCount: number;
  avgBatteryPct: number | null;
  unacknowledgedAlerts: number;
  latestTelemetryAt: string | null;
}

export function hasValidGpsFix(telemetry: TelemetryResponse | undefined): telemetry is TelemetryResponse {
  if (!telemetry) return false;
  if (!Number.isFinite(telemetry.latitude) || !Number.isFinite(telemetry.longitude)) return false;
  if (telemetry.latitude < -90 || telemetry.latitude > 90) return false;
  if (telemetry.longitude < -180 || telemetry.longitude > 180) return false;
  if (telemetry.gps_fix_type === "NO_FIX") return false;
  // Treat exact (0, 0) with 0 satellites as missing GPS fix rather than Null Island.
  if (telemetry.latitude === 0 && telemetry.longitude === 0 && telemetry.gps_satellites === 0) {
    return false;
  }
  return true;
}

export function getTelemetryAgeMs(
  drone: DroneResponse,
  telemetry: TelemetryResponse | undefined,
  nowMs: number,
): number | null {
  const ref = telemetry?.received_at ?? drone.last_seen_at;
  if (!ref) return null;
  const parsed = Date.parse(ref);
  if (!Number.isFinite(parsed)) return null;
  return Math.max(0, nowMs - parsed);
}

export function computeLiveLinkStatus(
  drone: DroneResponse,
  telemetry: TelemetryResponse | undefined,
  nowMs: number,
  config: Pick<AppEnvConfig, "onlineThresholdMs" | "staleThresholdMs">,
): LiveLinkStatus {
  const ageMs = getTelemetryAgeMs(drone, telemetry, nowMs);
  if (ageMs === null || ageMs > config.staleThresholdMs) {
    return "offline";
  }
  if (ageMs > config.onlineThresholdMs) {
    return "stale";
  }
  if (telemetry?.armed === true) {
    return "active_flight";
  }
  return "online";
}

export function selectFilteredDrones(state: FleetState): DroneResponse[] {
  const q = state.searchQuery.trim().toLowerCase();
  const list = state.droneOrder.map((id) => state.drones[id]).filter(Boolean);
  if (!q) return list;
  return list.filter(
    (drone) =>
      drone.name.toLowerCase().includes(q) ||
      drone.serial_number.toLowerCase().includes(q) ||
      (drone.model?.toLowerCase().includes(q) ?? false),
  );
}

export function selectFleetSummary(
  state: FleetState,
  config: Pick<AppEnvConfig, "onlineThresholdMs" | "staleThresholdMs">,
): FleetSummaryMetrics {
  let onlineCount = 0;
  let activeFlightCount = 0;
  let staleCount = 0;
  let offlineCount = 0;
  let batterySum = 0;
  let batteryCount = 0;
  let latestMs = -Infinity;
  let latestTelemetryAt: string | null = null;

  for (const id of state.droneOrder) {
    const drone = state.drones[id];
    if (!drone) continue;
    const telemetry = state.latestTelemetry[id];
    const linkStatus = computeLiveLinkStatus(drone, telemetry, state.nowMs, config);

    if (linkStatus === "active_flight") {
      activeFlightCount += 1;
      onlineCount += 1;
    } else if (linkStatus === "online") {
      onlineCount += 1;
    } else if (linkStatus === "stale") {
      staleCount += 1;
    } else {
      offlineCount += 1;
    }

    if (telemetry) {
      batterySum += telemetry.battery_pct;
      batteryCount += 1;
      const ms = Date.parse(telemetry.received_at);
      if (Number.isFinite(ms) && ms > latestMs) {
        latestMs = ms;
        latestTelemetryAt = telemetry.received_at;
      }
    }
  }

  return {
    totalDrones: state.droneOrder.length,
    onlineCount,
    activeFlightCount,
    staleCount,
    offlineCount,
    avgBatteryPct: batteryCount > 0 ? batterySum / batteryCount : null,
    unacknowledgedAlerts: state.alerts.filter((a) => !a.acknowledged).length,
    latestTelemetryAt,
  };
}
