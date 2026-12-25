import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

// Mock react-leaflet & leaflet map rendering cleanly in jsdom.
vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="mock-map">{children}</div>
  ),
  TileLayer: () => null,
  Marker: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="mock-marker">{children}</div>
  ),
  Polyline: () => null,
  Tooltip: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  useMap: () => ({
    setView: vi.fn(),
    fitBounds: vi.fn(),
    getZoom: () => 14,
  }),
}));

// Keep WebSocket inert in component render tests (tested thoroughly in telemetrySocket.test.ts).
class InertWebSocket {
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  readyState = 1;
  send() {}
  close() {}
  constructor() {
    queueMicrotask(() => this.onopen?.({} as Event));
  }
}

describe("App dashboard states", () => {
  beforeEach(() => {
    vi.stubGlobal("WebSocket", InertWebSocket);
  });

  it("renders unauthorized banner when REST returns 401 and does not loop", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: { code: "authentication_failed", message: "Authentication required." },
            request_id: "r1",
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText(/Operator authorization required/i)).toBeInTheDocument();
    });
    expect(screen.getByTestId("ws-status-pill")).toHaveTextContent("AUTH REQUIRED");
  });

  it("renders fleet roster, drone detail, charts, and alerts acknowledgement", async () => {
    const nowIso = new Date().toISOString();
    const drone = {
      id: "d1",
      owner_id: "u1",
      name: "Atlas-01",
      serial_number: "AF-SIM-0001",
      model: "PX4-X500",
      status: "offline",
      api_key_prefix: "aabbccddeeff",
      api_key_created_at: nowIso,
      api_key_revoked_at: null,
      last_seen_at: nowIso,
      created_at: nowIso,
      updated_at: nowIso,
    };
    const sample = {
      id: 1,
      drone_id: "d1",
      recorded_at: nowIso,
      received_at: nowIso,
      latitude: 12.9716,
      longitude: 77.5946,
      altitude_m: 65.5,
      heading_deg: 90,
      ground_speed_mps: 10.2,
      vertical_speed_mps: 0.4,
      battery_pct: 84.5,
      battery_voltage_v: 24.3,
      flight_mode: "AUTO_MISSION",
      armed: true,
      gps_satellites: 15,
      gps_fix_type: "RTK_FIXED",
      signal_strength_dbm: -55,
    };
    const alert = {
      id: "a1",
      drone_id: "d1",
      telemetry_id: 1,
      alert_type: "low_battery",
      severity: "warning",
      message: "Battery approaching threshold",
      acknowledged: false,
      acknowledged_by: null,
      acknowledged_at: null,
      created_at: nowIso,
      resolved_at: null,
    };

    const fetchMock = vi.fn().mockImplementation((input: string, init?: RequestInit) => {
      if (input.includes("/drones?")) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [drone], total: 1, limit: 200, offset: 0 }), {
            status: 200,
          }),
        );
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [sample], total: 1, limit: 120, offset: 0 }), {
            status: 200,
          }),
        );
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [alert], total: 1, limit: 100, offset: 0 }), {
            status: 200,
          }),
        );
      }
      if (input.includes("/alerts/a1/acknowledge") && init?.method === "PATCH") {
        return Promise.resolve(
          new Response(
            JSON.stringify({ ...alert, acknowledged: true, acknowledged_at: nowIso }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(<App />);

    await waitFor(() => {
      expect(screen.getAllByText("Atlas-01").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText("65.50 m")).toBeInTheDocument();
    expect(screen.getByText("DB status:")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Alerts/i }));
    await waitFor(() => {
      expect(screen.getByText("Battery approaching threshold")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Acknowledge" }));
    await waitFor(() => {
      expect(screen.getByText(/ACK /)).toBeInTheDocument();
    });
  });

  it("renders empty-fleet guidance when no drones exist", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: string) => {
        if (input.includes("/drones?")) {
          return Promise.resolve(
            new Response(JSON.stringify({ items: [], total: 0, limit: 200, offset: 0 }), {
              status: 200,
            }),
          );
        }
        return Promise.resolve(
          new Response(JSON.stringify({ items: [], total: 0, limit: 100, offset: 0 }), {
            status: 200,
          }),
        );
      }),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText(/No drones registered for the current operator yet/i)).toBeInTheDocument();
    });
  });
});
