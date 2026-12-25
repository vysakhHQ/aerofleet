import type { AppEnvConfig } from "../config/env";
import { computeLiveLinkStatus, hasValidGpsFix } from "../state/fleetSelectors";
import type { DroneResponse, TelemetryResponse } from "../types/api";
import {
  formatNumber,
  formatRelativeAge,
  formatUtcTime,
  LINK_STATUS_META,
} from "../utils/format";

interface DroneDetailPanelProps {
  drone: DroneResponse | null;
  telemetry: TelemetryResponse | undefined;
  nowMs: number;
  config: Pick<AppEnvConfig, "onlineThresholdMs" | "staleThresholdMs">;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-[#1e293b] bg-[#0e141c] px-2.5 py-2">
      <div className="text-[10px] tracking-wider text-slate-400 uppercase">{label}</div>
      <div className="mt-0.5 truncate font-mono text-xs font-semibold text-slate-100 tabular-nums">
        {value}
      </div>
    </div>
  );
}

export function DroneDetailPanel({ drone, telemetry, nowMs, config }: DroneDetailPanelProps) {
  if (!drone) {
    return (
      <aside className="flex flex-col border-t border-[#1e293b] bg-[#111821] p-4 lg:border-t-0 lg:border-l">
        <h2 className="text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
          Drone Telemetry
        </h2>
        <div className="flex flex-1 items-center justify-center py-8 text-xs text-slate-400">
          Select a drone to inspect telemetry.
        </div>
      </aside>
    );
  }

  const linkStatus = computeLiveLinkStatus(drone, telemetry, nowMs, config);
  const linkMeta = LINK_STATUS_META[linkStatus];
  const gpsValid = hasValidGpsFix(telemetry);

  return (
    <aside className="flex min-h-0 flex-col border-t border-[#1e293b] bg-[#111821] lg:border-t-0 lg:border-l">
      <div className="border-b border-[#1e293b] px-3 py-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-slate-100">{drone.name}</h2>
            <p className="truncate font-mono text-[10px] text-slate-400">
              {drone.serial_number} {drone.model ? `· ${drone.model}` : ""}
            </p>
          </div>
          <span
            className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold ${linkMeta.badgeClass}`}
          >
            {linkMeta.label}
          </span>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-2 font-mono text-[10px]">
          <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-slate-300">
            DB status: <span className="text-slate-100">{drone.status}</span>
          </span>
          <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-slate-300">
            Key prefix: <span className="text-slate-100">{drone.api_key_prefix}</span>
          </span>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {!telemetry ? (
          <div className="rounded border border-slate-700/70 bg-[#0e141c] p-3 text-xs text-slate-400">
            No telemetry received yet for this drone.
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2">
              <Metric label="Battery" value={formatNumber(telemetry.battery_pct, 1, "%")} />
              <Metric label="Voltage" value={formatNumber(telemetry.battery_voltage_v, 2, " V")} />
              <Metric label="Altitude" value={formatNumber(telemetry.altitude_m, 2, " m")} />
              <Metric
                label="Ground Speed"
                value={formatNumber(telemetry.ground_speed_mps, 2, " m/s")}
              />
              <Metric
                label="Vertical Speed"
                value={formatNumber(telemetry.vertical_speed_mps, 2, " m/s")}
              />
              <Metric label="Heading" value={formatNumber(telemetry.heading_deg, 1, "°")} />
              <Metric label="Flight Mode" value={telemetry.flight_mode ?? "—"} />
              <Metric
                label="Armed"
                value={
                  telemetry.armed === null ? "—" : telemetry.armed ? "ARMED" : "DISARMED"
                }
              />
              <Metric
                label="GPS Sats"
                value={telemetry.gps_satellites !== null ? String(telemetry.gps_satellites) : "—"}
              />
              <Metric label="GPS Fix" value={telemetry.gps_fix_type ?? "—"} />
              <Metric
                label="RF Signal"
                value={
                  telemetry.signal_strength_dbm !== null
                    ? `${telemetry.signal_strength_dbm} dBm`
                    : "—"
                }
              />
              <Metric
                label="Sample ID"
                value={`#${telemetry.id}`}
              />
            </div>

            <div className="mt-2 rounded border border-[#1e293b] bg-[#0e141c] px-2.5 py-2">
              <div className="text-[10px] tracking-wider text-slate-400 uppercase">
                GPS Position
              </div>
              <div className="mt-0.5 font-mono text-xs text-slate-100 tabular-nums">
                {gpsValid
                  ? `${telemetry.latitude.toFixed(6)}, ${telemetry.longitude.toFixed(6)}`
                  : "No valid GPS fix"}
              </div>
            </div>
          </>
        )}

        <div className="mt-2 space-y-1 rounded border border-[#1e293b] bg-[#0e141c] px-2.5 py-2 font-mono text-[10px] text-slate-400 tabular-nums">
          <div className="flex justify-between">
            <span>Recorded (device)</span>
            <span className="text-slate-200">{formatUtcTime(telemetry?.recorded_at)}</span>
          </div>
          <div className="flex justify-between">
            <span>Received (server)</span>
            <span className="text-slate-200">{formatUtcTime(telemetry?.received_at)}</span>
          </div>
          <div className="flex justify-between">
            <span>Last seen</span>
            <span className="text-slate-200">
              {formatRelativeAge(drone.last_seen_at ?? telemetry?.received_at, nowMs)}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
