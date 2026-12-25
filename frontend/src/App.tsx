import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertsPanel } from "./components/AlertsPanel";
import { AuthScreen } from "./components/AuthScreen";
import { DroneDetailPanel } from "./components/DroneDetailPanel";
import { DroneList } from "./components/DroneList";
import { FleetMap } from "./components/FleetMap";
import { StatusBanner } from "./components/StatusBanner";
import { TelemetryCharts } from "./components/TelemetryCharts";
import { TopBar } from "./components/TopBar";
import { loadEnvConfig } from "./config/env";
import { AeroFleetApiClient, ApiError } from "./services/apiClient";
import { selectFilteredDrones, selectFleetSummary } from "./state/fleetSelectors";
import { useFleetTelemetry } from "./state/useFleetTelemetry";
import type { UserResponse } from "./types/api";

type BottomTab = "charts" | "alerts";
type AuthStatus = "checking" | "authenticated" | "unauthenticated";

export default function App() {
  const config = useMemo(() => loadEnvConfig(), []);
  const apiClient = useMemo(
    () =>
      new AeroFleetApiClient({
        baseUrl: config.apiBaseUrl,
        apiV1Prefix: config.apiV1Prefix,
      }),
    [config.apiBaseUrl, config.apiV1Prefix],
  );

  const [authStatus, setAuthStatus] = useState<AuthStatus>("checking");
  const [user, setUser] = useState<UserResponse | null>(null);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [bottomTab, setBottomTab] = useState<BottomTab>("charts");

  const handleUnauthorized = useCallback(() => {
    apiClient.setCsrfToken(null);
    setUser(null);
    setAuthNotice("Your session has expired. Please sign in again.");
    setAuthStatus("unauthenticated");
  }, [apiClient]);

  useEffect(() => {
    const controller = new AbortController();
    apiClient
      .getMe(controller.signal)
      .then((auth) => {
        if (controller.signal.aborted) return;
        setUser(auth.user);
        setAuthNotice(null);
        setAuthStatus("authenticated");
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        apiClient.setCsrfToken(null);
        setUser(null);
        if (!(error instanceof ApiError && error.isUnauthorized)) {
          setAuthNotice("Unable to verify an existing session. Sign in once the API is reachable.");
        }
        setAuthStatus("unauthenticated");
      });

    return () => {
      controller.abort();
    };
  }, [apiClient]);

  const handleLogin = useCallback(
    async (email: string, password: string) => {
      const auth = await apiClient.login(email, password);
      setUser(auth.user);
      setAuthNotice(null);
      setAuthStatus("authenticated");
    },
    [apiClient],
  );

  const handleRegister = useCallback(
    async (email: string, fullName: string, password: string) => {
      const auth = await apiClient.register(email, fullName, password);
      setUser(auth.user);
      setAuthNotice(null);
      setAuthStatus("authenticated");
    },
    [apiClient],
  );

  const handleLogout = useCallback(async () => {
    try {
      await apiClient.logout();
    } catch {
      // Clear local session state even if the network request fails.
    } finally {
      apiClient.setCsrfToken(null);
      setUser(null);
      setAuthNotice(null);
      setAuthStatus("unauthenticated");
    }
  }, [apiClient]);

  const isAuthenticated = authStatus === "authenticated" && user !== null;
  const { state, selectDrone, setSearchQuery, acknowledgeAlert, refresh } = useFleetTelemetry(
    config,
    {
      apiClient,
      enabled: isAuthenticated,
      onUnauthorized: handleUnauthorized,
    },
  );

  const summary = useMemo(() => selectFleetSummary(state, config), [state, config]);
  const filteredDrones = useMemo(() => selectFilteredDrones(state), [state]);
  const allDrones = useMemo(
    () => state.droneOrder.map((id) => state.drones[id]).filter(Boolean),
    [state.droneOrder, state.drones],
  );

  const selectedDrone = state.selectedDroneId ? state.drones[state.selectedDroneId] ?? null : null;
  const selectedTelemetry = selectedDrone ? state.latestTelemetry[selectedDrone.id] : undefined;
  const selectedHistory = selectedDrone ? state.history[selectedDrone.id] ?? [] : [];

  if (authStatus === "checking") {
    return (
      <div className="flex h-screen items-center justify-center bg-[#0b0f14] text-xs text-slate-400">
        Verifying AeroFleet session...
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <AuthScreen notice={authNotice} onLogin={handleLogin} onRegister={handleRegister} />
    );
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0b0f14] text-slate-100">
      <TopBar
        summary={summary}
        connectionState={state.connectionState}
        reconnectAttempt={state.reconnectAttempt}
        user={user}
        onRefresh={refresh}
        onLogout={() => void handleLogout()}
      />

      <StatusBanner
        loadState={state.loadState}
        errorMessage={state.errorMessage}
        connectionState={state.connectionState}
        reconnectAttempt={state.reconnectAttempt}
        totalDrones={summary.totalDrones}
        onRetry={refresh}
      />

      <main className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-[270px_minmax(0,1fr)_300px] lg:overflow-hidden">
        <DroneList
          drones={filteredDrones}
          latestTelemetry={state.latestTelemetry}
          selectedDroneId={state.selectedDroneId}
          searchQuery={state.searchQuery}
          nowMs={state.nowMs}
          config={config}
          loading={state.loadState === "loading"}
          onSearchChange={setSearchQuery}
          onSelectDrone={selectDrone}
        />

        <FleetMap
          drones={allDrones}
          latestTelemetry={state.latestTelemetry}
          history={state.history}
          selectedDroneId={state.selectedDroneId}
          nowMs={state.nowMs}
          config={config}
          onSelectDrone={selectDrone}
        />

        <DroneDetailPanel
          drone={selectedDrone}
          telemetry={selectedTelemetry}
          nowMs={state.nowMs}
          config={config}
        />
      </main>

      <section className="border-t border-[#1e293b] bg-[#111821] px-4 py-2.5">
        <div className="mb-2 flex items-center gap-2 border-b border-[#1e293b] pb-1.5">
          <button
            type="button"
            onClick={() => setBottomTab("charts")}
            className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
              bottomTab === "charts"
                ? "bg-sky-500/15 text-sky-300"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            Telemetry Charts
          </button>
          <button
            type="button"
            onClick={() => setBottomTab("alerts")}
            className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
              bottomTab === "alerts"
                ? "bg-amber-500/15 text-amber-200"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            Alerts
            {summary.unacknowledgedAlerts > 0 && (
              <span className="rounded bg-amber-500/20 px-1.5 font-mono text-[10px] text-amber-300">
                {summary.unacknowledgedAlerts}
              </span>
            )}
          </button>
        </div>

        {bottomTab === "charts" ? (
          <TelemetryCharts
            droneName={selectedDrone?.name ?? null}
            points={selectedHistory}
            maxPoints={config.maxHistoryPoints}
          />
        ) : (
          <AlertsPanel
            alerts={state.alerts}
            drones={state.drones}
            onAcknowledge={acknowledgeAlert}
          />
        )}
      </section>
    </div>
  );
}
