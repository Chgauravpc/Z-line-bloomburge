import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { useProfile } from "@/hooks/use-profile";
import { useUniverse } from "@/hooks/use-universe";
import { useWatchlist } from "@/hooks/use-watchlist";
import { apiDownload, apiPost, apiPut } from "@/lib/repositories/api-client";
import { PanelEmpty, PanelLoading } from "@/components/panel-state";
import { firstRunStore } from "@/lib/first-run";
import { authRepository } from "@/lib/repositories/auth-repository";
import { olmMessenger } from "@/lib/olm/messenger";
import {
  MAX_PASSWORD_BYTES,
  MIN_PASSWORD_CHARS,
  passwordBytes,
  passwordHint,
  strengthOf,
} from "@/lib/password-rules";
import { useJustRegistered } from "@/lib/just-registered";

export const Route = createFileRoute("/profile")({
  head: () => ({
    meta: [
      { title: "Profile · Z Terminal" },
      {
        name: "description",
        content: "Tell the terminal what you work on, and it arranges itself around that.",
      },
    ],
  }),
  component: ProfilePage,
});

type Suggestion = {
  industries: string[];
  basis: Record<string, number>;
  total: number;
  thin: boolean;
  note: string;
};

/**
 * Where a user says what they work on, and where the terminal asks before changing anything.
 *
 * The suggestion here is sub-plan 6.6 and the rule is that it proposes and never applies. The
 * accept button sends an ordinary profile update -- the same call the form below sends -- so
 * there is no separate "apply" path that could drift from what the user was shown.
 *
 * The evidence is the watchlist, aggregated to counts per sector before it reaches THIS
 * endpoint. Since D6, the watchlist itself lives on the server too (for cross-device sync,
 * a separate and unrelated reason) -- so "the tickers never go" is no longer the reason this
 * matters. What still holds: /api/profile/suggestions only ever receives the aggregate, never
 * the individual tickers, so a compromised or careless suggestion endpoint still cannot learn
 * more about someone's holdings than "how many Utilities names," even though the raw list is
 * reachable elsewhere in the API by design now.
 */
