import { useState, type FormEvent, type ReactNode } from "react";
import { useNavigate } from "@tanstack/react-router";
import { Lock, Eye, EyeOff, AlertTriangle, Timer } from "lucide-react";
import { ZLBrand } from "./brand";
import { sessionAuth, useSession } from "@/lib/session-auth";
import { justRegisteredStore } from "@/lib/just-registered";
import { ApiError } from "@/lib/repositories/api-client";
import { ForgotPassword } from "./forgot-password";
import {
  MIN_PASSWORD_CHARS,
  MAX_PASSWORD_BYTES,
  passwordBytes,
  passwordHint,
  strengthOf,
} from "@/lib/password-rules";

function retryPhrase(sec: number): string {
  if (sec < 60) return `${sec} second${sec === 1 ? "" : "s"}`;
  const mins = Math.ceil(sec / 60);
  return `${mins} minute${mins === 1 ? "" : "s"}`;
}

export function LoginGate({ children }: { children: ReactNode }) {
  const session = useSession();

  // Hold the shell back until /api/auth/me settles, or a reload with a valid cookie
  // flashes the login screen before the answer arrives.
  if (session.status === "checking") return <Checking />;
  // AUTH13, and the ordering matters: this is checked BEFORE the signed-out branch, because a
  // provider outage can happen to someone who is signed in (a refresh that failed) and to
  // someone who is not (a sign-in attempted during the outage). Both need the explicit state
  // rather than a login form that cannot succeed. RUNBOOK section 4.10: never a blank terminal,
  // never a silent logout.
  if (session.status === "unavailable") return <SignInUnavailable />;
  if (!session.username) return <LoginScreen />;
  return <>{children}</>;
}

