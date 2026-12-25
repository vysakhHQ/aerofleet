import type {
  AlertResponse,
  ConnectionState,
  DroneResponse,
  TelemetryResponse,
} from "../types/api";

export interface FleetState {
  drones: Record<string, DroneResponse>;
  droneOrder: string[];
  latestTelemetry: Record<string, TelemetryResponse>;
  history: Record<string, TelemetryResponse[]>;
  alerts: AlertResponse[];
  selectedDroneId: string | null;
  searchQuery: string;
  loadState: "loading" | "ready" | "error";
  errorMessage: string | null;
  connectionState: ConnectionState;
  reconnectAttempt: number;
  nowMs: number;
  maxHistoryPoints: number;
}

export type FleetAction =
  | {
      type: "SNAPSHOT_LOADED";
      drones: DroneResponse[];
      historyByDrone: Record<string, TelemetryResponse[]>;
      alerts: AlertResponse[];
      nowMs: number;
    }
  | { type: "SNAPSHOT_ERROR"; message: string; unauthorized: boolean }
  | {
      type: "TELEMETRY_RECEIVED";
      droneId: string;
      lastSeenAt: string;
      telemetry: TelemetryResponse;
      nowMs: number;
    }
  | { type: "ALERT_UPDATED"; alert: AlertResponse }
  | { type: "DRONE_SELECTED"; droneId: string | null }
  | { type: "SEARCH_CHANGED"; query: string }
  | { type: "CONNECTION_CHANGED"; state: ConnectionState; attempt: number }
  | { type: "CLOCK_TICK"; nowMs: number }
  | { type: "RESET_FLEET"; nowMs: number };

export function createInitialFleetState(maxHistoryPoints: number, nowMs = Date.now()): FleetState {
  return {
    drones: {},
    droneOrder: [],
    latestTelemetry: {},
    history: {},
    alerts: [],
    selectedDroneId: null,
    searchQuery: "",
    loadState: "loading",
    errorMessage: null,
    connectionState: "connecting",
    reconnectAttempt: 0,
    nowMs,
    maxHistoryPoints,
  };
}

function compareTelemetryOrder(a: TelemetryResponse, b: TelemetryResponse): number {
  const timeA = Date.parse(a.recorded_at);
  const timeB = Date.parse(b.recorded_at);
  if (timeA !== timeB) return timeA - timeB;
  return a.id - b.id;
}

function mergeHistory(
  existing: TelemetryResponse[],
  incoming: TelemetryResponse[],
  maxPoints: number,
): TelemetryResponse[] {
  const byId = new Map<number, TelemetryResponse>();
  for (const item of existing) {
    byId.set(item.id, item);
  }
  for (const item of incoming) {
    byId.set(item.id, item);
  }
  const sorted = Array.from(byId.values()).sort(compareTelemetryOrder);
  if (sorted.length <= maxPoints) return sorted;
  return sorted.slice(sorted.length - maxPoints);
}

function pickNewerTelemetry(
  current: TelemetryResponse | undefined,
  candidate: TelemetryResponse | undefined,
): TelemetryResponse | undefined {
  if (!candidate) return current;
  if (!current) return candidate;
  return compareTelemetryOrder(candidate, current) > 0 ? candidate : current;
}

function pickLaterIso(current: string | null, candidate: string | null): string | null {
  if (!candidate) return current;
  if (!current) return candidate;
  const curMs = Date.parse(current);
  const candMs = Date.parse(candidate);
  if (!Number.isFinite(candMs)) return current;
  if (!Number.isFinite(curMs)) return candidate;
  return candMs > curMs ? candidate : current;
}

function compareAlertsOrder(a: AlertResponse, b: AlertResponse): number {
  const timeA = Date.parse(a.created_at);
  const timeB = Date.parse(b.created_at);
  if (timeA !== timeB) return timeB - timeA;
  return a.id.localeCompare(b.id);
}

function deduplicateAndSortAlerts(alerts: AlertResponse[]): AlertResponse[] {
  const byId = new Map<string, AlertResponse>();
  for (const alert of alerts) {
    byId.set(alert.id, alert);
  }
  return Array.from(byId.values()).sort(compareAlertsOrder);
}

