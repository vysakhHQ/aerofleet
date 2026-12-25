import { describe, expect, it } from "vitest";
import { createInitialFleetState, fleetReducer } from "../state/fleetReducer";
import {
  computeLiveLinkStatus,
  hasValidGpsFix,
  selectFleetSummary,
} from "../state/fleetSelectors";
import type { DroneResponse, TelemetryResponse } from "../types/api";

const THRESHOLDS = { onlineThresholdMs: 10_000, staleThresholdMs: 30_000 };
const BASE_MS = Date.parse("2026-12-25T07:00:00Z");

function drone(id: string, lastSeen: string | null): DroneResponse {
  return {
    id,
    owner_id: "o1",
    name: id,
    serial_number: id,
    model: null,
    status: "offline",
    api_key_prefix: "abcdef012345",
    api_key_created_at: "2026-12-25T06:00:00Z",
    api_key_revoked_at: null,
    last_seen_at: lastSeen,
    created_at: "2026-12-25T06:00:00Z",
    updated_at: "2026-12-25T06:00:00Z",
  };
}

function telemetry(
  id: number,
  droneId: string,
  receivedAt: string,
  overrides: Partial<TelemetryResponse> = {},
): TelemetryResponse {
  return {
    id,
    drone_id: droneId,
    recorded_at: receivedAt,
    received_at: receivedAt,
    latitude: 12.97,
    longitude: 77.59,
    altitude_m: 50,
    heading_deg: 0,
    ground_speed_mps: 5,
    vertical_speed_mps: 0,
    battery_pct: 80,
    battery_voltage_v: 24,
    flight_mode: "AUTO_MISSION",
    armed: true,
    gps_satellites: 12,
    gps_fix_type: "3D_FIX",
    signal_strength_dbm: -60,
    ...overrides,
  };
}

describe("fleetSelectors", () => {
  it("classifies active_flight, online, stale, and offline from telemetry age", () => {
    const tFresh = new Date(BASE_MS - 5_000).toISOString();
    const tStale = new Date(BASE_MS - 15_000).toISOString();
    const tOld = new Date(BASE_MS - 45_000).toISOString();

    expect(
      computeLiveLinkStatus(drone("d1", tFresh), telemetry(1, "d1", tFresh, { armed: true }), BASE_MS, THRESHOLDS),
    ).toBe("active_flight");
    expect(
      computeLiveLinkStatus(drone("d2", tFresh), telemetry(2, "d2", tFresh, { armed: false }), BASE_MS, THRESHOLDS),
    ).toBe("online");
    expect(
      computeLiveLinkStatus(drone("d3", tStale), telemetry(3, "d3", tStale), BASE_MS, THRESHOLDS),
    ).toBe("stale");
    expect(
      computeLiveLinkStatus(drone("d4", tOld), telemetry(4, "d4", tOld), BASE_MS, THRESHOLDS),
    ).toBe("offline");
    expect(computeLiveLinkStatus(drone("d5", null), undefined, BASE_MS, THRESHOLDS)).toBe("offline");
  });

  it("rejects missing GPS fixes and Null Island with zero satellites", () => {
    expect(hasValidGpsFix(undefined)).toBe(false);
    expect(
      hasValidGpsFix(
        telemetry(1, "d1", "2026-12-25T07:00:00Z", {
          latitude: 0,
          longitude: 0,
          gps_satellites: 0,
        }),
      ),
    ).toBe(false);
    expect(
      hasValidGpsFix(telemetry(2, "d1", "2026-12-25T07:00:00Z", { gps_fix_type: "NO_FIX" })),
    ).toBe(false);
    expect(hasValidGpsFix(telemetry(3, "d1", "2026-12-25T07:00:00Z"))).toBe(true);
  });

  it("recalculates summary metrics when clock ticks without new packets", () => {
    const tNow = new Date(BASE_MS).toISOString();
    const initial = fleetReducer(createInitialFleetState(10, BASE_MS), {
      type: "SNAPSHOT_LOADED",
      drones: [drone("d1", tNow), drone("d2", null)],
      historyByDrone: {
        d1: [telemetry(1, "d1", tNow, { battery_pct: 60, armed: true })],
      },
      alerts: [],
      nowMs: BASE_MS + 2_000,
    });

    const freshSummary = selectFleetSummary(initial, THRESHOLDS);
    expect(freshSummary.totalDrones).toBe(2);
    expect(freshSummary.onlineCount).toBe(1);
    expect(freshSummary.activeFlightCount).toBe(1);
    expect(freshSummary.offlineCount).toBe(1);
    expect(freshSummary.avgBatteryPct).toBe(60);

    const aged = fleetReducer(initial, { type: "CLOCK_TICK", nowMs: BASE_MS + 35_000 });
    const agedSummary = selectFleetSummary(aged, THRESHOLDS);
    expect(agedSummary.onlineCount).toBe(0);
    expect(agedSummary.activeFlightCount).toBe(0);
    expect(agedSummary.offlineCount).toBe(2);
  });
});
