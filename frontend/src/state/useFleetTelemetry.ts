import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import type { AppEnvConfig } from "../config/env";
import { AeroFleetApiClient, ApiError } from "../services/apiClient";
import { TelemetrySocketClient } from "../services/telemetrySocket";
import type { TelemetryResponse } from "../types/api";
import { createInitialFleetState, fleetReducer } from "./fleetReducer";

export function useFleetTelemetry(config: AppEnvConfig) {
  const [state, dispatch] = useReducer(
    fleetReducer,
    config.maxHistoryPoints,
    (limit) => createInitialFleetState(limit),
  );

  const apiClient = useMemo(
    () =>
      new AeroFleetApiClient({
        baseUrl: config.apiBaseUrl,
        apiV1Prefix: config.apiV1Prefix,
      }),
    [config.apiBaseUrl, config.apiV1Prefix],
  );

  const socketRef = useRef<TelemetrySocketClient | null>(null);
  const snapshotAbortRef = useRef<AbortController | null>(null);
  const snapshotInFlightRef = useRef(false);
  const snapshotLoadedRef = useRef(false);

  const loadSnapshot = useCallback(async (): Promise<"ok" | "unauthorized" | "error"> => {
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
      const isAuth = error instanceof ApiError && error.isAuthError;
      const message =
        error instanceof ApiError
          ? error.message
          : "Unable to reach the AeroFleet API. Ensure the backend server is running.";
      dispatch({ type: "SNAPSHOT_ERROR", message, unauthorized: isAuth });
      return isAuth ? "unauthorized" : "error";
    } finally {
      if (snapshotAbortRef.current === controller) {
        snapshotAbortRef.current = null;
        snapshotInFlightRef.current = false;
      }
    }
  }, [apiClient, config.maxHistoryPoints]);

  useEffect(() => {
    let active = true;

    void loadSnapshot().then((result) => {
      if (!active) return;
      if (result === "unauthorized") {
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
            if (err instanceof ApiError && err.isAuthError) {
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
  }, [apiClient, config.wsUrl, loadSnapshot]);

  const selectDrone = useCallback((droneId: string | null) => {
    dispatch({ type: "DRONE_SELECTED", droneId });
  }, []);

  const setSearchQuery = useCallback((query: string) => {
    dispatch({ type: "SEARCH_CHANGED", query });
  }, []);

  const acknowledgeAlert = useCallback(
    async (alertId: string) => {
      const updated = await apiClient.acknowledgeAlert(alertId);
      dispatch({ type: "ALERT_UPDATED", alert: updated });
    },
    [apiClient],
  );

  const refresh = useCallback(() => {
    void loadSnapshot();
  }, [loadSnapshot]);

  return {
    state,
    selectDrone,
    setSearchQuery,
    acknowledgeAlert,
    refresh,
  };
}
