import { useState, type FormEvent } from "react";
import { AlertTriangle, ArrowLeft, Eye, EyeOff, MailCheck } from "lucide-react";
import { authRepository } from "@/lib/repositories/auth-repository";
import { ApiError } from "@/lib/repositories/api-client";
import {
  MIN_PASSWORD_CHARS,
  MAX_PASSWORD_BYTES,
  passwordBytes,
  passwordHint,
  strengthOf,
} from "@/lib/password-rules";

/**
 * The forgot-password flow: ask for an address, then take a code and a new password.
 *
 * Two things here are deliberate and easy to "fix" wrongly later.
 *
 * The first screen ALWAYS advances to the second, whatever the address was. The server
 * refuses to say whether an account exists (it is a public endpoint, so any difference is a
 * free membership oracle), and an interface that showed "no such account" would hand back
 * exactly what the server withheld.
 *
 * The E2EE warning is shown BEFORE the code is requested, not after the reset succeeds. The
 * loss is not recoverable once the password changes -- the Olm pickle key is derived from the
 * password, so the old one can no longer be opened by anyone, including us. Telling someone
 * afterwards would be an apology, not a choice.
 */
export function ForgotPassword({ onBack }: { onBack: () => void }) {
  const [step, setStep] = useState<"request" | "verify" | "done">("request");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [reveal, setReveal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const strength = strengthOf(password);
  const tooLong = passwordBytes(password) > MAX_PASSWORD_BYTES;
  const canSubmit = password.length >= MIN_PASSWORD_CHARS && !tooLong && code.trim().length > 0;

  const request = async (e: FormEvent) => {
    e.preventDefault();
    if (!email.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authRepository.forgotPassword(email.trim());
    } catch (err) {
      // Only a transport/5xx failure can land here -- the endpoint answers 200 for an unknown
      // address by design. Anything else would be a real outage worth showing.
      setError(err instanceof Error ? err.message : "could not reach the terminal backend");
      setBusy(false);
      return;
    }
    setBusy(false);
    setStep("verify");
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSubmit || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authRepository.resetPassword({
        email: email.trim(),
        code: code.trim(),
        newPassword: password,
      });
      setStep("done");
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "could not reach the terminal backend");
      }
    } finally {
      setBusy(false);
    }
  };

  if (step === "done") {
    return (
      <div className="w-[300px] space-y-3">
        <Header title="Password changed" />
        <p className="flex items-start gap-1.5 text-[11.5px] leading-relaxed text-foreground">
          <MailCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-up" />
          You can sign in with the new password now. Every other session was signed out.
        </p>
        <p className="text-[10.5px] leading-relaxed text-muted-foreground">
          Open the MSG tab when you are back in — it will ask to set up a new encryption identity,
          because the old one could only be opened with your previous password.
        </p>
        <BackButton onBack={onBack} label="Back to sign in" />
      </div>
    );
  }

  if (step === "verify") {
    return (
      <form onSubmit={submit} className="w-[300px] space-y-3">
        <Header title="Enter your code" />
        <p className="text-[10.5px] leading-relaxed text-muted-foreground">
          If <span className="text-foreground">{email.trim()}</span> has an account, a code is on
          its way. It expires shortly and works once.
        </p>

        <input
          autoFocus
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="6-digit code"
          inputMode="numeric"
          autoComplete="one-time-code"
          aria-label="Reset code"
          className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-center text-[15px] tracking-[0.4em] outline-none focus:border-primary"
        />

        <div className="relative">
          <input
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            type={reveal ? "text" : "password"}
            placeholder="new password"
            autoComplete="new-password"
            aria-label="New password"
            aria-describedby="reset-password-help"
            className="mono w-full rounded-md border border-hairline bg-background py-2 pr-10 pl-3 text-[13px] outline-none focus:border-primary"
          />
          <button
            type="button"
            onClick={() => setReveal((v) => !v)}
            aria-label={reveal ? "Hide password" : "Show password"}
            aria-pressed={reveal}
            className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground transition hover:text-foreground"
          >
            {reveal ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
          </button>
        </div>

        {password.length > 0 && (
          <div id="reset-password-help" className="space-y-1">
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

        {error && (
          <p role="alert" className="text-[11.5px] text-down">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy || !canSubmit}
          className="w-full rounded-md bg-primary py-2.5 text-[13px] font-semibold tracking-wider text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
        >
          {busy ? "Changing…" : "Change password"}
        </button>

        <button
          type="button"
          onClick={() => {
            setStep("request");
            setError(null);
          }}
          className="w-full text-[10.5px] text-muted-foreground transition hover:text-foreground"
        >
          Use a different address
        </button>
      </form>
    );
  }

  return (
    <form onSubmit={request} className="w-[300px] space-y-3">
      <Header title="Reset your password" />

      <input
        autoFocus
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        type="email"
        placeholder="email on your account"
        autoComplete="email"
        aria-label="Email address"
        className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
      />

      {/* Before the code is sent, not after the reset lands. */}
      <div className="flex items-start gap-1.5 rounded-md border border-down/40 bg-down/5 px-2 py-1.5">
        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-down" />
        <p className="text-[10.5px] leading-relaxed text-foreground">
          Resetting makes encrypted MSG history on your devices unreadable, and your contacts will
          see a key-change warning.{" "}
          <span className="text-muted-foreground">
            The encryption keys are derived from your password, so nobody can recover them without
            it — not even the terminal.
          </span>
        </p>
      </div>

      {error && (
        <p role="alert" className="text-[11.5px] text-down">
          {error}
        </p>
      )}

      <button
        type="submit"
        disabled={busy || !email.trim()}
        className="w-full rounded-md bg-primary py-2.5 text-[13px] font-semibold tracking-wider text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
      >
        {busy ? "Sending…" : "Send me a code"}
      </button>

      <p className="text-[10.5px] leading-relaxed text-muted-foreground">
        No address on your account? There is nothing to send to — ask a terminal administrator to
        reset it for you.
      </p>

      <BackButton onBack={onBack} label="Back to sign in" />
    </form>
  );
}

function Header({ title }: { title: string }) {
  return (
    <div className="mb-1 text-center">
      <div className="text-[10px] tracking-[0.22em] text-muted-foreground uppercase">
        Account recovery
      </div>
      <h2 className="mt-1 text-[15px] font-semibold text-foreground">{title}</h2>
    </div>
  );
}

function BackButton({ onBack, label }: { onBack: () => void; label: string }) {
  return (
    <button
      type="button"
      onClick={onBack}
      className="flex w-full items-center justify-center gap-1 text-[11px] text-muted-foreground transition hover:text-foreground"
    >
      <ArrowLeft className="h-3 w-3" /> {label}
    </button>
  );
}
