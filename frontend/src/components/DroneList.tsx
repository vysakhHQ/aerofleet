import type { AppEnvConfig } from "../config/env";
import { computeLiveLinkStatus, hasValidGpsFix } from "../state/fleetSelectors";
import type { DroneResponse, TelemetryResponse } from "../types/api";
import {
  formatBatteryColor,
  formatNumber,
  formatRelativeAge,
  LINK_STATUS_META,
} from "../utils/format";

interface DroneListProps {
  drones: DroneResponse[];
  latestTelemetry: Record<string, TelemetryResponse>;
  selectedDroneId: string | null;
  searchQuery: string;
  nowMs: number;
  config: Pick<AppEnvConfig, "onlineThresholdMs" | "staleThresholdMs">;
  loading: boolean;
  onSearchChange: (value: string) => void;
  onSelectDrone: (droneId: string) => void;
}

export function DroneList({
  drones,
  latestTelemetry,
  selectedDroneId,
  searchQuery,
  nowMs,
  config,
  loading,
  onSearchChange,
  onSelectDrone,
}: DroneListProps) {
  return (
    <aside className="flex min-h-0 flex-col border-b border-[#1e293b] bg-[#111821] lg:border-r lg:border-b-0">
      <div className="border-b border-[#1e293b] px-3 py-2">
        <div className="mb-1.5 flex items-center justify-between">
          <h2 className="text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
            Fleet Roster
          </h2>
          <span className="font-mono text-[10px] text-slate-400">{drones.length} shown</span>
        </div>
        <input
          type="search"
          value={searchQuery}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="Search name, serial, model..."
          aria-label="Search drones"
          className="w-full rounded border border-slate-700 bg-[#0b0f14] px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
        />
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {loading ? (
          <div className="px-2 py-6 text-center text-xs text-slate-400">Loading drones...</div>
        ) : drones.length === 0 ? (
          <div className="px-2 py-6 text-center text-xs text-slate-400">
            {searchQuery.trim() ? "No drones match your search." : "No drones available."}
          </div>
        ) : (
          <ul className="space-y-1.5" role="list">
            {drones.map((drone) => {
              const telemetry = latestTelemetry[drone.id];
              const linkStatus = computeLiveLinkStatus(drone, telemetry, nowMs, config);
              const meta = LINK_STATUS_META[linkStatus];
              const isSelected = drone.id === selectedDroneId;
              const gpsValid = hasValidGpsFix(telemetry);
              const batteryPct = telemetry?.battery_pct;

              return (
                <li key={drone.id}>
                  <button
                    type="button"
                    onClick={() => onSelectDrone(drone.id)}
                    aria-pressed={isSelected}
                    className={`w-full rounded border p-2.5 text-left transition-colors ${
                      isSelected
                        ? "border-sky-500/70 bg-sky-500/10"
                        : "border-[#1e293b] bg-[#0e141c] hover:border-slate-600 hover:bg-[#141c26]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className={`h-2 w-2 shrink-0 rounded-full ${meta.dotClass}`} />
                          <span className="truncate text-xs font-semibold text-slate-100">
                            {drone.name}
                          </span>
                        </div>
                        <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                          {drone.serial_number}
                        </div>
                      </div>
                      <span
                        className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                    </div>

                    <div className="mt-2 flex items-center gap-2">
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-800">
                        <div
                          className={`h-full transition-all ${formatBatteryColor(batteryPct)}`}
                          style={{ width: `${Math.max(0, Math.min(100, batteryPct ?? 0))}%` }}
                        />
                      </div>
                      <span className="w-11 text-right font-mono text-[10px] text-slate-200 tabular-nums">
                        {formatNumber(batteryPct, 0, "%")}
                      </span>
                    </div>

                    <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-slate-400 tabular-nums">
                      <span>{formatNumber(telemetry?.altitude_m, 1, "m")}</span>
                      <span>
                        {gpsValid ? telemetry?.flight_mode ?? "—" : "No GPS Fix"}
                      </span>
                      <span>
                        {formatRelativeAge(telemetry?.received_at ?? drone.last_seen_at, nowMs)}
                      </span>
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
