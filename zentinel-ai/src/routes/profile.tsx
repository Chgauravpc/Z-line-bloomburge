import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AppShell } from "@/components/app-shell";
import { useProfile } from "@/hooks/use-profile";
import { useUniverse } from "@/hooks/use-universe";
import { useWatchlist } from "@/hooks/use-watchlist";
import { apiPost, apiPut } from "@/lib/repositories/api-client";
import { PanelEmpty, PanelLoading } from "@/components/panel-state";
import { firstRunStore } from "@/lib/first-run";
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
