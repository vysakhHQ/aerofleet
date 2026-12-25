import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import type { AppEnvConfig } from "../config/env";
import { AeroFleetApiClient, ApiError } from "../services/apiClient";
import { TelemetrySocketClient } from "../services/telemetrySocket";
import type { TelemetryResponse } from "../types/api";
import { createInitialFleetState, fleetReducer } from "./fleetReducer";

export interface UseFleetTelemetryOptions {
  apiClient?: AeroFleetApiClient;
  enabled?: boolean;
  onUnauthorized?: () => void;
}

export function useFleetTelemetry(config: AppEnvConfig, options?: UseFleetTelemetryOptions) {
  const enabled = options?.enabled ?? true;
  const onUnauthorized = options?.onUnauthorized;
  const onUnauthorizedRef = useRef(onUnauthorized);
  useEffect(() => {
    onUnauthorizedRef.current = onUnauthorized;
  }, [onUnauthorized]);

  const [state, dispatch] = useReducer(
    fleetReducer,
    config.maxHistoryPoints,
    (limit) => createInitialFleetState(limit),
  );

  const internalApiClient = useMemo(
    () =>
      new AeroFleetApiClient({
        baseUrl: config.apiBaseUrl,
        apiV1Prefix: config.apiV1Prefix,
      }),
    [config.apiBaseUrl, config.apiV1Prefix],
  );
  const apiClient = options?.apiClient ?? internalApiClient;

  const socketRef = useRef<TelemetrySocketClient | null>(null);
  const snapshotAbortRef = useRef<AbortController | null>(null);
  const snapshotInFlightRef = useRef(false);
  const snapshotLoadedRef = useRef(false);

  const loadSnapshot = useCallback(async (): Promise<"ok" | "unauthorized" | "forbidden" | "error"> => {
    if (snapshotInFlightRef.current) {
      return "ok";
    }

    const controller = new AbortController();
    snapshotAbortRef.current = controller;
    snapshotInFlightRef.current = true;

    try {
      const [dronesPage, alertsPage] = await Promise.all([
        apiClient.listDrones(200, 0, controller.signal),
        apiClient.listAlerts(100, 0, controller.signal),
      ]);

      const historyEntries = await Promise.allSettled(
        dronesPage.items.map(async (drone) => {
          const page = await apiClient.listTelemetry(
            drone.id,
            config.maxHistoryPoints,
            0,
            controller.signal,
          );
          return [drone.id, page.items] as const;
        }),
      );

      if (controller.signal.aborted) return "error";

      const historyByDrone: Record<string, TelemetryResponse[]> = {};
      for (const result of historyEntries) {
        if (result.status === "fulfilled") {
          const [droneId, items] = result.value;
          historyByDrone[droneId] = items;
        }
      }

      snapshotLoadedRef.current = true;
      dispatch({
        type: "SNAPSHOT_LOADED",
        drones: dronesPage.items,
        historyByDrone,
        alerts: alertsPage.items,
        nowMs: Date.now(),
      });
      return "ok";
    } catch (error) {
      if (controller.signal.aborted) return "error";
      const isUnauthorized = error instanceof ApiError && error.isUnauthorized;
      const isForbidden = error instanceof ApiError && error.isForbidden;
      const message =
        error instanceof ApiError
          ? error.message
          : "Unable to reach the AeroFleet API. Ensure the backend server is running.";
      if (isUnauthorized) {
        dispatch({ type: "SNAPSHOT_ERROR", message, unauthorized: true });
        onUnauthorizedRef.current?.();
        return "unauthorized";
      }
      dispatch({ type: "SNAPSHOT_ERROR", message, unauthorized: isForbidden });
      return isForbidden ? "forbidden" : "error";
    } finally {
      if (snapshotAbortRef.current === controller) {
        snapshotAbortRef.current = null;
        snapshotInFlightRef.current = false;
      }
    }
  }, [apiClient, config.maxHistoryPoints]);

  useEffect(() => {
    if (!enabled) {
      snapshotAbortRef.current?.abort();
      snapshotAbortRef.current = null;
      snapshotInFlightRef.current = false;
      snapshotLoadedRef.current = false;
      socketRef.current?.dispose();
      socketRef.current = null;
      dispatch({ type: "RESET_FLEET", nowMs: Date.now() });
      return;
    }

    let active = true;

    void loadSnapshot().then((result) => {
      if (!active) return;
      if (result === "unauthorized" || result === "forbidden") {
        dispatch({ type: "CONNECTION_CHANGED", state: "unauthorized", attempt: 0 });
        return;
      }

      const client = new TelemetrySocketClient({
        url: config.wsUrl,
        onTelemetry: (event) => {
          dispatch({
            type: "TELEMETRY_RECEIVED",
            droneId: event.drone_id,
            lastSeenAt: event.last_seen_at,
            telemetry: event.telemetry,
            nowMs: Date.now(),
          });
        },
        onAlert: (event) => {
          dispatch({
            type: "ALERT_UPDATED",
            alert: event.alert,
          });
        },
        onStateChange: (wsState, attempt) => {
          dispatch({ type: "CONNECTION_CHANGED", state: wsState, attempt });
        },
        onOpen: (isReconnect) => {
          if (isReconnect || !snapshotLoadedRef.current) {
            void loadSnapshot();
          }
        },
        verifyAuthOnHandshakeFailure: async () => {
          try {
            await apiClient.listDrones(1, 0);
            return true;
          } catch (err) {
            if (err instanceof ApiError && err.isUnauthorized) {
              dispatch({
                type: "SNAPSHOT_ERROR",
                message: err.message,
                unauthorized: true,
              });
              onUnauthorizedRef.current?.();
              return false;
            }
            if (err instanceof ApiError && err.isForbidden) {
              dispatch({
                type: "SNAPSHOT_ERROR",
                message: err.message,
                unauthorized: true,
              });
              return false;
            }
            return true;
          }
        },
      });
      socketRef.current = client;
      client.connect();
    });

    const clockInterval = setInterval(() => {
      dispatch({ type: "CLOCK_TICK", nowMs: Date.now() });
    }, 2000);

    return () => {
      active = false;
      clearInterval(clockInterval);
      snapshotAbortRef.current?.abort();
      snapshotAbortRef.current = null;
      snapshotInFlightRef.current = false;
      socketRef.current?.dispose();
      socketRef.current = null;
    };
  }, [apiClient, config.wsUrl, enabled, loadSnapshot]);

  const selectDrone = useCallback((droneId: string | null) => {
    dispatch({ type: "DRONE_SELECTED", droneId });
  }, []);

  const setSearchQuery = useCallback((query: string) => {
    dispatch({ type: "SEARCH_CHANGED", query });
  }, []);

  const acknowledgeAlert = useCallback(
    async (alertId: string) => {
      try {
        const updated = await apiClient.acknowledgeAlert(alertId);
        dispatch({ type: "ALERT_UPDATED", alert: updated });
      } catch (error) {
        if (error instanceof ApiError && error.isUnauthorized) {
          onUnauthorizedRef.current?.();
        }
        throw error;
      }
    },
    [apiClient],
  );

  const refresh = useCallback(() => {
    if (!enabled) return;
    void loadSnapshot();
  }, [enabled, loadSnapshot]);

  return {
    state,
    selectDrone,
    setSearchQuery,
    acknowledgeAlert,
    refresh,
  };
}
