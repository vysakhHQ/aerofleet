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
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
          Fleet Alerts
        </span>
        <span className="font-mono text-[10px] text-slate-400">
          {alerts.filter((a) => !a.resolved_at).length} active ·{" "}
          {alerts.filter((a) => !a.acknowledged).length} unack / {alerts.length} total
        </span>
      </div>

      {ackError && (
        <div
          role="alert"
          className="mb-2 rounded border border-rose-500/40 bg-rose-950/40 px-2.5 py-1.5 text-xs text-rose-200"
        >
          {ackError}
        </div>
      )}

      {alerts.length === 0 ? (
        <div className="flex h-[170px] items-center justify-center rounded border border-[#1e293b] bg-[#0e141c] text-xs text-slate-400">
          No alerts recorded for this operator.
        </div>
      ) : (
        <div className="max-h-[175px] overflow-y-auto rounded border border-[#1e293b] bg-[#0e141c]">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 border-b border-[#1e293b] bg-[#111821] text-[10px] tracking-wider text-slate-400 uppercase">
              <tr>
                <th className="px-2.5 py-1.5 font-medium">Severity</th>
                <th className="px-2.5 py-1.5 font-medium">Drone</th>
                <th className="px-2.5 py-1.5 font-medium">Type</th>
                <th className="px-2.5 py-1.5 font-medium">Message</th>
                <th className="px-2.5 py-1.5 font-medium">Created</th>
                <th className="px-2.5 py-1.5 font-medium">State</th>
                <th className="px-2.5 py-1.5 text-right font-medium">Ack</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1e293b]">
              {alerts.map((alert) => {
                const sev = ALERT_SEVERITY_META[alert.severity];
                const droneName = drones[alert.drone_id]?.name ?? alert.drone_id.slice(0, 8);
                return (
                  <tr key={alert.id} className="hover:bg-[#141c26]">
                    <td className="px-2.5 py-1.5">
                      <span
                        className={`rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold ${sev.badgeClass}`}
                      >
                        {sev.label}
                      </span>
                    </td>
                    <td className="px-2.5 py-1.5 font-mono text-[11px] text-slate-200">
                      {droneName}
                    </td>
                    <td className="px-2.5 py-1.5 font-mono text-[11px] text-slate-300">
                      {alert.alert_type}
                    </td>
                    <td className="px-2.5 py-1.5 text-slate-200">{alert.message}</td>
                    <td className="px-2.5 py-1.5 font-mono text-[10px] text-slate-400 tabular-nums">
                      {formatUtcTime(alert.created_at)}
                    </td>
                    <td className="px-2.5 py-1.5 font-mono text-[10px] tabular-nums">
                      {alert.resolved_at ? (
                        <span className="text-slate-400">
                          RESOLVED {formatUtcTime(alert.resolved_at)}
                        </span>
                      ) : (
                        <span className="text-amber-300">ACTIVE</span>
                      )}
                    </td>
                    <td className="px-2.5 py-1.5 text-right">
                      {alert.acknowledged ? (
                        <span className="font-mono text-[10px] text-emerald-400">
                          ACK {formatUtcTime(alert.acknowledged_at)}
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={pendingId === alert.id}
                          onClick={() => void handleAck(alert.id)}
                          className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-200 hover:bg-amber-500/20 disabled:opacity-50"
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
