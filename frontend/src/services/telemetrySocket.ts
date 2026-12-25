import type { AlertUpdatedEvent, ConnectionState, TelemetryUpdatedEvent } from "../types/api";

export interface SocketLike {
  onopen: ((event: Event) => void) | null;
  onmessage: ((event: MessageEvent) => void) | null;
  onerror: ((event: Event) => void) | null;
  onclose: ((event: CloseEvent) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  readyState: number;
}

export interface TelemetrySocketOptions {
  url: string;
  onTelemetry: (event: TelemetryUpdatedEvent) => void;
  onAlert?: (event: AlertUpdatedEvent) => void;
  onStateChange: (state: ConnectionState, attempt: number) => void;
  onOpen?: (isReconnect: boolean) => void;
  onReconnectOpen?: () => void;
  /** Called when a handshake closes before opening (browser may mask 4401/4403 as 1006). */
  verifyAuthOnHandshakeFailure?: () => Promise<boolean>;
  baseDelayMs?: number;
  maxDelayMs?: number;
  heartbeatIntervalMs?: number;
  random?: () => number;
  createSocket?: (url: string) => SocketLike;
}

function isTelemetryUpdatedEvent(value: unknown): value is TelemetryUpdatedEvent {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  if (candidate.type !== "telemetry.updated") return false;
  if (typeof candidate.drone_id !== "string") return false;
  if (typeof candidate.last_seen_at !== "string") return false;
  const t = candidate.telemetry;
  if (typeof t !== "object" || t === null) return false;
  const telemetry = t as Record<string, unknown>;
  return (
    typeof telemetry.id === "number" &&
    typeof telemetry.drone_id === "string" &&
    typeof telemetry.recorded_at === "string" &&
    typeof telemetry.received_at === "string" &&
    typeof telemetry.latitude === "number" &&
    typeof telemetry.longitude === "number" &&
    typeof telemetry.battery_pct === "number"
  );
}

function isAlertUpdatedEvent(value: unknown): value is AlertUpdatedEvent {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  if (candidate.type !== "alert.updated") return false;
  if (typeof candidate.drone_id !== "string") return false;
  const a = candidate.alert;
  if (typeof a !== "object" || a === null) return false;
  const alert = a as Record<string, unknown>;
  return (
    typeof alert.id === "string" &&
    typeof alert.drone_id === "string" &&
    typeof alert.alert_type === "string" &&
    (alert.severity === "info" || alert.severity === "warning" || alert.severity === "critical") &&
    typeof alert.message === "string" &&
    typeof alert.acknowledged === "boolean" &&
    typeof alert.created_at === "string"
  );
}

const AUTH_REJECT_CLOSE_CODES = new Set([4401, 4403]);
const WS_OPEN = 1;

export class TelemetrySocketClient {
  private readonly url: string;
  private readonly onTelemetry: (event: TelemetryUpdatedEvent) => void;
  private readonly onAlert?: (event: AlertUpdatedEvent) => void;
  private readonly onStateChange: (state: ConnectionState, attempt: number) => void;
  private readonly onOpen?: (isReconnect: boolean) => void;
  private readonly onReconnectOpen?: () => void;
  private readonly verifyAuthOnHandshakeFailure?: () => Promise<boolean>;
  private readonly baseDelayMs: number;
  private readonly maxDelayMs: number;
  private readonly heartbeatIntervalMs: number;
  private readonly random: () => number;
  private readonly createSocket: (url: string) => SocketLike;

  private socket: SocketLike | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private disposed = false;
  private attempt = 0;
  private hasOpenedOnce = false;
  private openedThisAttempt = false;
  private authCheckInFlight = false;

  constructor(options: TelemetrySocketOptions) {
    this.url = options.url;
    this.onTelemetry = options.onTelemetry;
    this.onAlert = options.onAlert;
    this.onStateChange = options.onStateChange;
    this.onOpen = options.onOpen;
    this.onReconnectOpen = options.onReconnectOpen;
    this.verifyAuthOnHandshakeFailure = options.verifyAuthOnHandshakeFailure;
    this.baseDelayMs = options.baseDelayMs ?? 500;
    this.maxDelayMs = options.maxDelayMs ?? 15_000;
    this.heartbeatIntervalMs = options.heartbeatIntervalMs ?? 25_000;
    this.random = options.random ?? Math.random;
    this.createSocket = options.createSocket ?? ((target) => new WebSocket(target));
  }

