import { useState } from "react";
import { Lock } from "lucide-react";
import type { Credentials } from "@/lib/repositories/auth-repository";

export function MessagingAuthForm({
  login,
  register,
  busy,
  error,
}: {
  login: (creds: Credentials) => void;
  register: (creds: Credentials) => void;
  busy: boolean;
  error: string | null;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) return;
    (mode === "login" ? login : register)({ username: username.trim(), password });
  };

  return (
    <section className="flex min-h-[420px] items-center justify-center rounded-lg border border-hairline bg-card">
      <form onSubmit={submit} className="w-[300px] space-y-3">
        <div className="flex rounded-md border border-hairline p-0.5 text-[11px] font-medium tracking-wider uppercase">
          <button
            type="button"
            onClick={() => setMode("login")}
            className={`flex-1 rounded px-2 py-1.5 ${mode === "login" ? "bg-foreground text-background" : "text-muted-foreground"}`}
          >
            Log in
          </button>
          <button
            type="button"
            onClick={() => setMode("register")}
            className={`flex-1 rounded px-2 py-1.5 ${mode === "register" ? "bg-foreground text-background" : "text-muted-foreground"}`}
          >
            Register
          </button>
        </div>

        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder="username"
          autoComplete="username"
          className="w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
        />
        <input
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          type="password"
          placeholder="password"
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          className="w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
        />

        {error && <p className="text-[11.5px] text-destructive">{error}</p>}

        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-md bg-primary py-2.5 text-[13px] font-semibold tracking-wider text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
        >
          {busy ? "Working…" : mode === "login" ? "Log in" : "Register"}
        </button>

        <p className="flex items-start gap-1.5 text-[10.5px] leading-relaxed text-muted-foreground">
          <Lock className="mt-0.5 h-3 w-3 shrink-0" />
          Messages are end-to-end encrypted with a Double Ratchet (Olm) — your private keys never
          leave this browser. Single-device only: logging in from a new browser creates a new
          identity, with no cross-device key sync.
        </p>
      </form>
    </section>
  );
}
