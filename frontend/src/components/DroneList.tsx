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
    <aside className="flex min-h-0 flex-col border-b border-[#252420] bg-[#131311] lg:border-r lg:border-b-0">
      <div className="border-b border-[#252420] px-4 py-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-mono text-[10px] font-medium tracking-[0.16em] text-[#a6a297] uppercase">
            Fleet Roster
          </h2>
          <span className="font-mono text-[10px] text-[#878379] tabular-nums">
            {drones.length} shown
          </span>
        </div>
        <input
          id="drone-search"
          name="drone-search"
          type="search"
          value={searchQuery}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="Filter name, serial, model..."
          aria-label="Search drones"
          className="w-full rounded-[2px] border border-[#252420] bg-[#090908] px-2.5 py-1.5 text-[12px] text-[#ece9e1] placeholder-[#5f5c54] transition-colors focus:border-[#c99a4e] focus:outline-none"
        />
      </div>

      <div className="flex-1 overflow-y-auto">
        {loading ? (
          <div className="px-4 py-10 text-center font-mono text-[11px] text-[#878379]">
            Loading fleet...
          </div>
        ) : drones.length === 0 ? (
          <div className="px-4 py-10 text-center text-[12px] text-[#878379]">
            {searchQuery.trim() ? "No drones match your search." : "No drones available."}
          </div>
        ) : (
          <ul className="divide-y divide-[#252420]" role="list">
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
                    className={`w-full border-l-2 px-4 py-3 text-left transition-colors ${
                      isSelected
                        ? "border-l-[#c99a4e] bg-[#1a1916]"
                        : "border-l-transparent bg-transparent hover:bg-[#171613]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`} />
                          <span className="truncate text-[13px] font-medium text-[#ece9e1]">
                            {drone.name}
                          </span>
                        </div>
                        <div className="mt-0.5 truncate pl-3.5 font-mono text-[10px] text-[#878379]">
                          {drone.serial_number}
                        </div>
                      </div>
                      <span
                        className={`shrink-0 rounded-[2px] border px-1.5 py-0.5 font-mono text-[9px] font-medium tracking-[0.08em] ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                    </div>

                    <div className="mt-3 flex items-center gap-2.5 pl-3.5">
                      <div className="h-[2px] flex-1 overflow-hidden bg-[#252420]">
                        <div
                          className={`h-full transition-all ${formatBatteryColor(batteryPct)}`}
                          style={{ width: `${Math.max(0, Math.min(100, batteryPct ?? 0))}%` }}
                        />
                      </div>
                      <span className="w-9 text-right font-mono text-[10px] text-[#ece9e1] tabular-nums">
                        {formatNumber(batteryPct, 0, "%")}
                      </span>
                    </div>

                    <div className="mt-2 flex items-center justify-between pl-3.5 font-mono text-[10px] text-[#878379] tabular-nums">
                      <span className="text-[#a6a297]">
                        {formatNumber(telemetry?.altitude_m, 1, "m")}
                      </span>
                      <span className="truncate px-1">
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
