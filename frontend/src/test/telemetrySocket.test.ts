import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TelemetrySocketClient, type SocketLike } from "../services/telemetrySocket";
import type { ConnectionState } from "../types/api";

class FakeSocket implements SocketLike {
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  readyState = 0;
  sent: string[] = [];
  closed = false;

  send(data: string): void {
    this.sent.push(data);
  }

  close(code = 1000, reason = ""): void {
    this.closed = true;
    this.readyState = 3;
    this.onclose?.({ code, reason } as CloseEvent);
  }

  triggerOpen(): void {
    this.readyState = 1;
    this.onopen?.({} as Event);
  }

  triggerMessage(data: string): void {
    this.onmessage?.({ data } as MessageEvent);
  }

  triggerClose(code = 1006): void {
    this.readyState = 3;
    this.onclose?.({ code, reason: "" } as CloseEvent);
  }
}

describe("TelemetrySocketClient", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("connects, parses telemetry.updated, ignores invalid JSON, and triggers resync on reconnect", () => {
    const sockets: FakeSocket[] = [];
    const states: ConnectionState[] = [];
    const receivedIds: number[] = [];
    let reconnectResyncs = 0;

    const client = new TelemetrySocketClient({
      url: "ws://test/api/v1/ws/telemetry",
      onTelemetry: (ev) => receivedIds.push(ev.telemetry.id),
      onStateChange: (s) => states.push(s),
      onReconnectOpen: () => {
        reconnectResyncs += 1;
      },
      baseDelayMs: 100,
      maxDelayMs: 400,
      random: () => 0,
      createSocket: () => {
        const ws = new FakeSocket();
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    client.connect(); // duplicate connect call must be ignored
    expect(sockets).toHaveLength(1);

    sockets[0].triggerOpen();
    sockets[0].triggerMessage("not-json");
    sockets[0].triggerMessage(JSON.stringify({ type: "pong" }));
    sockets[0].triggerMessage(
      JSON.stringify({
        type: "telemetry.updated",
        drone_id: "d1",
        last_seen_at: "2026-12-25T07:00:01Z",
        telemetry: {
          id: 42,
          drone_id: "d1",
          recorded_at: "2026-12-25T07:00:01Z",
          received_at: "2026-12-25T07:00:01Z",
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
          gps_satellites: 14,
          gps_fix_type: "RTK_FIXED",
          signal_strength_dbm: -55,
        },
      }),
    );

    expect(receivedIds).toEqual([42]);
    expect(reconnectResyncs).toBe(0);

    sockets[0].triggerClose(1006);
    vi.advanceTimersByTime(100);
    expect(sockets).toHaveLength(2);

    sockets[1].triggerOpen();
    expect(reconnectResyncs).toBe(1);
    expect(states).toContain("reconnecting");

    client.dispose();
  });

  it("halts reconnection immediately on auth rejection close code 4401", () => {
    const sockets: FakeSocket[] = [];
    const states: ConnectionState[] = [];

    const client = new TelemetrySocketClient({
      url: "ws://test/api/v1/ws/telemetry",
      onTelemetry: () => {},
      onStateChange: (s) => states.push(s),
      baseDelayMs: 50,
      maxDelayMs: 200,
      createSocket: () => {
        const ws = new FakeSocket();
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0].triggerClose(4401);
    vi.advanceTimersByTime(5_000);

    expect(sockets).toHaveLength(1);
    expect(states[states.length - 1]).toBe("unauthorized");
    client.dispose();
  });

  it("probes REST auth when handshake closes before opening (masked 1006) and stops if unauthorized", async () => {
    const sockets: FakeSocket[] = [];
    const states: ConnectionState[] = [];
    const verifyAuth = vi.fn().mockResolvedValue(false);

    const client = new TelemetrySocketClient({
      url: "ws://test/api/v1/ws/telemetry",
      onTelemetry: () => {},
      onStateChange: (s) => states.push(s),
      verifyAuthOnHandshakeFailure: verifyAuth,
      baseDelayMs: 50,
      maxDelayMs: 200,
      createSocket: () => {
        const ws = new FakeSocket();
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0].triggerClose(1006);
    await vi.runAllTimersAsync();

    expect(verifyAuth).toHaveBeenCalledTimes(1);
    expect(sockets).toHaveLength(1);
    expect(states[states.length - 1]).toBe("unauthorized");
    client.dispose();
  });

  it("cancels pending timers and closes socket cleanly on dispose (StrictMode safety)", () => {
    const sockets: FakeSocket[] = [];
    const client = new TelemetrySocketClient({
      url: "ws://test/api/v1/ws/telemetry",
      onTelemetry: () => {},
      onStateChange: () => {},
      baseDelayMs: 100,
      maxDelayMs: 500,
      createSocket: () => {
        const ws = new FakeSocket();
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0].triggerOpen();
    sockets[0].triggerClose(1006);
    client.dispose();
    vi.advanceTimersByTime(10_000);

    expect(sockets).toHaveLength(1);
  });

  it("parses valid alert.updated events and ignores malformed payloads", () => {
    const sockets: FakeSocket[] = [];
    const alerts: string[] = [];

    const client = new TelemetrySocketClient({
      url: "ws://test/api/v1/ws/telemetry",
      onTelemetry: () => {},
      onAlert: (ev) => alerts.push(`${ev.alert.id}:${ev.alert.severity}`),
      onStateChange: () => {},
      createSocket: () => {
        const ws = new FakeSocket();
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0].triggerOpen();
    sockets[0].triggerMessage(JSON.stringify({ type: "alert.updated", drone_id: "d1" }));
    sockets[0].triggerMessage(
      JSON.stringify({
        type: "alert.updated",
        drone_id: "d1",
        alert: {
          id: "a-1",
          drone_id: "d1",
          telemetry_id: 9,
          alert_type: "low_battery",
          severity: "critical",
          message: "Battery critical",
          acknowledged: false,
          acknowledged_by: null,
          acknowledged_at: null,
          created_at: "2026-12-25T07:00:05Z",
          resolved_at: null,
        },
      }),
    );

    expect(alerts).toEqual(["a-1:critical"]);
    client.dispose();
  });
});
