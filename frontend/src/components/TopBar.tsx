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
  className?: string;
}

function KpiCell({ label, value, accent = "text-[#ece9e1]", className = "" }: KpiProps) {
  return (
    <div className={`flex min-w-0 flex-col justify-center px-4 py-2 lg:px-5 ${className}`}>
      <span className="font-mono text-[9px] font-medium tracking-[0.16em] text-[#878379] uppercase">
        {label}
      </span>
      <span className={`mt-0.5 font-mono text-[14px] font-medium tabular-nums ${accent}`}>
        {value}
      </span>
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
    <header className="shrink-0 border-b border-[#252420] bg-[#131311]">
      {/* Primary command bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#252420] px-5 py-2.5">
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2.5">
            <svg
              viewBox="0 0 24 24"
              className="h-4 w-4 shrink-0 text-[#c99a4e]"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
              aria-hidden="true"
            >
              <path d="M12 3l6.5 16.5-6.5-3.5-6.5 3.5L12 3z" />
            </svg>
            <h1 className="text-[15px] font-medium tracking-[-0.015em] text-[#ece9e1]">
              AeroFleet
            </h1>
          </div>

          <span className="hidden h-3.5 w-px bg-[#252420] sm:inline-block" aria-hidden="true" />
          <span className="hidden font-mono text-[10px] tracking-[0.18em] text-[#878379] uppercase sm:inline">
            Flight Operations
          </span>

          <span className="h-3.5 w-px bg-[#252420]" aria-hidden="true" />
          <span
            className={`inline-flex items-center gap-1.5 font-mono text-[10px] font-medium tracking-[0.12em] ${ws.badgeClass}`}
            data-testid="ws-status-pill"
          >
            <span className={`h-1.5 w-1.5 rounded-full ${ws.dotClass}`} />
            {ws.label}
          </span>
        </div>

        <div className="flex items-center gap-4">
          <div className="hidden text-right leading-tight md:block">
            <div className="text-[12px] font-medium text-[#ece9e1]">{user.full_name}</div>
            <div className="font-mono text-[10px] text-[#878379]">
              {user.email} · <span className="uppercase">{user.role}</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onRefresh}
              className="rounded-[2px] border border-[#252420] px-2.5 py-1 font-mono text-[10px] tracking-[0.1em] text-[#a6a297] uppercase transition-colors hover:border-[#3a3832] hover:text-[#ece9e1]"
            >
              Refresh
            </button>
            <button
              type="button"
              onClick={onLogout}
              className="rounded-[2px] border border-[#252420] px-2.5 py-1 font-mono text-[10px] tracking-[0.1em] text-[#a6a297] uppercase transition-colors hover:border-[#cf6358]/60 hover:text-[#dc7d73]"
            >
              Sign out
            </button>
          </div>
        </div>
      </div>

      {/* Hairline instrument strip */}
      <div className="grid grid-cols-2 divide-x divide-y divide-[#252420] sm:grid-cols-4 lg:grid-cols-7 lg:divide-y-0">
        <KpiCell label="Drones" value={String(summary.totalDrones)} />
        <KpiCell
          label="Online"
          value={String(summary.onlineCount)}
          accent={summary.onlineCount > 0 ? "text-[#7fc09a]" : "text-[#878379]"}
        />
        <KpiCell
          label="Active Flights"
          value={String(summary.activeFlightCount)}
          accent={summary.activeFlightCount > 0 ? "text-[#c99a4e]" : "text-[#878379]"}
        />
        <KpiCell
          label="Stale / Off"
          value={`${summary.staleCount}/${summary.offlineCount}`}
          accent={summary.staleCount > 0 ? "text-[#dfb367]" : "text-[#a6a297]"}
        />
        <KpiCell
          label="Avg Battery"
          value={formatNumber(summary.avgBatteryPct, 1, "%")}
          accent={
            summary.avgBatteryPct !== null && summary.avgBatteryPct < 25
              ? "text-[#dc7d73]"
              : "text-[#ece9e1]"
          }
        />
        <KpiCell
          label="Open Alerts"
          value={String(summary.unacknowledgedAlerts)}
          accent={summary.unacknowledgedAlerts > 0 ? "text-[#dfb367]" : "text-[#878379]"}
        />
        <KpiCell
          label="Latest RX"
          value={formatUtcTime(summary.latestTelemetryAt)}
          className="col-span-2 sm:col-span-2 lg:col-span-1"
        />
      </div>
    </header>
  );
}
