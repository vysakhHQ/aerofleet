import { describe, expect, it } from "vitest";
import { createInitialFleetState, fleetReducer } from "../state/fleetReducer";
import type { DroneResponse, TelemetryResponse } from "../types/api";

function makeDrone(id: string, name: string, lastSeen: string | null = null): DroneResponse {
  return {
    id,
    owner_id: "owner-1",
    name,
    serial_number: `SN-${name}`,
    model: "PX4-X500",
    status: "offline",
    api_key_prefix: "aabbccddeeff",
    api_key_created_at: "2026-12-25T07:00:00Z",
    api_key_revoked_at: null,
    last_seen_at: lastSeen,
    created_at: "2026-12-25T07:00:00Z",
    updated_at: "2026-12-25T07:00:00Z",
  };
}

function makeTelemetry(
  id: number,
  droneId: string,
  recordedAt: string,
  overrides: Partial<TelemetryResponse> = {},
): TelemetryResponse {
  return {
    id,
    drone_id: droneId,
    recorded_at: recordedAt,
    received_at: recordedAt,
    latitude: 12.9716,
    longitude: 77.5946,
    altitude_m: 60,
    heading_deg: 90,
    ground_speed_mps: 8,
    vertical_speed_mps: 0,
    battery_pct: 90,
    battery_voltage_v: 24.5,
    flight_mode: "AUTO_MISSION",
    armed: true,
    gps_satellites: 14,
    gps_fix_type: "RTK_FIXED",
    signal_strength_dbm: -55,
    ...overrides,
  };
}

