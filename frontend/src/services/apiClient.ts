import type {
  AlertResponse,
  ApiErrorEnvelope,
  AuthResponse,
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

  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  get isForbidden(): boolean {
    return this.status === 403;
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

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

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
  // Held strictly in memory (never localStorage/sessionStorage).
  private csrfToken: string | null = null;

  constructor(options: ApiClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.prefix = options.apiV1Prefix.replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init));
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken;
  }

  private buildUrl(path: string): string {
    return `${this.baseUrl}${this.prefix}${path}`;
  }

  private async request(
    path: string,
    init?: RequestInit,
    options?: { includeCsrf?: boolean },
  ): Promise<Response> {
    const method = (init?.method ?? "GET").toUpperCase();
    const includeCsrf = options?.includeCsrf ?? true;
    const headers: Record<string, string> = {
      Accept: "application/json",
    };

    if (init?.headers) {
      if (init.headers instanceof Headers) {
        init.headers.forEach((value, key) => {
          headers[key] = value;
        });
      } else if (Array.isArray(init.headers)) {
        for (const [key, value] of init.headers) {
          headers[key] = value;
        }
      } else {
        Object.assign(headers, init.headers);
      }
    }

    if (includeCsrf && UNSAFE_METHODS.has(method) && this.csrfToken) {
      headers["X-CSRF-Token"] = this.csrfToken;
    }

    const response = await this.fetchImpl(this.buildUrl(path), {
      ...init,
      credentials: "include",
      headers,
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

    return response;
  }

  private async requestJson<T>(
    path: string,
    init?: RequestInit,
    options?: { includeCsrf?: boolean },
  ): Promise<T> {
    const response = await this.request(path, init, options);
    return (await response.json()) as T;
  }

  async getMe(signal?: AbortSignal): Promise<AuthResponse> {
    const auth = await this.requestJson<AuthResponse>("/auth/me", { signal });
    this.csrfToken = auth.csrf_token;
    return auth;
  }

  async login(email: string, password: string): Promise<AuthResponse> {
    const auth = await this.requestJson<AuthResponse>(
      "/auth/login",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      },
      { includeCsrf: false },
    );
    this.csrfToken = auth.csrf_token;
    return auth;
  }

  async register(email: string, fullName: string, password: string): Promise<AuthResponse> {
    const auth = await this.requestJson<AuthResponse>(
      "/auth/register",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, full_name: fullName, password }),
      },
      { includeCsrf: false },
    );
    this.csrfToken = auth.csrf_token;
    return auth;
  }

  async logout(): Promise<void> {
    try {
      await this.request("/auth/logout", { method: "POST" });
    } finally {
      this.csrfToken = null;
    }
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
