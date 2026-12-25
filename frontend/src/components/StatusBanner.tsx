import type { ConnectionState } from "../types/api";

interface StatusBannerProps {
  loadState: "loading" | "ready" | "error";
  errorMessage: string | null;
  connectionState: ConnectionState;
  reconnectAttempt: number;
  totalDrones: number;
  onRetry: () => void;
}

export function StatusBanner({
  loadState,
  errorMessage,
  connectionState,
  reconnectAttempt,
  totalDrones,
  onRetry,
}: StatusBannerProps) {
  if (connectionState === "unauthorized") {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-2 border-b border-rose-500/40 bg-rose-950/50 px-4 py-2 text-xs text-rose-200"
      >
        <div>
          <strong className="font-semibold">Operator authorization required.</strong>{" "}
          {errorMessage ??
            "The backend rejected this session (HTTP 401/403). Verify ENABLE_DEV_OPERATOR_CONTEXT and DEV_OPERATOR_EMAIL in development (full JWT login arrives in Milestone 4)."}
        </div>
        <button
          type="button"
          onClick={onRetry}
          className="rounded border border-rose-400/50 bg-rose-900/50 px-2.5 py-0.5 text-[11px] font-medium hover:bg-rose-800/60"
        >
          Retry Check
        </button>
      </div>
    );
  }

  if (loadState === "error") {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-2 border-b border-rose-500/40 bg-rose-950/40 px-4 py-2 text-xs text-rose-200"
      >
        <span>{errorMessage ?? "Failed to load fleet snapshot from API."}</span>
        <button
          type="button"
          onClick={onRetry}
          className="rounded border border-rose-400/50 bg-rose-900/50 px-2.5 py-0.5 text-[11px] font-medium hover:bg-rose-800/60"
        >
          Retry
        </button>
      </div>
    );
  }

  if (connectionState === "reconnecting") {
    return (
      <div
        role="status"
        className="border-b border-amber-500/30 bg-amber-950/40 px-4 py-1.5 text-xs text-amber-200"
      >
        Live WebSocket disconnected. Reconnecting (attempt {Math.max(1, reconnectAttempt)}) with
        exponential backoff; data will resynchronize automatically once connected.
      </div>
    );
  }

  if (connectionState === "disconnected" && loadState === "ready") {
    return (
      <div
        role="status"
        className="border-b border-slate-700 bg-slate-900 px-4 py-1.5 text-xs text-slate-300"
      >
        Live WebSocket stream is disconnected. Showing last received snapshot.
      </div>
    );
  }

  if (loadState === "ready" && totalDrones === 0) {
    return (
      <div
        role="status"
        className="border-b border-slate-700 bg-slate-900/80 px-4 py-2 text-xs text-slate-300"
      >
        No drones registered for the current operator yet. Provision drones via{" "}
        <code className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[11px] text-sky-300">
          POST /api/v1/drones
        </code>{" "}
        and start the simulator.
      </div>
    );
  }

  return null;
}