function ProfilePage() {
  const { data, isLoading, error } = useProfile();
  const { data: universe } = useUniverse();
  const { symbols: watchlist } = useWatchlist();
  const queryClient = useQueryClient();

  // Set by the register branch of the login gate. When true this page is the last step of signing
  // up rather than settings someone navigated to, which changes the framing -- see
  // lib/just-registered.ts for why it is not persisted. The way OUT is the persistent Continue
  // link in the header either way, so this flag no longer gates any navigation.
  const justRegistered = useJustRegistered();

  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);
  const [dismissed, setDismissed] = useState(false);

  const sectorCounts = useMemo(() => {
    const bySymbol = new Map((universe ?? []).map((r) => [r.t, r.s]));
    const counts: Record<string, number> = {};
    for (const t of watchlist) {
      const sector = bySymbol.get(t);
      if (sector) counts[sector] = (counts[sector] ?? 0) + 1;
    }
    return counts;
  }, [universe, watchlist]);

  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => apiPut("/api/profile", body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["profile"] }),
  });

  const ask = useMutation({
    mutationFn: () =>
      apiPost<{ suggestion: Suggestion | null }>("/api/profile/suggestions", { sectorCounts }),
    onSuccess: (r) => setSuggestion(r.suggestion),
  });

  if (isLoading)
    return (
      <AppShell aiContext="Profile">
        <PanelLoading />
      </AppShell>
    );
  if (error || !data) {
    return (
      <AppShell aiContext="Profile">
        <PanelEmpty message="Sign in to tell the terminal what you work on. Everything else works without an account." />
      </AppShell>
    );
  }

  const { profile, options, layout } = data;
  const followed = new Set(profile.industries);

  const toggleIndustry = (sector: string) => {
    const next = new Set(followed);
    if (next.has(sector)) next.delete(sector);
    else next.add(sector);
    save.mutate({ ...profile, industries: [...next] });
  };

  return (
    <AppShell aiContext="Profile">
      <div className="mb-5 flex items-start justify-between gap-4">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            {justRegistered ? "Welcome" : "Profile"}
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">What you work on</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            The terminal arranges itself around this. It never hides anything — it only changes what
            comes first.
            {layout.personalised ? ` Currently arranged for ${layout.because}.` : ""}
          </p>
          {/* Said once, plainly, at the only moment a user is entitled to read this page as a
              required step -- which is only possible now that registering ROUTES here. Nothing
              below is mandatory and the Continue link beside this works with every choice left
              untouched, so claiming otherwise would be a rule the backend does not have. */}
          {justRegistered && (
            <p className="mt-2 text-[11.5px] text-muted-foreground">
              Your account is ready. Answering these three questions now means the terminal opens
              closer to your work — but none of it is required, and you can change any of it later
              from the badge in the top-right.
            </p>
          )}
        </div>
        {/* Persistent, not signup-only: anyone who lands here from the badge wants a way back
            without hunting for the OVERVIEW tab. It also serves the signup case, which is why
            the earlier signup-only button at the foot of this page was dropped in the merge
            rather than kept alongside it -- two Continue buttons on one page is worse than
            either one alone. */}
        <Link
          to="/"
          className="mono inline-flex h-8 shrink-0 items-center rounded-md bg-primary px-3 text-[11.5px] text-primary-foreground hover:opacity-90"
        >
          Continue to terminal
        </Link>
      </div>

      {/* Sub-plan 6.6: proposed, never applied. */}
      {!dismissed && suggestion && (
        <div className="mb-5 rounded-md border border-hairline bg-card p-4">
          <div className="text-[12.5px]">{suggestion.note}</div>
          <div className="mt-3 flex gap-2">
            <button
              onClick={() => {
                save.mutate({
                  ...profile,
                  industries: [...new Set([...profile.industries, ...suggestion.industries])],
                });
                setSuggestion(null);
              }}
              className="h-8 rounded-md bg-primary px-3 text-[11.5px] text-primary-foreground"
            >
              Add {suggestion.industries.join(", ")}
            </button>
            <button
              onClick={() => setDismissed(true)}
              className="h-8 rounded-md border border-hairline px-3 text-[11.5px] text-muted-foreground hover:text-foreground"
            >
              No thanks
            </button>
          </div>
        </div>
      )}

      <Section title="Role">
        <Choices
          options={options.roles}
          value={profile.role}
          onPick={(v) => save.mutate({ ...profile, role: v })}
        />
      </Section>

      <Section title="Working on right now">
        <Choices
          options={options.intents}
          value={profile.intent}
          onPick={(v) => save.mutate({ ...profile, intent: v })}
        />
        {/* Confirms at the moment attention is already here, rather than leaving discovery to
            whoever notices the rail on some other page. Guarded on the server's own workflow
            key -- absent while the flag is off, or for "not stated" -- so this never claims a
            path exists when the rail itself is empty. */}
        {data.workflow && data.workflow.steps.length > 0 ? (
          <p className="mono mt-2 text-[11px] text-muted-foreground/80">
            Your suggested path now appears below the tab strip on every page.
          </p>
        ) : null}
      </Section>

      <Section title="Sectors you follow">
        <div className="flex flex-wrap gap-2">
          {options.industries.map((sector) => (
            <button
              key={sector}
              onClick={() => toggleIndustry(sector)}
              className={`h-8 rounded-md border px-3 text-[11.5px] ${
                followed.has(sector)
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-hairline text-muted-foreground hover:text-foreground"
              }`}
            >
              {sector}
            </button>
          ))}
        </div>
        <button
          onClick={() => ask.mutate()}
          disabled={Object.keys(sectorCounts).length === 0}
          className="mono mt-3 text-[11px] text-muted-foreground/80 hover:text-foreground disabled:opacity-40"
        >
          {Object.keys(sectorCounts).length === 0
            ? "Add names to your watchlist and the terminal can suggest sectors"
            : "Suggest from my watchlist"}
        </button>
      </Section>

      <Section title="Change password">
        <ChangePassword />
      </Section>

      <Section title="Account recovery">
        <RecoveryEmail />
      </Section>

      <Section title="AI usage record">
        <ComplianceExport />
      </Section>

      <Section title="Getting started">
        <p className="text-[11.5px] text-muted-foreground">
          The welcome panel on the Universe tab explains how the terminal is laid out. Bring it back
          if you want another look.
        </p>
        <button
          onClick={() => firstRunStore.reset()}
          className="mono mt-3 text-[11px] text-muted-foreground/80 hover:text-foreground"
        >
          Show the welcome panel again
        </button>
      </Section>

      {/* The cold-start note belongs to signup specifically -- a returning user already knows the
          grid fills over a few minutes, and does not need telling every visit. The way OUT is the
          persistent Continue link in the header, so there is no button here. */}
      {justRegistered && (
        <p className="hairline-t mt-8 pt-4 text-[11px] text-muted-foreground">
          The grid takes a few minutes to fill on a cold start — panels say so while they load.
        </p>
      )}
    </AppShell>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mb-6">
      <div className="mono mb-2 text-[11px] tracking-wide text-muted-foreground">{title}</div>
      {children}
    </div>
  );
}

