export type UserRole = "admin" | "operator" | "viewer";
export type DroneAdminStatus = "offline" | "online" | "in_flight" | "maintenance" | "retired";
export type AlertSeverity = "info" | "warning" | "critical";
export type LiveLinkStatus = "active_flight" | "online" | "stale" | "offline";
export type ConnectionState =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "disconnected"
  | "unauthorized";

export interface UserResponse {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AuthResponse {
  user: UserResponse;
  csrf_token: string;
  expires_at: string;
}

export interface DroneResponse {
  id: string;
  owner_id: string;
  name: string;
  serial_number: string;
  model: string | null;
  status: DroneAdminStatus;
  api_key_prefix: string;
  api_key_created_at: string;
  api_key_revoked_at: string | null;
  last_seen_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TelemetryResponse {
  id: number;
  drone_id: string;
  recorded_at: string;
  received_at: string;
  latitude: number;
  longitude: number;
  altitude_m: number;
  heading_deg: number | null;
  ground_speed_mps: number | null;
  vertical_speed_mps: number | null;
  battery_pct: number;
  battery_voltage_v: number | null;
  flight_mode: string | null;
  armed: boolean | null;
  gps_satellites: number | null;
  gps_fix_type: string | null;
  signal_strength_dbm: number | null;
}

export interface AlertResponse {
  id: string;
  drone_id: string;
  telemetry_id: number | null;
  alert_type: string;
  severity: AlertSeverity;
  message: string;
  acknowledged: boolean;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
  };
  request_id?: string;
  details?: unknown;
}

export interface TelemetryUpdatedEvent {
  type: "telemetry.updated";
  drone_id: string;
  last_seen_at: string;
  telemetry: TelemetryResponse;
}

export interface AlertUpdatedEvent {
  type: "alert.updated";
  drone_id: string;
  alert: AlertResponse;
}

export interface PongEvent {
  type: "pong";
}

export type ServerWsEvent = TelemetryUpdatedEvent | AlertUpdatedEvent | PongEvent;