  connect(): void {
    if (this.disposed || this.socket !== null) return;
    this.clearReconnectTimer();
    this.openedThisAttempt = false;
    this.onStateChange(this.hasOpenedOnce ? "reconnecting" : "connecting", this.attempt);

    const ws = this.createSocket(this.url);
    this.socket = ws;

    ws.onopen = () => {
      if (this.disposed || this.socket !== ws) return;
      this.openedThisAttempt = true;
      const isReconnect = this.hasOpenedOnce;
      this.hasOpenedOnce = true;
      this.attempt = 0;
      this.onStateChange("connected", 0);
      this.startHeartbeat(ws);
      this.onOpen?.(isReconnect);
      if (isReconnect) {
        this.onReconnectOpen?.();
      }
    };

    ws.onmessage = (event: MessageEvent) => {
      if (this.disposed || this.socket !== ws) return;
      if (typeof event.data !== "string") return;
      let parsed: unknown;
      try {
        parsed = JSON.parse(event.data);
      } catch {
        return;
      }
      if (isTelemetryUpdatedEvent(parsed)) {
        this.onTelemetry(parsed);
      } else if (isAlertUpdatedEvent(parsed)) {
        this.onAlert?.(parsed);
      }
    };

    ws.onerror = () => {
      // Close handler manages auth verification and bounded reconnection.
    };

    ws.onclose = (event: CloseEvent) => {
      if (this.socket !== ws) return;
      this.stopHeartbeat();
      this.detachHandlers(ws);
      this.socket = null;

      if (this.disposed) {
        this.onStateChange("disconnected", 0);
        return;
      }

      if (AUTH_REJECT_CLOSE_CODES.has(event.code)) {
        this.onStateChange("unauthorized", this.attempt);
        return;
      }

      // Browsers frequently mask pre-accept 401/403 WS rejections as close code 1006.
      if (!this.openedThisAttempt && this.verifyAuthOnHandshakeFailure && !this.authCheckInFlight) {
        this.authCheckInFlight = true;
        void this.verifyAuthOnHandshakeFailure()
          .then((authorized) => {
            this.authCheckInFlight = false;
            if (this.disposed) return;
            if (!authorized) {
              this.onStateChange("unauthorized", this.attempt);
              return;
            }
            this.scheduleReconnect();
          })
          .catch(() => {
            this.authCheckInFlight = false;
            if (!this.disposed) {
              this.scheduleReconnect();
            }
          });
        return;
      }

      this.scheduleReconnect();
    };
  }

  dispose(): void {
    this.disposed = true;
    this.clearReconnectTimer();
    this.stopHeartbeat();

    if (this.socket !== null) {
      const ws = this.socket;
      this.socket = null;
      this.detachHandlers(ws);
      try {
        ws.close(1000, "Client unmounted");
      } catch {
        // Ignore errors closing an already-closed socket.
      }
    }
  }

  private scheduleReconnect(): void {
    if (this.disposed || this.reconnectTimer !== null) return;
    const retryIndex = this.attempt;
    this.attempt += 1;
    const expDelay = this.baseDelayMs * 2 ** Math.min(retryIndex, 10);
    const jitter = this.random() * this.baseDelayMs * 0.3;
    const delayMs = Math.min(this.maxDelayMs, expDelay + jitter);

    this.onStateChange("reconnecting", this.attempt);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delayMs);
  }

  private startHeartbeat(ws: SocketLike): void {
    this.stopHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      if (this.disposed || this.socket !== ws || ws.readyState !== WS_OPEN) return;
      try {
        ws.send(JSON.stringify({ type: "ping" }));
      } catch {
        // onclose will handle cleanup and reconnect.
      }
    }, this.heartbeatIntervalMs);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private detachHandlers(ws: SocketLike): void {
    ws.onopen = null;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
  }
}