function Choices({
  options,
  value,
  onPick,
}: {
  options: Record<string, string>;
  value: string | null;
  onPick: (v: string) => void;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {Object.entries(options).map(([key, label]) => (
        <button
          key={key}
          onClick={() => onPick(key)}
          className={`h-8 rounded-md border px-3 text-[11.5px] ${
            value === key
              ? "border-primary bg-primary text-primary-foreground"
              : "border-hairline text-muted-foreground hover:text-foreground"
          }`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * The one password-change path where BOTH the old and new password are known at the same
 * moment -- unlike a forgotten-password reset (ForgotPassword.tsx), which never holds the old
 * one and so must abandon the local E2EE identity instead of re-wrapping it (see
 * olm/messenger.ts's rewrapPickleKey doc comment).
 *
 * Order matters and is not reversible: the SERVER call is the source of truth for the
 * credential, so it goes first. A failure there must leave local encryption keys untouched --
 * which happens for free by not calling rewrapPickleKey until after it succeeds. Once the
 * server has accepted the new password, a failure to re-wrap locally is a narrower problem
 * (this device's message history) and must not be reported as the password change itself
 * having failed, since it did not.
 */
function ChangePassword() {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [reveal, setReveal] = useState(false);
  const [state, setState] = useState<{ kind: "idle" | "ok" | "error"; message?: string }>({
    kind: "idle",
  });
  const [busy, setBusy] = useState(false);

  const strength = strengthOf(newPassword);
  const tooLong = passwordBytes(newPassword) > MAX_PASSWORD_BYTES;
  const canSubmit =
    currentPassword.length > 0 && newPassword.length >= MIN_PASSWORD_CHARS && !tooLong;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSubmit || busy) return;
    setBusy(true);
    setState({ kind: "idle" });
    try {
      await authRepository.changePassword({ currentPassword, newPassword });
      let note = "Password changed. Every other session was signed out.";
      try {
        await olmMessenger.rewrapPickleKey(currentPassword, newPassword);
      } catch (err) {
        // The credential change above already succeeded and is not undone by this failing --
        // this device simply has nothing (or something unexpected) to carry over.
        note +=
          err instanceof Error && err.message.includes("no local encryption keys")
            ? " This device has no message history to carry over."
            : " This device's message history could not be carried over — open MSG to set up a new encryption identity.";
      }
      setState({ kind: "ok", message: note });
      setCurrentPassword("");
      setNewPassword("");
    } catch (err) {
      setState({
        kind: "error",
        message: err instanceof Error ? err.message : "could not reach the terminal backend",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-2">
      <div className="flex flex-wrap gap-2">
        <input
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
          type="password"
          placeholder="current password"
          autoComplete="current-password"
          aria-label="Current password"
          className="mono h-8 min-w-0 flex-1 rounded-md border border-hairline bg-background px-2 text-[11.5px] outline-none focus:border-primary"
        />
        <div className="relative min-w-0 flex-1">
          <input
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            type={reveal ? "text" : "password"}
            placeholder="new password"
            autoComplete="new-password"
            aria-label="New password"
            aria-describedby="change-password-help"
            className="mono h-8 w-full rounded-md border border-hairline bg-background py-1.5 pr-8 pl-2 text-[11.5px] outline-none focus:border-primary"
          />
          <button
            type="button"
            onClick={() => setReveal((v) => !v)}
            aria-label={reveal ? "Hide password" : "Show password"}
            aria-pressed={reveal}
            className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground transition hover:text-foreground"
          >
            {reveal ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
          </button>
        </div>
        <button
          type="submit"
          disabled={busy || !canSubmit}
          className="h-8 shrink-0 rounded-md bg-primary px-3 text-[11.5px] text-primary-foreground disabled:opacity-50"
        >
          {busy ? "Changing…" : "Change"}
        </button>
      </div>
      {newPassword.length > 0 && (
        <div id="change-password-help" className="space-y-1">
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
          <p className="text-[10.5px] text-muted-foreground">{passwordHint(newPassword)}</p>
        </div>
      )}
      {state.kind !== "idle" && (
        <p role="status" className={`text-[11px] ${state.kind === "ok" ? "text-up" : "text-down"}`}>
          {state.message}
        </p>
      )}
    </form>
  );
}

/**
 * Where an account gains the address its password reset will use.
 *
 * The current password is required, and that requirement is the feature rather than friction:
 * an attacker holding a stolen session could otherwise point recovery at their own mailbox and
 * convert a borrowed session into a permanent takeover. The server enforces it too
 * (`PUT /api/auth/email`) -- this field only makes the reason visible.
 *
 * There is deliberately no "your current address is ..." readout. `/api/auth/me` returns the
 * username alone, and inventing a display from what was just typed would show a value that may
 * not be what is stored.
 */
function RecoveryEmail() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState<{ kind: "idle" | "ok" | "error"; message?: string }>({
    kind: "idle",
  });
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!email.trim() || !password || busy) return;
    setBusy(true);
    setState({ kind: "idle" });
    try {
      await authRepository.setEmail({ email: email.trim(), currentPassword: password });
      setPassword("");
      setState({ kind: "ok", message: "Saved. Password resets will go to that address." });
    } catch (err) {
      setState({
        kind: "error",
        message: err instanceof Error ? err.message : "could not reach the terminal backend",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-[11.5px] text-muted-foreground">
        Without an address on file there is no self-service password reset — only an administrator
        can help. Adding one is what makes the recovery flow work for you.
      </p>
      <div className="flex flex-wrap gap-2">
        <input
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          type="email"
          placeholder="you@example.com"
          autoComplete="email"
          aria-label="Recovery email address"
          className="mono h-8 min-w-0 flex-1 rounded-md border border-hairline bg-background px-2 text-[11.5px] outline-none focus:border-primary"
        />
        <input
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          type="password"
          placeholder="current password"
          autoComplete="current-password"
          aria-label="Current password"
          className="mono h-8 min-w-0 flex-1 rounded-md border border-hairline bg-background px-2 text-[11.5px] outline-none focus:border-primary"
        />
        <button
          onClick={submit}
          disabled={busy || !email.trim() || !password}
          className="h-8 shrink-0 rounded-md bg-primary px-3 text-[11.5px] text-primary-foreground disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
      {state.kind !== "idle" && (
        <p role="status" className={`text-[11px] ${state.kind === "ok" ? "text-up" : "text-down"}`}>
          {state.message}
        </p>
      )}
    </div>
  );
}

/**
 * A7 -- self-service export of the caller's own AI-usage audit trail
 * (GET /api/compliance/export). Always exports the SIGNED-IN user's own record: the endpoint
 * defaults `username` to the caller when omitted, and only an admin may pass a different one
 * (server/routers/compliance.py's _resolve_subject) -- so this button never needs to ask who,
 * only trigger the request.
 */
function ComplianceExport() {
  const [state, setState] = useState<{ kind: "idle" | "error"; message?: string }>({
    kind: "idle",
  });
  const [busy, setBusy] = useState(false);

  const download = async () => {
    if (busy) return;
    setBusy(true);
    setState({ kind: "idle" });
    try {
      const { blob, filename } = await apiDownload("/api/compliance/export", { fmt: "csv" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setState({
        kind: "error",
        message: err instanceof Error ? err.message : "could not reach the terminal backend",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-[11.5px] text-muted-foreground">
        A CSV record of which AI surfaces you used, when, and what each answer was grounded in —
        never the questions you typed or the answers you were given.
      </p>
      <button
        onClick={download}
        disabled={busy}
        className="h-8 rounded-md border border-hairline px-3 text-[11.5px] text-muted-foreground hover:text-foreground disabled:opacity-50"
      >
        {busy ? "Preparing…" : "Export my AI usage (CSV)"}
      </button>
      {state.kind === "error" && (
        <p role="status" className="text-[11px] text-down">
          {state.message}
        </p>
      )}
    </div>
  );
}
