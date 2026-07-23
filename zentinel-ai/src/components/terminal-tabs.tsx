import { Link, useParams, useRouterState } from "@tanstack/react-router";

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
];

export function TerminalTabs() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const symbolParam = useParams({
    strict: false,
    select: (p) => (p as { symbol?: string }).symbol,
  });
  const onCompany = pathname.startsWith("/company/");

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/60">
      <TabItem n={1} label="UNIVERSE" to="/" active={pathname === "/"} />
      {onCompany && symbolParam ? (
        <TabItem n={2} label={symbolParam.toUpperCase()} to={`/company/${symbolParam}`} active />
      ) : null}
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
