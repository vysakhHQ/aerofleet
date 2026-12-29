import { useState } from "react";
import type { AlertResponse, DroneResponse } from "../types/api";
import { ALERT_SEVERITY_META, formatUtcTime } from "../utils/format";

interface AlertsPanelProps {
  alerts: AlertResponse[];
  drones: Record<string, DroneResponse>;
  onAcknowledge: (alertId: string) => Promise<void>;
}

export function AlertsPanel({ alerts, drones, onAcknowledge }: AlertsPanelProps) {
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [ackError, setAckError] = useState<string | null>(null);

  const handleAck = async (alertId: string) => {
    setPendingId(alertId);
    setAckError(null);
    try {
      await onAcknowledge(alertId);
    } catch (error) {
      setAckError(error instanceof Error ? error.message : "Failed to acknowledge alert.");
    } finally {
      setPendingId(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="mb-2 flex items-center justify-between md:hidden">
        <span className="font-mono text-[10px] tracking-[0.12em] text-[#a6a297] uppercase">
          Fleet Alerts
        </span>
        <span className="font-mono text-[10px] text-[#878379] tabular-nums">
          {alerts.filter((a) => !a.resolved_at).length} active ·{" "}
          {alerts.filter((a) => !a.acknowledged).length} unack / {alerts.length}
        </span>
      </div>

      {ackError && (
        <div
          role="alert"
          className="mb-2 border-l-2 border-[#cf6358] bg-[#161110] px-3 py-1.5 text-[12px] text-[#dc7d73]"
        >
          {ackError}
        </div>
      )}

      {alerts.length === 0 ? (
        <div className="flex h-[156px] items-center justify-center border border-[#252420] bg-[#0e0e0c] font-mono text-[11px] text-[#878379]">
          No alerts recorded for this operator.
        </div>
      ) : (
        <div className="max-h-[168px] overflow-auto border border-[#252420] bg-[#0e0e0c]">
          <table className="w-full min-w-[640px] text-left text-[12px]">
            <thead className="sticky top-0 border-b border-[#252420] bg-[#131311] font-mono text-[9px] tracking-[0.14em] text-[#878379] uppercase">
              <tr>
                <th className="px-3 py-2 font-medium">Severity</th>
                <th className="px-3 py-2 font-medium">Drone</th>
                <th className="px-3 py-2 font-medium">Type</th>
                <th className="px-3 py-2 font-medium">Message</th>
                <th className="px-3 py-2 font-medium">Created</th>
                <th className="px-3 py-2 font-medium">State</th>
                <th className="px-3 py-2 text-right font-medium">Ack</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#252420]">
              {alerts.map((alert) => {
                const sev = ALERT_SEVERITY_META[alert.severity];
                const droneName = drones[alert.drone_id]?.name ?? alert.drone_id.slice(0, 8);
                return (
                  <tr key={alert.id} className="transition-colors hover:bg-[#171613]">
                    <td className="px-3 py-2">
                      <span
                        className={`rounded-[2px] border px-1.5 py-0.5 font-mono text-[9px] font-medium tracking-[0.08em] ${sev.badgeClass}`}
                      >
                        {sev.label}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#ece9e1]">
                      {droneName}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#a6a297]">
                      {alert.alert_type}
                    </td>
                    <td className="px-3 py-2 text-[#ece9e1]">{alert.message}</td>
                    <td className="px-3 py-2 font-mono text-[10px] text-[#878379] tabular-nums">
                      {formatUtcTime(alert.created_at)}
                    </td>
                    <td className="px-3 py-2 font-mono text-[10px] tabular-nums">
                      {alert.resolved_at ? (
                        <span className="text-[#878379]">
                          RESOLVED {formatUtcTime(alert.resolved_at)}
                        </span>
                      ) : (
                        <span className="text-[#dfb367]">ACTIVE</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">
                      {alert.acknowledged ? (
                        <span className="font-mono text-[10px] text-[#7fc09a]">
                          ACK {formatUtcTime(alert.acknowledged_at)}
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={pendingId === alert.id}
                          onClick={() => void handleAck(alert.id)}
                          className="rounded-[2px] border border-[#c99a4e]/50 px-2.5 py-0.5 font-mono text-[10px] tracking-[0.06em] text-[#d8b06c] uppercase transition-colors hover:bg-[#c99a4e]/15 disabled:opacity-45"
                        >
                          {pendingId === alert.id ? "Saving..." : "Acknowledge"}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
