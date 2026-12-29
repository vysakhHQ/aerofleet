import type { AppEnvConfig } from "../config/env";
import { computeLiveLinkStatus, hasValidGpsFix } from "../state/fleetSelectors";
import type { DroneResponse, TelemetryResponse } from "../types/api";
import {
  formatBatteryColor,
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

function LedgerCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="px-4 py-2.5">
      <div className="font-mono text-[9px] font-medium tracking-[0.15em] text-[#878379] uppercase">
        {label}
      </div>
      <div className="mt-1 truncate font-mono text-[12px] font-medium text-[#ece9e1] tabular-nums">
        {value}
      </div>
    </div>
  );
}

export function DroneDetailPanel({ drone, telemetry, nowMs, config }: DroneDetailPanelProps) {
  if (!drone) {
    return (
      <aside className="flex flex-col border-t border-[#252420] bg-[#131311] lg:border-t-0 lg:border-l">
        <div className="border-b border-[#252420] px-4 py-3">
          <h2 className="font-mono text-[10px] font-medium tracking-[0.16em] text-[#a6a297] uppercase">
            Drone Telemetry
          </h2>
        </div>
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 py-12 text-center">
          <span className="h-px w-8 bg-[#3a3832]" aria-hidden="true" />
          <span className="text-[12px] text-[#878379]">Select a drone to inspect telemetry.</span>
        </div>
      </aside>
    );
  }

  const linkStatus = computeLiveLinkStatus(drone, telemetry, nowMs, config);
  const linkMeta = LINK_STATUS_META[linkStatus];
  const gpsValid = hasValidGpsFix(telemetry);

  return (
    <aside className="flex min-h-0 flex-col border-t border-[#252420] bg-[#131311] lg:border-t-0 lg:border-l">
      <div className="border-b border-[#252420] px-4 py-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-[14px] font-medium text-[#ece9e1]">{drone.name}</h2>
            <p className="mt-0.5 truncate font-mono text-[10px] text-[#878379]">
              {drone.serial_number}
              {drone.model ? ` · ${drone.model}` : ""}
            </p>
          </div>
          <span
            className={`shrink-0 rounded-[2px] border px-1.5 py-0.5 font-mono text-[9px] font-medium tracking-[0.08em] ${linkMeta.badgeClass}`}
          >
            {linkMeta.label}
          </span>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[10px] text-[#878379]">
          <span>
            DB <span className="text-[#a6a297]">{drone.status}</span>
          </span>
          <span>
            Key <span className="text-[#a6a297]">{drone.api_key_prefix}</span>
          </span>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {!telemetry ? (
          <div className="px-4 py-8 text-[12px] text-[#878379]">
            No telemetry received yet for this drone.
          </div>
        ) : (
          <>
            {/* Primary hero readouts */}
            <div className="grid grid-cols-2 divide-x divide-[#252420] border-b border-[#252420] bg-[#0e0e0c]">
              <div className="px-4 py-3.5">
                <div className="font-mono text-[9px] tracking-[0.16em] text-[#878379] uppercase">
                  Altitude
                </div>
                <div className="mt-1 font-mono text-[18px] font-medium text-[#ece9e1] tabular-nums">
                  {formatNumber(telemetry.altitude_m, 2, " m")}
                </div>
                <div className="mt-1 font-mono text-[10px] text-[#878379] tabular-nums">
                  VS {formatNumber(telemetry.vertical_speed_mps, 2, " m/s")}
                </div>
              </div>

              <div className="px-4 py-3.5">
                <div className="font-mono text-[9px] tracking-[0.16em] text-[#878379] uppercase">
                  Battery
                </div>
                <div className="mt-1 font-mono text-[18px] font-medium text-[#ece9e1] tabular-nums">
                  {formatNumber(telemetry.battery_pct, 1, "%")}
                </div>
                <div className="mt-2 h-[2px] w-full overflow-hidden bg-[#252420]">
                  <div
                    className={`h-full transition-all ${formatBatteryColor(telemetry.battery_pct)}`}
                    style={{ width: `${Math.max(0, Math.min(100, telemetry.battery_pct ?? 0))}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Precision 2-column instrumentation ledger */}
            <div className="grid grid-cols-2 divide-x divide-y divide-[#252420] border-b border-[#252420]">
              <LedgerCell
                label="Voltage"
                value={formatNumber(telemetry.battery_voltage_v, 2, " V")}
              />
              <LedgerCell
                label="Ground Speed"
                value={formatNumber(telemetry.ground_speed_mps, 2, " m/s")}
              />
              <LedgerCell label="Heading" value={formatNumber(telemetry.heading_deg, 1, "°")} />
              <LedgerCell label="Flight Mode" value={telemetry.flight_mode ?? "—"} />
              <LedgerCell
                label="Armed"
                value={telemetry.armed === null ? "—" : telemetry.armed ? "ARMED" : "DISARMED"}
              />
              <LedgerCell
                label="GPS Sats"
                value={telemetry.gps_satellites !== null ? String(telemetry.gps_satellites) : "—"}
              />
              <LedgerCell label="GPS Fix" value={telemetry.gps_fix_type ?? "—"} />
              <LedgerCell
                label="RF Signal"
                value={
                  telemetry.signal_strength_dbm !== null
                    ? `${telemetry.signal_strength_dbm} dBm`
                    : "—"
                }
              />
            </div>

            <div className="border-b border-[#252420] px-4 py-3">
              <div className="flex items-center justify-between">
                <span className="font-mono text-[9px] tracking-[0.16em] text-[#878379] uppercase">
                  GPS Position
                </span>
                <span className="font-mono text-[9px] text-[#878379] tabular-nums">
                  #{telemetry.id}
                </span>
              </div>
              <div className="mt-1 font-mono text-[12px] text-[#ece9e1] tabular-nums">
                {gpsValid
                  ? `${telemetry.latitude.toFixed(6)}, ${telemetry.longitude.toFixed(6)}`
                  : "No valid GPS fix"}
              </div>
            </div>
          </>
        )}

        <div className="space-y-1.5 px-4 py-3 font-mono text-[10px] text-[#878379] tabular-nums">
          <div className="flex justify-between gap-2">
            <span>Recorded (device)</span>
            <span className="text-[#a6a297]">{formatUtcTime(telemetry?.recorded_at)}</span>
          </div>
          <div className="flex justify-between gap-2">
            <span>Received (server)</span>
            <span className="text-[#a6a297]">{formatUtcTime(telemetry?.received_at)}</span>
          </div>
          <div className="flex justify-between gap-2">
            <span>Last seen</span>
            <span className="text-[#a6a297]">
              {formatRelativeAge(drone.last_seen_at ?? telemetry?.received_at, nowMs)}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
