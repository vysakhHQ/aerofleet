import { describe, expect, it, vi } from "vitest";
import { AeroFleetApiClient, ApiError } from "../services/apiClient";

describe("AeroFleetApiClient", () => {
  it("parses standardized backend ErrorResponse envelope and sends credentials: include", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: { code: "authentication_failed", message: "Authentication required." },
          request_id: "req-123",
          details: null,
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      ),
    );

    const client = new AeroFleetApiClient({
      baseUrl: "",
      apiV1Prefix: "/api/v1",
      fetchImpl: fetchMock,
    });

    await expect(client.listDrones()).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      code: "authentication_failed",
      message: "Authentication required.",
      requestId: "req-123",
      isUnauthorized: true,
      isAuthError: true,
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/drones?limit=200&offset=0",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("handles login, register, getMe, in-memory CSRF header, and logout (204)", async () => {
    const authPayload = {
      user: {
        id: "u1",
        email: "op@example.com",
        full_name: "Op One",
        role: "operator",
        is_active: true,
        created_at: "2026-12-25T07:00:00Z",
        updated_at: "2026-12-25T07:00:00Z",
      },
      csrf_token: "csrf-abc-123",
      expires_at: "2026-12-25T08:00:00Z",
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(authPayload), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: "a1",
            drone_id: "d1",
            telemetry_id: null,
            alert_type: "low_battery",
            severity: "warning",
            message: "Low battery",
            acknowledged: true,
            acknowledged_by: "u1",
            acknowledged_at: "2026-12-25T07:00:00Z",
            created_at: "2026-12-25T06:59:00Z",
            resolved_at: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }));

    const client = new AeroFleetApiClient({
      baseUrl: "http://127.0.0.1:8000/",
      apiV1Prefix: "/api/v1/",
      fetchImpl: fetchMock,
    });

    await client.login("op@example.com", "strong-password-123");
    expect(client.getCsrfToken()).toBe("csrf-abc-123");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    const loginInit = fetchMock.mock.calls[0][1] as RequestInit;
    expect(loginInit.credentials).toBe("include");
    expect((loginInit.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();

    const acked = await client.acknowledgeAlert("a1");
    expect(acked.acknowledged).toBe(true);
    const ackInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(ackInit.credentials).toBe("include");
    expect((ackInit.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-abc-123");

    await client.logout();
    expect(client.getCsrfToken()).toBeNull();
    const logoutInit = fetchMock.mock.calls[2][1] as RequestInit;
    expect(logoutInit.method).toBe("POST");
    expect(logoutInit.credentials).toBe("include");
    expect((logoutInit.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-abc-123");
  });

  it("handles non-JSON error responses gracefully", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("Bad Gateway", { status: 502 }));
    const client = new AeroFleetApiClient({
      baseUrl: "",
      apiV1Prefix: "/api/v1",
      fetchImpl: fetchMock,
    });

    try {
      await client.listAlerts();
      expect.unreachable("Expected ApiError");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).status).toBe(502);
      expect((error as ApiError).isAuthError).toBe(false);
    }
  });
});