describe("fleetReducer", () => {
  it("loads REST snapshot in chronological chart order and selects first drone", () => {
    const drone = makeDrone("d1", "Atlas-01", "2026-12-25T07:00:02Z");
    const t2 = makeTelemetry(2, "d1", "2026-12-25T07:00:02Z", { altitude_m: 62 });
    const t1 = makeTelemetry(1, "d1", "2026-12-25T07:00:01Z", { altitude_m: 60 });

    const next = fleetReducer(createInitialFleetState(120, 1000), {
      type: "SNAPSHOT_LOADED",
      drones: [drone],
      historyByDrone: { d1: [t2, t1] }, // backend returns DESC
      alerts: [],
      nowMs: 2000,
    });

    expect(next.loadState).toBe("ready");
    expect(next.selectedDroneId).toBe("d1");
    expect(next.history.d1.map((t) => t.id)).toEqual([1, 2]);
    expect(next.latestTelemetry.d1.id).toBe(2);
  });

  it("deduplicates repeated telemetry IDs", () => {
    const drone = makeDrone("d1", "Atlas-01", "2026-12-25T07:00:01Z");
    const t1 = makeTelemetry(1, "d1", "2026-12-25T07:00:01Z");

    const loaded = fleetReducer(createInitialFleetState(10, 0), {
      type: "SNAPSHOT_LOADED",
      drones: [drone],
      historyByDrone: { d1: [t1] },
      alerts: [],
      nowMs: 1000,
    });

    const dup = fleetReducer(loaded, {
      type: "TELEMETRY_RECEIVED",
      droneId: "d1",
      lastSeenAt: "2026-12-25T07:00:01Z",
      telemetry: t1,
      nowMs: 2000,
    });

    expect(dup.history.d1).toHaveLength(1);
    expect(dup.latestTelemetry.d1.id).toBe(1);
  });

  it("handles out-of-order telemetry without regressing latestTelemetry or last_seen_at", () => {
    const drone = makeDrone("d1", "Atlas-01", "2026-12-25T07:00:10Z");
    const newer = makeTelemetry(10, "d1", "2026-12-25T07:00:10Z", {
      latitude: 12.99,
      received_at: "2026-12-25T07:00:10Z",
    });
    const older = makeTelemetry(9, "d1", "2026-12-25T07:00:05Z", {
      latitude: 12.95,
      received_at: "2026-12-25T07:00:05Z",
    });

    const loaded = fleetReducer(createInitialFleetState(10, 0), {
      type: "SNAPSHOT_LOADED",
      drones: [drone],
      historyByDrone: { d1: [newer] },
      alerts: [],
      nowMs: 1000,
    });

    const afterOlder = fleetReducer(loaded, {
      type: "TELEMETRY_RECEIVED",
      droneId: "d1",
      lastSeenAt: "2026-12-25T07:00:05Z",
      telemetry: older,
      nowMs: 2000,
    });

    expect(afterOlder.latestTelemetry.d1.id).toBe(10);
    expect(afterOlder.latestTelemetry.d1.latitude).toBe(12.99);
    expect(afterOlder.drones.d1.last_seen_at).toBe("2026-12-25T07:00:10Z");
    expect(afterOlder.history.d1.map((t) => t.id)).toEqual([9, 10]);
  });

  it("enforces maxHistoryPoints retention limit", () => {
    const drone = makeDrone("d1", "Atlas-01");
    let state = fleetReducer(createInitialFleetState(3, 0), {
      type: "SNAPSHOT_LOADED",
      drones: [drone],
      historyByDrone: { d1: [] },
      alerts: [],
      nowMs: 0,
    });

    for (let i = 1; i <= 5; i += 1) {
      const ts = `2026-12-25T07:00:0${i}Z`;
      state = fleetReducer(state, {
        type: "TELEMETRY_RECEIVED",
        droneId: "d1",
        lastSeenAt: ts,
        telemetry: makeTelemetry(i, "d1", ts),
        nowMs: i * 1000,
      });
    }

    expect(state.history.d1.map((t) => t.id)).toEqual([3, 4, 5]);
    expect(state.latestTelemetry.d1.id).toBe(5);
  });

  it("ignores telemetry for drones absent from the loaded fleet", () => {
    const state = fleetReducer(createInitialFleetState(10, 0), {
      type: "SNAPSHOT_LOADED",
      drones: [makeDrone("d1", "Atlas-01")],
      historyByDrone: {},
      alerts: [],
      nowMs: 0,
    });
    const next = fleetReducer(state, {
      type: "TELEMETRY_RECEIVED",
      droneId: "foreign-drone",
      lastSeenAt: "2026-12-25T07:00:05Z",
      telemetry: makeTelemetry(1, "foreign-drone", "2026-12-25T07:00:05Z"),
      nowMs: 1000,
    });
    expect(next).toBe(state);
  });

  it("handles ALERT_UPDATED upsert, escalation, deduplication, foreign isolation, and RESET_FLEET", () => {
    const drone = makeDrone("d1", "Atlas-01");
    const warning = {
      id: "a1",
      drone_id: "d1",
      telemetry_id: 1,
      alert_type: "low_battery",
      severity: "warning" as const,
      message: "Battery low",
      acknowledged: false,
      acknowledged_by: null,
      acknowledged_at: null,
      created_at: "2026-12-25T07:00:01Z",
      resolved_at: null,
    };
    const newerOffline = {
      ...warning,
      id: "a2",
      alert_type: "offline",
      created_at: "2026-12-25T07:00:10Z",
      message: "Drone offline",
    };

    let state = fleetReducer(createInitialFleetState(10, 0), {
      type: "SNAPSHOT_LOADED",
      drones: [drone],
      historyByDrone: {},
      alerts: [warning, warning], // duplicate in snapshot
      nowMs: 1000,
    });
    expect(state.alerts).toHaveLength(1);

    state = fleetReducer(state, { type: "ALERT_UPDATED", alert: newerOffline });
    expect(state.alerts.map((a) => a.id)).toEqual(["a2", "a1"]);

    const escalated = {
      ...warning,
      severity: "critical" as const,
      message: "Battery critical",
      resolved_at: "2026-12-25T07:00:20Z",
    };
    state = fleetReducer(state, { type: "ALERT_UPDATED", alert: escalated });
    expect(state.alerts).toHaveLength(2);
    expect(state.alerts.find((a) => a.id === "a1")?.severity).toBe("critical");
    expect(state.alerts.find((a) => a.id === "a1")?.resolved_at).toBe("2026-12-25T07:00:20Z");

    // Foreign drone alert ignored
    const foreign = { ...warning, id: "a-foreign", drone_id: "foreign-drone" };
    expect(fleetReducer(state, { type: "ALERT_UPDATED", alert: foreign })).toBe(state);

    // RESET_FLEET wipes all state cleanly on logout
    const reset = fleetReducer(state, { type: "RESET_FLEET", nowMs: 5000 });
    expect(reset.droneOrder).toEqual([]);
    expect(reset.alerts).toEqual([]);
    expect(reset.selectedDroneId).toBeNull();
  });
});
