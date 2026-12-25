import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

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

class InertWebSocket {
  static instances: InertWebSocket[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  readyState = 1;
  closed = false;
  send() {}
  close() {
    this.closed = true;
    this.readyState = 3;
    this.onclose?.({ code: 1000, reason: "" } as CloseEvent);
  }
  constructor() {
    InertWebSocket.instances.push(this);
    queueMicrotask(() => {
      if (!this.closed) this.onopen?.({} as Event);
    });
  }
}

function makeAuth(role: "operator" | "viewer" | "admin" = "operator") {
  const nowIso = new Date().toISOString();
  return {
    user: {
      id: "u1",
      email: "alpha@example.com",
      full_name: "Alpha Operator",
      role,
      is_active: true,
      created_at: nowIso,
      updated_at: nowIso,
    },
    csrf_token: "csrf-session-token",
    expires_at: new Date(Date.now() + 3600_000).toISOString(),
  };
}

function jsonResp(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("App authentication and dashboard", () => {
  beforeEach(() => {
    InertWebSocket.instances = [];
    localStorage.clear();
    sessionStorage.clear();
    vi.stubGlobal("WebSocket", InertWebSocket);
  });

  it("shows login screen when /auth/me returns 401 and opens no WebSocket", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResp(
          { error: { code: "authentication_failed", message: "Authentication required." } },
          401,
        ),
      ),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    });
    expect(screen.queryByText(/ENABLE_DEV_OPERATOR_CONTEXT/i)).not.toBeInTheDocument();
    expect(InertWebSocket.instances).toHaveLength(0);
  });

  it("supports registration, login, CSRF headers, dashboard rendering, alerts, and logout", async () => {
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
    const alertWarn = {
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
    const alertResolved = {
      id: "a2",
      drone_id: "d1",
      telemetry_id: 1,
      alert_type: "offline",
      severity: "critical",
      message: "Recovered link",
      acknowledged: false,
      acknowledged_by: null,
      acknowledged_at: null,
      created_at: nowIso,
      resolved_at: nowIso,
    };

    const fetchMock = vi.fn().mockImplementation((input: string, init?: RequestInit) => {
      if (input.includes("/auth/me")) {
        return Promise.resolve(jsonResp({ error: { code: "auth", message: "No session" } }, 401));
      }
      if (input.includes("/auth/login")) {
        return Promise.resolve(jsonResp(makeAuth(), 200));
      }
      if (input.includes("/auth/register")) {
        return Promise.resolve(jsonResp(makeAuth(), 201));
      }
      if (input.includes("/auth/logout")) {
        expect((init?.headers as Record<string, string>)["X-CSRF-Token"]).toBe(
          "csrf-session-token",
        );
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (input.includes("/drones?")) {
        return Promise.resolve(jsonResp({ items: [drone], total: 1, limit: 200, offset: 0 }));
      }
      if (input.includes("/drones/d1/telemetry?")) {
        return Promise.resolve(jsonResp({ items: [sample], total: 1, limit: 120, offset: 0 }));
      }
      if (input.includes("/alerts?")) {
        return Promise.resolve(
          jsonResp({ items: [alertWarn, alertResolved], total: 2, limit: 100, offset: 0 }),
        );
      }
      if (input.includes("/alerts/a1/acknowledge") && init?.method === "PATCH") {
        expect((init?.headers as Record<string, string>)["X-CSRF-Token"]).toBe(
          "csrf-session-token",
        );
        return Promise.resolve(jsonResp({ ...alertWarn, acknowledged: true, acknowledged_at: nowIso }));
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(<App />);

    await waitFor(() => {
      expect(screen.getByLabelText("Email")).toBeInTheDocument();
    });

    // Switch to Register tab and back to Login.
    await user.click(screen.getByRole("tab", { name: "Create account" }));
    expect(screen.getByLabelText("Full name")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Sign in" }));

    await user.type(screen.getByLabelText("Email"), "alpha@example.com");
    await user.type(screen.getByLabelText("Password"), "strong-password-123");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getAllByText("Atlas-01").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText("Alpha Operator")).toBeInTheDocument();
    expect(screen.getByText("65.50 m")).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    await user.click(screen.getByRole("button", { name: /Alerts/i }));
    await waitFor(() => {
      expect(screen.getByText("Battery approaching threshold")).toBeInTheDocument();
      expect(screen.getByText("CRITICAL")).toBeInTheDocument();
      expect(screen.getByText(/RESOLVED /)).toBeInTheDocument();
    });

    await user.click(screen.getAllByRole("button", { name: "Acknowledge" })[0]);
    await waitFor(() => {
      expect(screen.getByText(/ACK /)).toBeInTheDocument();
    });

    const activeWs = InertWebSocket.instances[0];
    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(screen.getByLabelText("Email")).toBeInTheDocument();
    });
    expect(activeWs.closed).toBe(true);
  });

  it("restores existing session from /auth/me and shows empty-fleet guidance", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: string) => {
        if (input.includes("/auth/me")) {
          return Promise.resolve(jsonResp(makeAuth(), 200));
        }
        if (input.includes("/drones?")) {
          return Promise.resolve(jsonResp({ items: [], total: 0, limit: 200, offset: 0 }));
        }
        return Promise.resolve(jsonResp({ items: [], total: 0, limit: 100, offset: 0 }));
      }),
    );

    render(<App />);

    await waitFor(() => {
      expect(
        screen.getByText(/No drones registered for the current operator yet/i),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("Alpha Operator")).toBeInTheDocument();
  });

  it("shows restricted-access banner for viewer role without dev-operator copy", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: string) => {
        if (input.includes("/auth/me")) {
          return Promise.resolve(jsonResp(makeAuth("viewer"), 200));
        }
        return Promise.resolve(
          jsonResp(
            {
              error: {
                code: "forbidden",
                message: "Insufficient role to perform operator actions.",
              },
            },
            403,
          ),
        );
      }),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText(/Access restricted/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/ENABLE_DEV_OPERATOR_CONTEXT/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(InertWebSocket.instances).toHaveLength(0);
  });

  it("redirects to login with session-expired notice when fleet snapshot returns 401", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: string) => {
        if (input.includes("/auth/me")) {
          return Promise.resolve(jsonResp(makeAuth(), 200));
        }
        return Promise.resolve(
          jsonResp(
            { error: { code: "authentication_failed", message: "Token expired." } },
            401,
          ),
        );
      }),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText(/Your session has expired/i)).toBeInTheDocument();
    });
    expect(InertWebSocket.instances).toHaveLength(0);
  });
});
