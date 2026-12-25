import { type FormEvent, useState } from "react";
import { ApiError } from "../services/apiClient";

type AuthMode = "login" | "register";

interface AuthScreenProps {
  notice?: string | null;
  onLogin: (email: string, password: string) => Promise<void>;
  onRegister: (email: string, fullName: string, password: string) => Promise<void>;
}

export function AuthScreen({ notice, onLogin, onRegister }: AuthScreenProps) {
  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const switchMode = (next: AuthMode) => {
    setMode(next);
    setErrorMessage(null);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorMessage(null);
    setSubmitting(true);
    try {
      if (mode === "login") {
        await onLogin(email.trim(), password);
      } else {
        await onRegister(email.trim(), fullName.trim(), password);
      }
    } catch (error) {
      if (error instanceof ApiError) {
        setErrorMessage(error.message);
      } else {
        setErrorMessage("Unable to reach the AeroFleet API. Ensure the backend server is running.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#0b0f14] px-4 py-8 text-slate-100">
      <div className="w-full max-w-md rounded border border-[#1e293b] bg-[#111821] p-6">
        <div className="mb-5 flex items-center gap-3">
          <span
            className="inline-flex h-8 w-8 items-center justify-center rounded border border-sky-500/40 bg-sky-500/10 text-sky-300"
            aria-hidden="true"
          >
            <svg viewBox="0 0 24 24" className="h-4 w-4 fill-current">
              <path d="M12 2L4.5 20.29l.71.71L12 18l6.79 3 .71-.71z" />
            </svg>
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-semibold tracking-tight text-slate-100">AeroFleet</h1>
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                OPS
              </span>
            </div>
            <p className="text-xs text-slate-400">Operator Telemetry Console</p>
          </div>
        </div>

        <div
          role="tablist"
          aria-label="Authentication mode"
          className="mb-4 grid grid-cols-2 gap-1 rounded border border-[#1e293b] bg-[#0b0f14] p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            onClick={() => switchMode("login")}
            className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === "login"
                ? "bg-sky-500/15 text-sky-300"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            onClick={() => switchMode("register")}
            className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === "register"
                ? "bg-sky-500/15 text-sky-300"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Create account
          </button>
        </div>

        {notice && (
          <div
            role="status"
            className="mb-3 rounded border border-amber-500/40 bg-amber-950/40 px-3 py-2 text-xs text-amber-200"
          >
            {notice}
          </div>
        )}

        {errorMessage && (
          <div
            role="alert"
            className="mb-3 rounded border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
          >
            {errorMessage}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3.5">
          {mode === "register" && (
            <div>
              <label
                htmlFor="auth-full-name"
                className="mb-1 block text-[11px] font-medium tracking-wide text-slate-300 uppercase"
              >
                Full name
              </label>
              <input
                id="auth-full-name"
                type="text"
                required
                maxLength={120}
                autoComplete="name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Jane Operator"
                className="w-full rounded border border-slate-700 bg-[#0b0f14] px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>
          )}

          <div>
            <label
              htmlFor="auth-email"
              className="mb-1 block text-[11px] font-medium tracking-wide text-slate-300 uppercase"
            >
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="operator@example.com"
              className="w-full rounded border border-slate-700 bg-[#0b0f14] px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="auth-password"
              className="mb-1 block text-[11px] font-medium tracking-wide text-slate-300 uppercase"
            >
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              required
              minLength={mode === "register" ? 12 : 1}
              maxLength={128}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={mode === "register" ? "Minimum 12 characters" : "Enter password"}
              className="w-full rounded border border-slate-700 bg-[#0b0f14] px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded border border-sky-500/50 bg-sky-600/20 px-4 py-2 text-sm font-medium text-sky-200 transition-colors hover:bg-sky-600/30 disabled:opacity-50"
          >
            {submitting
              ? mode === "login"
                ? "Signing in..."
                : "Creating account..."
              : mode === "login"
                ? "Sign in"
                : "Create operator account"}
          </button>
        </form>

        <p className="mt-4 text-center text-[11px] text-slate-500">
          Sessions use HttpOnly cookies with CSRF protection. New accounts receive the{" "}
          <span className="font-mono text-slate-400">operator</span> role.
        </p>
      </div>
    </div>
  );
}
