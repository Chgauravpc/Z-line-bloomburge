import { useState, type FormEvent, type ReactNode } from "react";
import { Lock } from "lucide-react";
import { ZLBrand } from "./brand";
import { sessionAuth, useSessionAuthed } from "@/lib/session-auth";

export function LoginGate({ children }: { children: ReactNode }) {
  const authed = useSessionAuthed();
  if (!authed) return <LoginScreen />;
  return <>{children}</>;
}

function LoginScreen() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const ok = sessionAuth.attempt(username.trim(), password);
    if (!ok) setError("Access denied — invalid credentials");
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <section className="flex min-h-[420px] w-full max-w-sm items-center justify-center rounded-lg border border-hairline bg-card">
        <form onSubmit={submit} className="w-[300px] space-y-3">
          <div className="mb-2 flex flex-col items-center gap-2 text-center">
            <ZLBrand />
            <div className="mt-1 text-[10px] tracking-[0.22em] text-muted-foreground uppercase">
              Terminal Access Required
            </div>
          </div>

          <div className="rounded-md border border-hairline p-0.5 text-center text-[11px] font-medium tracking-wider uppercase">
            <span className="block rounded bg-foreground px-2 py-1.5 text-background">Log in</span>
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
            autoComplete="current-password"
            className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
          />

          {error && <p className="text-[11.5px] text-down">{error}</p>}

          <button
            type="submit"
            className="w-full rounded-md bg-primary py-2.5 text-[13px] font-semibold tracking-wider text-primary-foreground transition hover:opacity-90"
          >
            Connect
          </button>
        </form>
      </section>
    </div>
  );
}
