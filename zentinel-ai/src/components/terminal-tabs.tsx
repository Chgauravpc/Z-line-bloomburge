import { Link, useParams, useRouterState } from "@tanstack/react-router";
import { useMemo } from "react";
import { useUniverse } from "@/hooks/use-universe";
import { useProfile } from "@/hooks/use-profile";
import { tabOrderStore, usePrefersDefaultTabOrder } from "@/lib/tab-order";

// Shown in tab 2 before any stock is picked, and as a fallback while the universe loads.
const DEFAULT_SYMBOL = "AAPL";

// `surface` matches server/profile.py's CANONICAL_SURFACES, which is how the server's running
// order is applied here without the client deciding what any role means.
//
// `n` travels WITH the tab and is never recomputed from position. A reader who knows MODEL is 12
// must still find 12 beside MODEL after the strip is rearranged, or personalisation has taken
// something away while claiming to help. (These numbers are the tab strip's own; the F-keys are a
// separate mapping in function-key-bar.tsx, keyed by route, and are untouched by any of this.)
const TABS: { n: number; label: string; to: string; surface: string }[] = [
  { n: 1, label: "OVERVIEW", to: "/", surface: "universe" },
  { n: 3, label: "LIVE FEED", to: "/feed", surface: "feed" },
  { n: 4, label: "PORT&RISK", to: "/portfolio", surface: "portfolio" },
  { n: 5, label: "HEATMAP", to: "/heatmap", surface: "heatmap" },
  { n: 6, label: "MSG", to: "/messages", surface: "messages" },
  { n: 7, label: "ECON", to: "/econ", surface: "econ" },
  { n: 8, label: "EARN", to: "/earnings", surface: "earnings" },
  { n: 9, label: "WORLD", to: "/world", surface: "world" },
  { n: 10, label: "NEWS", to: "/news", surface: "news" },
  { n: 11, label: "SCREENER", to: "/screener", surface: "screener" },
  { n: 12, label: "MODEL", to: "/model", surface: "model" },
  { n: 13, label: "ANALYSER", to: "/analysis", surface: "analysis" },
];

export function TerminalTabs() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const symbolParam = useParams({
    strict: false,
    select: (p) => (p as { symbol?: string }).symbol,
  });
  const onCompany = pathname.startsWith("/company/");
  const { data: universe } = useUniverse();

  // The day's top performer, so tab 2 has a live, meaningful stock before the user picks one.
  // Restricted to names that carry a market cap (real ranked constituents) so a glitchy micro
  // quote can't hijack the slot; falls back to a fixed symbol until the universe loads.
  const topSymbol = useMemo(() => {
    let best: { t: string; chg: number } | null = null;
    for (const r of universe ?? []) {
      if (r.mc == null || r.chg == null) continue;
      if (best === null || r.chg > best.chg) best = { t: r.t, chg: r.chg };
    }
    return best?.t ?? DEFAULT_SYMBOL;
  }, [universe]);

  // On a company page tab 2 mirrors (and highlights) the open stock; otherwise it previews the
  // top performer without stealing the active state from whatever tab the user is on.
  const tab2Symbol = onCompany && symbolParam ? symbolParam : topSymbol;
  const tab2Active = onCompany && Boolean(symbolParam);

  const { data: profile } = useProfile();
  const layout = profile?.layout;
  const prefersDefault = usePrefersDefaultTabOrder();

  // Reorder, never filter. `rest` is always every tab that is not pinned, sorted by where the
  // server put its surface -- a surface the server does not mention keeps its place at the back
  // rather than disappearing, which is the same "order, never hide" rule the server enforces.
  //
  // Tabs 1 and 2 stay pinned: 1 is home and 2 is whichever company is open, which is context
  // rather than a surface anyone would want promoted or demoted.
  const ordered = useMemo(() => {
    const rest = TABS.filter((t) => t.n !== 1);
    if (!layout || prefersDefault || !layout.personalised) return rest;
    const rank = new Map(layout.order.map((surface, i) => [surface, i]));
    return [...rest].sort(
      (a, b) =>
        (rank.get(a.surface) ?? Number.MAX_SAFE_INTEGER) -
        (rank.get(b.surface) ?? Number.MAX_SAFE_INTEGER),
    );
  }, [layout, prefersDefault]);

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/60">
      <TabItem n={1} label="OVERVIEW" to="/" active={pathname === "/"} />
      <TabItem
        n={2}
        label={tab2Symbol.toUpperCase()}
        to={`/company/${tab2Symbol}`}
        active={tab2Active}
      />
      {ordered.map((t) => (
        <TabItem
          key={t.to}
          n={t.n}
          label={t.label}
          to={t.to}
          active={pathname === t.to || pathname.startsWith(`${t.to}/`)}
        />
      ))}
      {layout?.personalised ? (
        <button
          type="button"
          onClick={() => tabOrderStore.set(!prefersDefault)}
          title={
            prefersDefault
              ? "Showing the default order. Click to arrange these tabs for your profile."
              : `Arranged for ${layout.because}. Click to show the default order.`
          }
          className="mono ml-auto shrink-0 px-3 py-1.5 text-[10px] tracking-wide text-muted-foreground/70 hover:text-foreground"
        >
          {prefersDefault ? "DEFAULT ORDER" : "ARRANGED FOR YOU"}
        </button>
      ) : null}
    </div>
  );
}

function TabItem({
  n,
  label,
  to,
  active,
}: {
  n: number;
  label: string;
  to: string;
  active: boolean;
}) {
  return (
    <Link
      to={to}
      className={`mono hairline-r flex shrink-0 items-center gap-1 px-3 py-1.5 text-[11px] font-semibold tracking-wide transition ${
        active
          ? "bg-primary text-primary-foreground"
          : "text-muted-foreground hover:bg-surface hover:text-foreground"
      }`}
    >
      <span className={active ? "text-primary-foreground/70" : "text-muted-foreground/60"}>
        {n}
      </span>
      <span>·</span>
      <span>{label}</span>
    </Link>
  );
}
