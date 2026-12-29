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
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#0c0c0b] px-4 py-10 text-[#ece9e1]">
      <div className="w-full max-w-[400px] border border-[#252420] bg-[#131311]">
        <div className="border-b border-[#252420] px-7 pt-7 pb-6">
          <div className="flex items-center gap-3">
            <svg
              viewBox="0 0 24 24"
              className="h-5 w-5 shrink-0 text-[#c99a4e]"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.35"
              aria-hidden="true"
            >
              <path d="M12 3l6.5 16.5-6.5-3.5-6.5 3.5L12 3z" />
            </svg>
            <h1 className="text-[20px] font-medium tracking-[-0.02em] text-[#ece9e1]">
              AeroFleet
            </h1>
          </div>
          <p className="mt-2 font-mono text-[10px] tracking-[0.2em] text-[#878379] uppercase">
            Flight Operations Console
          </p>
        </div>

        <div
          role="tablist"
          aria-label="Authentication mode"
          className="grid grid-cols-2 border-b border-[#252420]"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            onClick={() => switchMode("login")}
            className={`border-b-2 py-3 text-[11px] font-medium tracking-[0.12em] uppercase transition-colors ${
              mode === "login"
                ? "border-[#c99a4e] text-[#ece9e1]"
                : "border-transparent text-[#878379] hover:text-[#ece9e1]"
            }`}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            onClick={() => switchMode("register")}
            className={`border-b-2 py-3 text-[11px] font-medium tracking-[0.12em] uppercase transition-colors ${
              mode === "register"
                ? "border-[#c99a4e] text-[#ece9e1]"
                : "border-transparent text-[#878379] hover:text-[#ece9e1]"
            }`}
          >
            Create account
          </button>
        </div>

        <div className="px-7 py-6">
          {notice && (
            <div
              role="status"
              className="mb-4 border-l-2 border-[#d4a14d] bg-[#1a1813] px-3 py-2 text-xs text-[#dfb367]"
            >
              {notice}
            </div>
          )}

          {errorMessage && (
            <div
              role="alert"
              className="mb-4 border-l-2 border-[#cf6358] bg-[#1a1211] px-3 py-2 text-xs text-[#dc7d73]"
            >
              {errorMessage}
            </div>
          )}

          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            {mode === "register" && (
              <div>
                <label
                  htmlFor="auth-full-name"
                  className="mb-1.5 block font-mono text-[10px] tracking-[0.14em] text-[#a6a297] uppercase"
                >
                  Full name
                </label>
                <input
                  id="auth-full-name"
                  name="full_name"
                  type="text"
                  required
                  maxLength={120}
                  autoComplete="name"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Jane Operator"
                  className="w-full rounded-[2px] border border-[#252420] bg-[#090908] px-3 py-2.5 text-[13px] text-[#ece9e1] placeholder-[#5f5c54] transition-colors focus:border-[#c99a4e] focus:outline-none"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="auth-email"
                className="mb-1.5 block font-mono text-[10px] tracking-[0.14em] text-[#a6a297] uppercase"
              >
                Email
              </label>
              <input
                id="auth-email"
                name="email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="operator@example.com"
                className="w-full rounded-[2px] border border-[#252420] bg-[#090908] px-3 py-2.5 text-[13px] text-[#ece9e1] placeholder-[#5f5c54] transition-colors focus:border-[#c99a4e] focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="auth-password"
                className="mb-1.5 block font-mono text-[10px] tracking-[0.14em] text-[#a6a297] uppercase"
              >
                Password
              </label>
              <input
                id="auth-password"
                name="password"
                type="password"
                required
                minLength={mode === "register" ? 12 : 1}
                maxLength={128}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "register" ? "Minimum 12 characters" : "Enter password"}
                className="w-full rounded-[2px] border border-[#252420] bg-[#090908] px-3 py-2.5 text-[13px] text-[#ece9e1] placeholder-[#5f5c54] transition-colors focus:border-[#c99a4e] focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="mt-1 w-full rounded-[2px] bg-[#ece9e1] px-4 py-2.5 text-[12px] font-medium tracking-[0.06em] text-[#0c0c0b] uppercase transition-colors hover:bg-[#c99a4e] disabled:opacity-45"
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
        </div>

        <div className="border-t border-[#252420] px-7 py-3.5 text-center font-mono text-[10px] leading-relaxed text-[#878379]">
          HttpOnly cookie session · CSRF verified · role:{" "}
          <span className="text-[#a6a297]">operator</span>
        </div>
      </div>
    </div>
  );
}
