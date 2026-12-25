export interface AppEnvConfig {
  apiBaseUrl: string;
  apiV1Prefix: string;
  wsUrl: string;
  onlineThresholdMs: number;
  staleThresholdMs: number;
  maxHistoryPoints: number;
}

function parsePositiveInt(raw: string | undefined, fallback: number, min: number, max: number): number {
  if (!raw) return fallback;
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) return fallback;
  return parsed;
}

export function deriveWebSocketUrl(apiBaseUrl: string, apiV1Prefix: string, explicitWsUrl?: string): string {
  const trimmed = explicitWsUrl?.trim();
  if (trimmed) return trimmed;

  const normalizedPrefix = apiV1Prefix.replace(/\/+$/, "");
  if (apiBaseUrl) {
    const url = new URL(apiBaseUrl);
    const protocol = url.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${url.host}${normalizedPrefix}/ws/telemetry`;
  }

  const location = typeof window !== "undefined" ? window.location : null;
  if (location) {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${location.host}${normalizedPrefix}/ws/telemetry`;
  }
  return `ws://127.0.0.1:8000${normalizedPrefix}/ws/telemetry`;
}

export function loadEnvConfig(): AppEnvConfig {
  const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
  const rawPrefix = (import.meta.env.VITE_API_V1_PREFIX ?? "/api/v1").trim();
  const apiV1Prefix = (rawPrefix.startsWith("/") ? rawPrefix : `/${rawPrefix}`).replace(/\/+$/, "");

  const onlineSec = parsePositiveInt(import.meta.env.VITE_ONLINE_THRESHOLD_SECONDS, 10, 1, 300);
  const staleSec = parsePositiveInt(
    import.meta.env.VITE_STALE_THRESHOLD_SECONDS,
    Math.max(30, onlineSec + 1),
    onlineSec + 1,
    3600,
  );
  const maxHistoryPoints = parsePositiveInt(import.meta.env.VITE_MAX_HISTORY_POINTS, 120, 10, 1000);

  return {
    apiBaseUrl,
    apiV1Prefix,
    wsUrl: deriveWebSocketUrl(apiBaseUrl, apiV1Prefix, import.meta.env.VITE_WS_URL),
    onlineThresholdMs: onlineSec * 1000,
    staleThresholdMs: staleSec * 1000,
    maxHistoryPoints,
  };
}
