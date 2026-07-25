import { Link, useParams, useRouterState } from "@tanstack/react-router";

const TABS: { label: string; to: string }[] = [
  { label: "OVERVIEW", to: "/" },
  { label: "LIVE FEED", to: "/feed" },
  { label: "PORT&RISK", to: "/portfolio" },
  { label: "HEATMAP", to: "/heatmap" },
  { label: "MSG", to: "/messages" },
  { label: "ECON", to: "/econ" },
  { label: "EARN", to: "/earnings" },
  { label: "WORLD", to: "/world" },
  { label: "NEWS", to: "/news" },
  { label: "SCREENER", to: "/screener" },
  { label: "MODEL", to: "/model" },
];

export function TerminalTabs() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const symbolParam = useParams({
    strict: false,
    select: (p) => (p as { symbol?: string }).symbol,
  });
  const onCompany = pathname.startsWith("/company/");

  const items: { label: string; to: string; active: boolean }[] = [
    { ...TABS[0], active: pathname === "/" },
  ];
  if (onCompany && symbolParam) {
    items.push({ label: symbolParam.toUpperCase(), to: `/company/${symbolParam}`, active: true });
  }
  for (const t of TABS.slice(1)) {
    items.push({ ...t, active: pathname === t.to || pathname.startsWith(`${t.to}/`) });
  }

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/60">
      {items.map((t, i) => (
        <TabItem key={t.to} n={i + 1} label={t.label} to={t.to} active={t.active} />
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
