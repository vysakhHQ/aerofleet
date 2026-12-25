import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AppEnvConfig } from "../config/env";
import { useFleetTelemetry } from "../state/useFleetTelemetry";

const TEST_CONFIG: AppEnvConfig = {
  apiBaseUrl: "",
  apiV1Prefix: "/api/v1",
  wsUrl: "ws://testserver/api/v1/ws/telemetry",
  onlineThresholdMs: 10_000,
  staleThresholdMs: 30_000,
  maxHistoryPoints: 120,
};

class ControlledWebSocket {
  static instances: ControlledWebSocket[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  readyState = 0;
  closed = false;

  constructor() {
    ControlledWebSocket.instances.push(this);
  }

  send() {}

  close() {
    this.closed = true;
    this.readyState = 3;
    this.onclose?.({ code: 1000, reason: "" } as CloseEvent);
  }

  triggerOpen() {
    this.readyState = 1;
    this.onopen?.({} as Event);
  }

  triggerClose(code = 1006) {
    this.readyState = 3;
    this.onclose?.({ code, reason: "" } as CloseEvent);
  }
}

function makeDrone() {
  const now = new Date().toISOString();
  return {
    id: "d1",
    owner_id: "u1",
    name: "Atlas-01",
    serial_number: "AF-0001",
    model: "PX4-X500",
    status: "offline",
    api_key_prefix: "aabbccddeeff",
    api_key_created_at: now,
    api_key_revoked_at: null,
    last_seen_at: now,
    created_at: now,
    updated_at: now,
  };
}

function okResponse(payload: unknown): Response {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("useFleetTelemetry snapshot recovery", () => {
  beforeEach(() => {
    ControlledWebSocket.instances = [];
    vi.stubGlobal("WebSocket", ControlledWebSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("recovers initial snapshot on first successful WS open after a transient failure", async () => {
    let dronesCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/drones?")) {
        dronesCalls += 1;
        if (dronesCalls === 1) {
          return Promise.reject(new TypeError("Network down"));
        }
        return Promise.resolve(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 100, offset: 0 }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useFleetTelemetry(TEST_CONFIG));

    await waitFor(() => {
      expect(result.current.state.loadState).toBe("error");
      expect(ControlledWebSocket.instances).toHaveLength(1);
    });
    expect(dronesCalls).toBe(1);

    await act(async () => {
      ControlledWebSocket.instances[0].triggerOpen();
    });

    await waitFor(() => {
      expect(result.current.state.loadState).toBe("ready");
      expect(result.current.state.droneOrder).toEqual(["d1"]);
      expect(result.current.state.connectionState).toBe("connected");
    });
    expect(dronesCalls).toBe(2);
    expect(ControlledWebSocket.instances).toHaveLength(1);
  });

  it("does not refetch on first WS open when the initial snapshot already succeeded", async () => {
    let dronesCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/drones?")) {
        dronesCalls += 1;
        return Promise.resolve(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 100, offset: 0 }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useFleetTelemetry(TEST_CONFIG));

    await waitFor(() => {
      expect(result.current.state.loadState).toBe("ready");
      expect(ControlledWebSocket.instances).toHaveLength(1);
    });
    expect(dronesCalls).toBe(1);

    await act(async () => {
      ControlledWebSocket.instances[0].triggerOpen();
    });

    expect(result.current.state.connectionState).toBe("connected");
    expect(dronesCalls).toBe(1);
    expect(ControlledWebSocket.instances).toHaveLength(1);
  });

  it("still triggers REST resynchronization on subsequent WS reconnection", async () => {
    vi.useFakeTimers();
    let dronesCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/drones?")) {
        dronesCalls += 1;
        return Promise.resolve(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 100, offset: 0 }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderHook(() => useFleetTelemetry(TEST_CONFIG));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(dronesCalls).toBe(1);
    expect(ControlledWebSocket.instances).toHaveLength(1);

    await act(async () => {
      ControlledWebSocket.instances[0].triggerOpen();
    });
    expect(dronesCalls).toBe(1);

    await act(async () => {
      ControlledWebSocket.instances[0].triggerClose(1006);
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(ControlledWebSocket.instances).toHaveLength(2);

    await act(async () => {
      ControlledWebSocket.instances[1].triggerOpen();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(dronesCalls).toBe(2);
  });

  it("prevents overlapping snapshot requests and cleans up safely under StrictMode", async () => {
    let resolveFirst!: (resp: Response) => void;
    let dronesCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/drones?")) {
        dronesCalls += 1;
        if (dronesCalls === 1) {
          return new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          });
        }
        return Promise.resolve(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 100, offset: 0 }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result, unmount } = renderHook(() => useFleetTelemetry(TEST_CONFIG), {
      reactStrictMode: true,
    });

    await waitFor(() => {
      expect(result.current.state.loadState).toBe("ready");
    });

    // StrictMode aborted mount 1's request and completed mount 2's cleanly with 1 active socket.
    expect(dronesCalls).toBe(2);
    expect(ControlledWebSocket.instances).toHaveLength(1);
    const activeSocket = ControlledWebSocket.instances[0];

    // Confirm overlapping manual refresh while in flight is suppressed.
    let resolveRefresh!: (resp: Response) => void;
    let refreshDroneCalls = 0;
    fetchMock.mockImplementationOnce((input: string) => {
      if (input.includes("/drones?")) {
        refreshDroneCalls += 1;
      }
      return new Promise<Response>((resolve) => {
        resolveRefresh = resolve;
      });
    });
    act(() => {
      result.current.refresh();
      result.current.refresh();
    });
    expect(refreshDroneCalls).toBe(1);
    expect(dronesCalls).toBe(2);

    await act(async () => {
      resolveFirst(okResponse({ items: [], total: 0, limit: 200, offset: 0 }));
      resolveRefresh(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
    });

    unmount();
    expect(activeSocket.closed).toBe(true);
  });

  it("handles live alert.updated events, unauthorized callback without loops, and enabled=false cleanup", async () => {
    const nowIso = new Date().toISOString();
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/drones?")) {
        return Promise.resolve(okResponse({ items: [makeDrone()], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(okResponse({ items: [], total: 0, limit: 100, offset: 0 }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const onUnauthorized = vi.fn();

    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) =>
        useFleetTelemetry(TEST_CONFIG, { enabled, onUnauthorized }),
      { initialProps: { enabled: true } },
    );

    await waitFor(() => {
      expect(result.current.state.loadState).toBe("ready");
      expect(ControlledWebSocket.instances).toHaveLength(1);
    });
    const ws = ControlledWebSocket.instances[0];

    await act(async () => {
      ws.triggerOpen();
      ws.onmessage?.({
        data: JSON.stringify({
          type: "alert.updated",
          drone_id: "d1",
          alert: {
            id: "live-a1",
            drone_id: "d1",
            telemetry_id: 1,
            alert_type: "offline",
            severity: "warning",
            message: "Drone offline",
            acknowledged: false,
            acknowledged_by: null,
            acknowledged_at: null,
            created_at: nowIso,
            resolved_at: null,
          },
        }),
      } as MessageEvent);
    });
    expect(result.current.state.alerts).toHaveLength(1);
    expect(result.current.state.alerts[0].id).toBe("live-a1");

    // Flipping enabled=false (logout) disposes WS and clears fleet state.
    rerender({ enabled: false });
    await waitFor(() => {
      expect(ws.closed).toBe(true);
      expect(result.current.state.droneOrder).toEqual([]);
      expect(result.current.state.alerts).toEqual([]);
    });

    // Unauthorized snapshot triggers onUnauthorized once and never opens WS.
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          error: { code: "authentication_failed", message: "Authentication required." },
          request_id: "req-unauth",
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      ),
    );
    rerender({ enabled: true });
    await waitFor(() => {
      expect(onUnauthorized).toHaveBeenCalledTimes(1);
    });
    expect(ControlledWebSocket.instances).toHaveLength(1);
  });
});
