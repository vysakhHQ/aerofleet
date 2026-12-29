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
  if (pct === null || pct === undefined) return "bg-[#4f4c45]";
  if (pct < 20) return "bg-[#cf6358]";
  if (pct < 40) return "bg-[#d4a14d]";
  return "bg-[#68b287]";
}

export const LINK_STATUS_META: Record<
  LiveLinkStatus,
  { label: string; badgeClass: string; dotClass: string; hex: string }
> = {
  active_flight: {
    label: "IN FLIGHT",
    badgeClass: "border-[#c99a4e]/60 text-[#d8b06c]",
    dotClass: "bg-[#c99a4e]",
    hex: "#c99a4e",
  },
  online: {
    label: "ONLINE",
    badgeClass: "border-[#68b287]/50 text-[#7fc09a]",
    dotClass: "bg-[#68b287]",
    hex: "#68b287",
  },
  stale: {
    label: "STALE",
    badgeClass: "border-[#d4a14d]/50 text-[#dfb367]",
    dotClass: "bg-[#d4a14d]",
    hex: "#d4a14d",
  },
  offline: {
    label: "OFFLINE",
    badgeClass: "border-[#3a3832] text-[#878379]",
    dotClass: "bg-[#5f5c54]",
    hex: "#736f66",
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
        badgeClass: "text-[#7fc09a]",
        dotClass: "bg-[#68b287]",
      };
    case "connecting":
      return {
        label: "WS CONNECTING",
        badgeClass: "text-[#d8b06c]",
        dotClass: "bg-[#c99a4e]",
      };
    case "reconnecting":
      return {
        label: attempt > 0 ? `WS RECONNECT #${attempt}` : "WS RECONNECTING",
        badgeClass: "text-[#dfb367]",
        dotClass: "bg-[#d4a14d]",
      };
    case "unauthorized":
      return {
        label: "AUTH REQUIRED",
        badgeClass: "text-[#dc7d73]",
        dotClass: "bg-[#cf6358]",
      };
    case "disconnected":
      return {
        label: "WS DISCONNECTED",
        badgeClass: "text-[#878379]",
        dotClass: "bg-[#5f5c54]",
      };
  }
}

export const ALERT_SEVERITY_META: Record<AlertSeverity, { label: string; badgeClass: string }> = {
  critical: {
    label: "CRITICAL",
    badgeClass: "border-[#cf6358]/60 text-[#dc7d73]",
  },
  warning: {
    label: "WARNING",
    badgeClass: "border-[#d4a14d]/50 text-[#dfb367]",
  },
  info: {
    label: "INFO",
    badgeClass: "border-[#3a3832] text-[#a6a297]",
  },
};
