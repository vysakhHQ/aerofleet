import { describe, expect, it, vi } from "vitest";
import { AeroFleetApiClient, ApiError } from "../services/apiClient";

describe("AeroFleetApiClient", () => {
  it("parses standardized backend ErrorResponse envelope", async () => {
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
      isAuthError: true,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/drones?limit=200&offset=0", expect.any(Object));
  });

  it("calls PATCH /alerts/{id}/acknowledge for alert acknowledgement", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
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
    );

    const client = new AeroFleetApiClient({
      baseUrl: "http://127.0.0.1:8000/",
      apiV1Prefix: "/api/v1/",
      fetchImpl: fetchMock,
    });

    const acked = await client.acknowledgeAlert("a1");
    expect(acked.acknowledged).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/alerts/a1/acknowledge",
      expect.objectContaining({ method: "PATCH" }),
    );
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