function SignInUnavailable() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="flex max-w-md flex-col items-center gap-4 text-center">
        <ZLBrand size={72} />
        <div className="flex items-center gap-2 text-[11px] tracking-[0.22em] text-down uppercase">
          <AlertTriangle className="h-4 w-4" />
          Sign-in unavailable
        </div>
        <p className="text-sm text-muted-foreground">
          The identity provider could not be reached, so sign-in and session renewal are temporarily
          unavailable. Market data and the rest of the terminal are unaffected for anyone already
          signed in.
        </p>
        <p className="text-xs text-muted-foreground">
          This is an outage, not a problem with your password. Nothing has been signed out.
        </p>
        <button
          type="button"
          onClick={() => sessionAuth.retryAfterOutage()}
          className="mt-1 border border-border px-4 py-2 text-[11px] tracking-[0.18em] uppercase hover:bg-muted"
        >
          Try again
        </button>
      </div>
    </div>
  );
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
  const [recovering, setRecovering] = useState(false);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [reveal, setReveal] = useState(false);
  const [capsOn, setCapsOn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [throttled, setThrottled] = useState<number | null>(null);
  const [inviteCode, setInviteCode] = useState("");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();

  const bytes = passwordBytes(password);
  const tooLong = bytes > MAX_PASSWORD_BYTES;
  const strength = strengthOf(password);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const name = username.trim();
    if (!name || !password || busy) return;
    setError(null);
    setThrottled(null);
    setBusy(true);
    try {
      // The two modes end in different places, which is the whole point of separating them
      // here rather than sharing one call. Registering leads to /profile because a brand-new
      // account has no profile and the tab strip gives it no reason to look for one; logging
      // in leads to the grid, which is what a returning user came for.
      //
      // Both navigate explicitly rather than relying on where the router happened to be. That
      // does mean a deep link is not resumed after login -- someone opening a shared
      // /company/NVDA link lands on the overview instead. Deliberate for now, and a one-line
      // change if it turns out to be the wrong trade.
      if (mode === "register") {
        // Omitted rather than sent empty when blank, so the request looks the same as one from a
        // deployment that never had an invite gate. The server treats "" and absent identically,
        // so this is for the reader rather than the parser.
        const code = inviteCode.trim();
        await sessionAuth.register({ username: name, password, inviteCode: code || undefined });
        // Set before navigating so /profile renders the signup framing on its first paint
        // rather than flipping into it a frame later.
        justRegisteredStore.set(true);
        await navigate({ to: "/profile" });
      } else {
        await sessionAuth.login({ username: name, password });
        await navigate({ to: "/" });
      }
    } catch (err) {
      // A 429 is a different thing from a rejected credential and has to read that way --
      // told "invalid username or password" while actually rate-limited, the user retypes a
      // correct password over and over and every attempt extends the block.
      if (err instanceof ApiError && err.status === 429) {
        setThrottled(err.retryAfterSec ?? 0);
      } else {
        // The backend's 400/401/409 detail is the useful message ("username already taken",
        // "password must be at least 8 characters") -- show it rather than a generic denial.
        setError(err instanceof Error ? err.message : "could not reach the terminal backend");
      }
    } finally {
      setBusy(false);
    }
  };

  const onPasswordKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    const state = e.getModifierState?.("CapsLock");
    if (typeof state === "boolean") setCapsOn(state);
  };

  if (recovering) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <section className="flex min-h-[420px] w-full max-w-sm items-center justify-center rounded-lg border border-hairline bg-card shadow-panel">
          <ForgotPassword onBack={() => setRecovering(false)} />
        </section>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <section className="flex min-h-[420px] w-full max-w-sm items-center justify-center rounded-lg border border-hairline bg-card shadow-panel">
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
          <div className="relative">
            <input
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onKeyUp={onPasswordKey}
              onKeyDown={onPasswordKey}
              onBlur={() => setCapsOn(false)}
              type={reveal ? "text" : "password"}
              placeholder="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              aria-describedby={mode === "register" ? "password-help" : undefined}
              className="mono w-full rounded-md border border-hairline bg-background py-2 pr-10 pl-3 text-[13px] outline-none focus:border-primary"
            />
            <button
              type="button"
              onClick={() => setReveal((v) => !v)}
              aria-label={reveal ? "Hide password" : "Show password"}
              aria-pressed={reveal}
              title={reveal ? "Hide password" : "Show password"}
              className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground transition hover:text-foreground"
            >
              {reveal ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
          </div>

          {capsOn && (
            <p className="flex items-center gap-1.5 text-[11px] text-primary">
              <AlertTriangle className="h-3 w-3 shrink-0" />
              Caps Lock is on
            </p>
          )}

          {mode === "register" && password.length > 0 && (
            <div id="password-help" className="space-y-1">
              <div className="flex items-center gap-2">
                <div className="flex h-1 flex-1 gap-0.5" aria-hidden="true">
                  {[1, 2, 3].map((step) => (
                    <div
                      key={step}
                      className={`h-full flex-1 rounded-full ${
                        strength.score >= step ? strength.tone : "bg-surface-2"
                      }`}
                    />
                  ))}
                </div>
                <span className="mono text-[10px] tracking-wider text-muted-foreground uppercase">
                  {strength.label}
                </span>
              </div>
              <p className="text-[10.5px] text-muted-foreground">{passwordHint(password)}</p>
            </div>
          )}

          {mode === "register" && (
            <div className="space-y-1">
              <input
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value)}
                placeholder="invite code"
                autoComplete="off"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                aria-describedby="invite-help"
                className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
              {/* Deliberately not labelled "optional" or "required": the browser cannot tell which
                  it is. Registration is invite-gated by default, and the ONE exception is the
                  first account on a brand-new deployment. Saying that plainly is more useful than
                  a label that would be wrong half the time -- and if it is wrong, the server's own
                  400 ("an invite code is required to register") already renders below. */}
              <p id="invite-help" className="text-[10.5px] text-muted-foreground">
                Needed unless you are the first account on a new deployment. Ask an administrator.
              </p>
            </div>
          )}

          {throttled !== null && (
            <p className="flex items-start gap-1.5 rounded-md border border-primary/40 bg-primary/10 px-2 py-1.5 text-[11.5px] text-foreground">
              <Timer className="mt-0.5 h-3 w-3 shrink-0 text-primary" />
              <span>
                Too many attempts from this address.
                {throttled > 0
                  ? ` Try again in about ${retryPhrase(throttled)}.`
                  : " Try again shortly."}{" "}
                <span className="text-muted-foreground">
                  Your credentials were not checked, so retyping will not help until then.
                </span>
              </span>
            </p>
          )}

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

          {/* Recovery reaches only accounts that supplied an address -- `users.email` is
              nullable and every account predating U4 has none. The flow itself repeats that
              caveat rather than this link promising something it cannot always deliver. */}
          {mode === "login" && (
            <button
              type="button"
              onClick={() => setRecovering(true)}
              className="w-full text-[10.5px] text-muted-foreground transition hover:text-foreground"
            >
              Forgot your password?
            </button>
          )}
        </form>
      </section>
    </div>
  );
}
