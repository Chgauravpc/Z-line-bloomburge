import { Link, useParams, useRouterState } from "@tanstack/react-router";
import { useMemo } from "react";
import { useUniverse } from "@/hooks/use-universe";

// Shown in tab 2 before any stock is picked, and as a fallback while the universe loads.
const DEFAULT_SYMBOL = "AAPL";

const TABS: { n: number; label: string; to: string }[] = [
  { n: 1, label: "UNIVERSE", to: "/" },
  { n: 3, label: "LIVE FEED", to: "/feed" },
  { n: 4, label: "PORT&RISK", to: "/portfolio" },
  { n: 5, label: "HEATMAP", to: "/heatmap" },
  { n: 6, label: "MSG", to: "/messages" },
  { n: 7, label: "ECON", to: "/econ" },
  { n: 8, label: "EARN", to: "/earnings" },
  { n: 9, label: "WORLD", to: "/world" },
  { n: 10, label: "NEWS", to: "/news" },
  { n: 11, label: "SCREENER", to: "/screener" },
  { n: 12, label: "MODEL", to: "/model" },
  { n: 13, label: "ANALYSER", to: "/analysis" },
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

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/60">
      <TabItem n={1} label="UNIVERSE" to="/" active={pathname === "/"} />
      <TabItem
        n={2}
        label={tab2Symbol.toUpperCase()}
        to={`/company/${tab2Symbol}`}
        active={tab2Active}
      />
      {TABS.filter((t) => t.n !== 1).map((t) => (
        <TabItem
          key={t.to}
          n={t.n}
          label={t.label}
          to={t.to}
          active={pathname === t.to || pathname.startsWith(`${t.to}/`)}
        />
      ))}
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
