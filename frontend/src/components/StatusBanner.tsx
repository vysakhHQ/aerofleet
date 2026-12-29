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
        className="flex flex-wrap items-center justify-between gap-2 border-b border-[#252420] border-l-2 border-l-[#cf6358] bg-[#161110] px-5 py-2 text-[12px] text-[#dc7d73]"
      >
        <div>
          <strong className="font-medium text-[#ece9e1]">Access restricted.</strong>{" "}
          {errorMessage ??
            "Your account does not have permission to view operator fleet telemetry. Sign in with an operator or admin account."}
        </div>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-[2px] border border-[#cf6358]/50 px-2.5 py-0.5 font-mono text-[10px] tracking-[0.08em] uppercase transition-colors hover:bg-[#cf6358]/15"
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
        className="flex flex-wrap items-center justify-between gap-2 border-b border-[#252420] border-l-2 border-l-[#cf6358] bg-[#161110] px-5 py-2 text-[12px] text-[#dc7d73]"
      >
        <span>{errorMessage ?? "Failed to load fleet snapshot from API."}</span>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-[2px] border border-[#cf6358]/50 px-2.5 py-0.5 font-mono text-[10px] tracking-[0.08em] uppercase transition-colors hover:bg-[#cf6358]/15"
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
        className="border-b border-[#252420] border-l-2 border-l-[#d4a14d] bg-[#16140f] px-5 py-1.5 text-[12px] text-[#dfb367]"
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
        className="border-b border-[#252420] border-l-2 border-l-[#5f5c54] bg-[#10100e] px-5 py-1.5 text-[12px] text-[#a6a297]"
      >
        Live WebSocket stream is disconnected. Showing last received snapshot.
      </div>
    );
  }

  if (loadState === "ready" && totalDrones === 0) {
    return (
      <div
        role="status"
        className="border-b border-[#252420] border-l-2 border-l-[#c99a4e] bg-[#11110f] px-5 py-2 text-[12px] text-[#a6a297]"
      >
        No drones registered for the current operator yet. Provision drones via{" "}
        <code className="font-mono text-[11px] text-[#ece9e1]">POST /api/v1/drones</code> and
        start the simulator.
      </div>
    );
  }

  return null;
}
