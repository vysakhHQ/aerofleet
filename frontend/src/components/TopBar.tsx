import type { FleetSummaryMetrics } from "../state/fleetSelectors";
import type { ConnectionState, UserResponse } from "../types/api";
import { connectionBadgeMeta, formatNumber, formatUtcTime } from "../utils/format";

interface TopBarProps {
  summary: FleetSummaryMetrics;
  connectionState: ConnectionState;
  reconnectAttempt: number;
  user: UserResponse;
  onRefresh: () => void;
  onLogout: () => void;
}

interface KpiProps {
  label: string;
  value: string;
  accent?: string;
}

function KpiItem({ label, value, accent = "text-slate-100" }: KpiProps) {
  return (
    <div className="flex flex-col border-l border-[#1e293b] px-3 py-1 first:border-l-0">
      <span className="text-[10px] font-medium tracking-wider text-slate-400 uppercase">
        {label}
      </span>
      <span className={`font-mono text-sm font-semibold tabular-nums ${accent}`}>{value}</span>
    </div>
  );
}

export function TopBar({
  summary,
  connectionState,
  reconnectAttempt,
  user,
  onRefresh,
  onLogout,
}: TopBarProps) {
  const ws = connectionBadgeMeta(connectionState, reconnectAttempt);

  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1e293b] bg-[#111821] px-4 py-2">
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <span
            className="inline-flex h-7 w-7 items-center justify-center rounded border border-sky-500/40 bg-sky-500/10 text-sky-300"
            aria-hidden="true"
          >
            <svg viewBox="0 0 24 24" className="h-4 w-4 fill-current">
              <path d="M12 2L4.5 20.29l.71.71L12 18l6.79 3 .71-.71z" />
            </svg>
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-sm font-semibold tracking-tight text-slate-100">AeroFleet</h1>
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                OPS
              </span>
            </div>
            <p className="text-[10px] text-slate-400">Live Drone Telemetry Console</p>
          </div>
        </div>

        <span
          className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold tracking-wide ${ws.badgeClass}`}
          data-testid="ws-status-pill"
        >
          <span className={`h-1.5 w-1.5 rounded-full ${ws.dotClass}`} />
          {ws.label}
        </span>
      </div>

      <div className="flex flex-wrap items-center">
        <KpiItem label="Drones" value={String(summary.totalDrones)} />
        <KpiItem
          label="Online"
          value={String(summary.onlineCount)}
          accent={summary.onlineCount > 0 ? "text-emerald-400" : "text-slate-400"}
        />
        <KpiItem
          label="Active Flights"
          value={String(summary.activeFlightCount)}
          accent={summary.activeFlightCount > 0 ? "text-sky-400" : "text-slate-400"}
        />
        <KpiItem
          label="Stale / Off"
          value={`${summary.staleCount}/${summary.offlineCount}`}
          accent={summary.staleCount > 0 ? "text-amber-300" : "text-slate-300"}
        />
        <KpiItem
          label="Avg Battery"
          value={formatNumber(summary.avgBatteryPct, 1, "%")}
          accent={
            summary.avgBatteryPct !== null && summary.avgBatteryPct < 25
              ? "text-rose-400"
              : "text-slate-100"
          }
        />
        <KpiItem
          label="Open Alerts"
          value={String(summary.unacknowledgedAlerts)}
          accent={summary.unacknowledgedAlerts > 0 ? "text-amber-300" : "text-slate-400"}
        />
        <KpiItem label="Latest RX" value={formatUtcTime(summary.latestTelemetryAt)} />

        <button
          type="button"
          onClick={onRefresh}
          className="ml-3 rounded border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition-colors hover:border-slate-500 hover:bg-slate-700"
        >
          Refresh
        </button>

        <div className="ml-3 flex items-center gap-2 border-l border-[#1e293b] pl-3">
          <div className="flex flex-col text-right leading-tight">
            <span className="text-[11px] font-medium text-slate-200">{user.full_name}</span>
            <span className="font-mono text-[10px] text-slate-400">
              {user.email} · <span className="uppercase">{user.role}</span>
            </span>
          </div>
          <button
            type="button"
            onClick={onLogout}
            className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-300 transition-colors hover:border-rose-500/50 hover:bg-rose-950/40 hover:text-rose-200"
          >
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}
