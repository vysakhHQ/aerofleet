import type { AlertSeverity, ConnectionState, LiveLinkStatus } from "../types/api";

export function formatUtcTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "—";
  return new Date(ms).toISOString().slice(11, 19) + " UTC";
}

export function formatRelativeAge(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "never";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "—";
  const sec = Math.max(0, Math.floor((nowMs - ms) / 1000));
  if (sec < 60) return `${sec}s ago`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m ${sec % 60}s ago`;
  const hr = Math.floor(min / 60);
  return `${hr}h ${min % 60}m ago`;
}

export function formatNumber(value: number | null | undefined, digits = 1, unit = ""): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(digits)}${unit}`;
}

export function formatBatteryColor(pct: number | null | undefined): string {
  if (pct === null || pct === undefined) return "bg-slate-600";
  if (pct < 20) return "bg-rose-500";
  if (pct < 40) return "bg-amber-400";
  return "bg-emerald-500";
}

export const LINK_STATUS_META: Record<
  LiveLinkStatus,
  { label: string; badgeClass: string; dotClass: string; hex: string }
> = {
  active_flight: {
    label: "ACTIVE FLIGHT",
    badgeClass: "border-sky-500/40 bg-sky-500/10 text-sky-300",
    dotClass: "bg-sky-400",
    hex: "#38bdf8",
  },
  online: {
    label: "ONLINE",
    badgeClass: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
    dotClass: "bg-emerald-400",
    hex: "#34d399",
  },
  stale: {
    label: "STALE",
    badgeClass: "border-amber-500/40 bg-amber-500/10 text-amber-300",
    dotClass: "bg-amber-400",
    hex: "#fbbf24",
  },
  offline: {
    label: "OFFLINE",
    badgeClass: "border-slate-600/60 bg-slate-800/70 text-slate-400",
    dotClass: "bg-slate-500",
    hex: "#64748b",
  },
};

export function connectionBadgeMeta(
  state: ConnectionState,
  attempt: number,
): { label: string; badgeClass: string; dotClass: string } {
  switch (state) {
    case "connected":
      return {
        label: "WS LIVE",
        badgeClass: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
        dotClass: "bg-emerald-400",
      };
    case "connecting":
      return {
        label: "WS CONNECTING",
        badgeClass: "border-sky-500/40 bg-sky-500/10 text-sky-300",
        dotClass: "bg-sky-400",
      };
    case "reconnecting":
      return {
        label: attempt > 0 ? `WS RECONNECT #${attempt}` : "WS RECONNECTING",
        badgeClass: "border-amber-500/40 bg-amber-500/10 text-amber-300",
        dotClass: "bg-amber-400",
      };
    case "unauthorized":
      return {
        label: "AUTH REQUIRED",
        badgeClass: "border-rose-500/40 bg-rose-500/10 text-rose-300",
        dotClass: "bg-rose-400",
      };
    case "disconnected":
      return {
        label: "WS DISCONNECTED",
        badgeClass: "border-slate-600 bg-slate-800 text-slate-300",
        dotClass: "bg-slate-500",
      };
  }
}

export const ALERT_SEVERITY_META: Record<AlertSeverity, { label: string; badgeClass: string }> = {
  critical: {
    label: "CRITICAL",
    badgeClass: "border-rose-500/50 bg-rose-500/15 text-rose-300",
  },
  warning: {
    label: "WARNING",
    badgeClass: "border-amber-500/50 bg-amber-500/15 text-amber-300",
  },
  info: {
    label: "INFO",
    badgeClass: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  },
};