export function fleetReducer(state: FleetState, action: FleetAction): FleetState {
  switch (action.type) {
    case "SNAPSHOT_LOADED": {
      const drones: Record<string, DroneResponse> = {};
      const droneOrder: string[] = [];
      const history: Record<string, TelemetryResponse[]> = {};
      const latestTelemetry: Record<string, TelemetryResponse> = {};

      for (const drone of action.drones) {
        const existingDrone = state.drones[drone.id];
        drones[drone.id] = {
          ...drone,
          last_seen_at: pickLaterIso(existingDrone?.last_seen_at ?? null, drone.last_seen_at),
        };
        droneOrder.push(drone.id);

        const merged = mergeHistory(
          state.history[drone.id] ?? [],
          action.historyByDrone[drone.id] ?? [],
          state.maxHistoryPoints,
        );
        history[drone.id] = merged;

        const newestFromHistory = merged.length > 0 ? merged[merged.length - 1] : undefined;
        const newest = pickNewerTelemetry(state.latestTelemetry[drone.id], newestFromHistory);
        if (newest) {
          latestTelemetry[drone.id] = newest;
        }
      }

      const selectedStillExists =
        state.selectedDroneId !== null && drones[state.selectedDroneId] !== undefined;
      const selectedDroneId = selectedStillExists
        ? state.selectedDroneId
        : (droneOrder[0] ?? null);

      return {
        ...state,
        drones,
        droneOrder,
        history,
        latestTelemetry,
        alerts: deduplicateAndSortAlerts(action.alerts),
        selectedDroneId,
        loadState: "ready",
        errorMessage: null,
        nowMs: action.nowMs,
      };
    }

    case "SNAPSHOT_ERROR":
      return {
        ...state,
        loadState: "error",
        errorMessage: action.message,
        connectionState: action.unauthorized ? "unauthorized" : state.connectionState,
      };

    case "TELEMETRY_RECEIVED": {
      const { droneId, lastSeenAt, telemetry } = action;
      const existingDrone = state.drones[droneId];
      // Ignore events for drones absent from the operator's loaded fleet snapshot.
      if (!existingDrone) return state;

      const updatedDrone: DroneResponse = {
        ...existingDrone,
        last_seen_at: pickLaterIso(existingDrone.last_seen_at, lastSeenAt),
      };

      const existingHistory = state.history[droneId] ?? [];
      const alreadyPresent = existingHistory.some((item) => item.id === telemetry.id);
      const nextHistory = alreadyPresent
        ? existingHistory
        : mergeHistory(existingHistory, [telemetry], state.maxHistoryPoints);

      const currentLatest = state.latestTelemetry[droneId];
      const nextLatest = pickNewerTelemetry(currentLatest, telemetry)!;

      return {
        ...state,
        drones: { ...state.drones, [droneId]: updatedDrone },
        history: alreadyPresent ? state.history : { ...state.history, [droneId]: nextHistory },
        latestTelemetry:
          nextLatest === currentLatest
            ? state.latestTelemetry
            : { ...state.latestTelemetry, [droneId]: nextLatest },
        nowMs: action.nowMs,
      };
    }

    case "ALERT_UPDATED": {
      // Ignore events for drones absent from the operator's loaded fleet snapshot.
      if (!state.drones[action.alert.drone_id]) return state;
      return {
        ...state,
        // Place incoming update last so it overwrites any older copy with the same id.
        alerts: deduplicateAndSortAlerts([...state.alerts, action.alert]),
      };
    }

    case "DRONE_SELECTED":
      return { ...state, selectedDroneId: action.droneId };

    case "SEARCH_CHANGED":
      return { ...state, searchQuery: action.query };

    case "CONNECTION_CHANGED":
      return {
        ...state,
        connectionState: action.state,
        reconnectAttempt: action.attempt,
      };

    case "CLOCK_TICK":
      return { ...state, nowMs: action.nowMs };

    case "RESET_FLEET":
      return createInitialFleetState(state.maxHistoryPoints, action.nowMs);
  }
}
