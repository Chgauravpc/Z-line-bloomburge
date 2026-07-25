import { useState, type FormEvent, type ReactNode } from "react";
import { Lock } from "lucide-react";
import { ZLBrand } from "./brand";
import { sessionAuth, useSession } from "@/lib/session-auth";

export function LoginGate({ children }: { children: ReactNode }) {
  const session = useSession();

  // Hold the shell back until /api/auth/me settles, or a reload with a valid cookie
  // flashes the login screen before the answer arrives.
  if (session.status === "checking") return <Checking />;
  if (!session.username) return <LoginScreen />;
  return <>{children}</>;
}

function Checking() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="flex flex-col items-center gap-3">
        <ZLBrand size={96} />
        <div className="text-[10px] tracking-[0.22em] text-muted-foreground uppercase">
          Establishing session…
        </div>
      </div>
    </div>
  );
}

function LoginScreen() {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const name = username.trim();
    if (!name || !password || busy) return;
    setError(null);
    setBusy(true);
    try {
      await (mode === "login" ? sessionAuth.login : sessionAuth.register).call(sessionAuth, {
        username: name,
        password,
      });
    } catch (err) {
      // The backend's 400/401/409 detail is the useful message ("username already taken",
      // "password must be at least 8 characters") -- show it rather than a generic denial.
      setError(err instanceof Error ? err.message : "could not reach the terminal backend");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <section className="flex min-h-[420px] w-full max-w-sm items-center justify-center rounded-lg border border-hairline bg-card">
        <form onSubmit={submit} className="w-[300px] space-y-3">
          <div className="mb-2 flex flex-col items-center gap-2 text-center">
            <ZLBrand size={72} />
            <div className="mt-1 text-[10px] tracking-[0.22em] text-muted-foreground uppercase">
              Terminal Access Required
            </div>
          </div>

          <div className="flex rounded-md border border-hairline p-0.5 text-[11px] font-medium tracking-wider uppercase">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`flex-1 rounded px-2 py-1.5 ${mode === "login" ? "bg-foreground text-background" : "text-muted-foreground"}`}
            >
              Log in
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
              className={`flex-1 rounded px-2 py-1.5 ${mode === "register" ? "bg-foreground text-background" : "text-muted-foreground"}`}
            >
              Register
            </button>
          </div>

          <input
            autoFocus
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="username"
            autoComplete="username"
            className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
          />
          <input
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            type="password"
            placeholder="password"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
          />

          {error && <p className="text-[11.5px] text-down">{error}</p>}

          <button
            type="submit"
            disabled={busy}
            className="w-full rounded-md bg-primary py-2.5 text-[13px] font-semibold tracking-wider text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
          >
            {busy ? "Connecting…" : "Connect"}
          </button>

          <p className="flex items-start gap-1.5 text-[10.5px] leading-relaxed text-muted-foreground">
            <Lock className="mt-0.5 h-3 w-3 shrink-0" />
            Accounts live in the terminal backend. The MSG tab asks for this password again to
            unlock the encryption keys it holds only in this browser.
          </p>
        </form>
      </section>
    </div>
  );
}
