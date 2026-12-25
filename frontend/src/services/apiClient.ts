import type {
  AlertResponse,
  ApiErrorEnvelope,
  DroneResponse,
  PaginatedResponse,
  TelemetryResponse,
} from "../types/api";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;

  constructor(message: string, status: number, code: string, requestId?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }

  get isAuthError(): boolean {
    return this.status === 401 || this.status === 403;
  }
}

export interface ApiClientOptions {
  baseUrl: string;
  apiV1Prefix: string;
  fetchImpl?: typeof fetch;
}

function isErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  const err = candidate.error;
  return (
    typeof err === "object" &&
    err !== null &&
    typeof (err as Record<string, unknown>).code === "string" &&
    typeof (err as Record<string, unknown>).message === "string"
  );
}

export class AeroFleetApiClient {
  private readonly baseUrl: string;
  private readonly prefix: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ApiClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.prefix = options.apiV1Prefix.replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init));
  }

  private buildUrl(path: string): string {
    return `${this.baseUrl}${this.prefix}${path}`;
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await this.fetchImpl(this.buildUrl(path), {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.headers ?? {}),
      },
    });

    if (!response.ok) {
      let message = `Request failed with HTTP ${response.status}`;
      let code = `http_${response.status}`;
      let requestId: string | undefined;

      try {
        const body: unknown = await response.json();
        if (isErrorEnvelope(body)) {
          message = body.error.message;
          code = body.error.code;
          requestId = body.request_id;
        }
      } catch {
        // Keep generic HTTP error message when response body is not JSON.
      }
      throw new ApiError(message, response.status, code, requestId);
    }

    return (await response.json()) as T;
  }

  listDrones(limit = 200, offset = 0, signal?: AbortSignal): Promise<PaginatedResponse<DroneResponse>> {
    return this.requestJson<PaginatedResponse<DroneResponse>>(
      `/drones?limit=${limit}&offset=${offset}`,
      { signal },
    );
  }

  listTelemetry(
    droneId: string,
    limit = 120,
    offset = 0,
    signal?: AbortSignal,
  ): Promise<PaginatedResponse<TelemetryResponse>> {
    return this.requestJson<PaginatedResponse<TelemetryResponse>>(
      `/drones/${encodeURIComponent(droneId)}/telemetry?limit=${limit}&offset=${offset}`,
      { signal },
    );
  }

  listAlerts(
    limit = 100,
    offset = 0,
    signal?: AbortSignal,
  ): Promise<PaginatedResponse<AlertResponse>> {
    return this.requestJson<PaginatedResponse<AlertResponse>>(
      `/alerts?limit=${limit}&offset=${offset}`,
      { signal },
    );
  }

  acknowledgeAlert(alertId: string): Promise<AlertResponse> {
    return this.requestJson<AlertResponse>(
      `/alerts/${encodeURIComponent(alertId)}/acknowledge`,
      { method: "PATCH" },
    );
  }
}
