import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { NewsFeed } from "@/components/news-feed";
import { useAlerts } from "@/hooks/use-news";
import { useUniverse } from "@/hooks/use-universe";
import { SectorFilter, sectorsOf } from "@/components/sector-filter";
import { fmtPct } from "@/lib/format";
import { PanelLoading, PanelError, PanelEmpty } from "@/components/panel-state";

export const Route = createFileRoute("/news")({
  head: () => ({
    meta: [
      { title: "News & Alerts · Z Terminal" },
      {
        name: "description",
        content: "Market headlines and price-move alerts across the universe.",
      },
      { property: "og:title", content: "News & Alerts · Z Terminal" },
      {
        property: "og:description",
        content: "Wire headlines, SEC filings, and price-move alerts.",
      },
    ],
  }),
  component: NewsPage,
});

function NewsPage() {
  const { data: alerts, isLoading, isError, error, refetch } = useAlerts();
  const { data: universe } = useUniverse();
  const [sector, setSector] = useState("All");
  const sectors = useMemo(() => sectorsOf(universe), [universe]);

  // Alerts already carry their sector (AlertItem.s), so filter them directly.
  const shownAlerts = useMemo(
    () => (alerts ?? []).filter((a) => sector === "All" || a.s === sector),
    [alerts, sector],
  );

  return (
    <AppShell aiContext="News & Alerts">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            News & Alerts
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">Market intelligence</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            Wire headlines + SEC filings, tagged to your universe · price-move alerts alongside
          </p>
        </div>
        <SectorFilter value={sector} onChange={setSector} sectors={sectors} />
      </div>
      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 xl:col-span-9">
          <NewsFeed sector={sector} />
        </div>
        <aside className="col-span-12 xl:col-span-3 rounded-lg border border-hairline bg-card">
          <div className="hairline-b px-4 py-3">
            <h2 className="text-[13px] font-semibold text-foreground">Price-Move Alerts</h2>
          </div>
          {isLoading && <PanelLoading label="Loading alerts…" />}
          {isError && <PanelError error={error} onRetry={() => refetch()} compact />}
          {alerts && (
            <ul className="divide-y divide-[color:var(--color-hairline)]">
              {shownAlerts.map((a) => {
                const up = a.chg >= 0;
                return (
                  <li key={a.t}>
                    <Link
                      to="/company/$symbol"
                      params={{ symbol: a.t }}
                      className="flex items-center justify-between gap-2 px-4 py-2 hover:bg-surface"
                    >
                      <div className="min-w-0">
                        <div className="mono text-[11.5px] font-semibold text-foreground">
                          {a.t}
                        </div>
                        <div className="truncate text-[10px] text-muted-foreground">{a.n}</div>
                      </div>
                      <span className={`mono shrink-0 text-[11px] ${up ? "text-up" : "text-down"}`}>
                        {fmtPct(a.chg)}
                      </span>
                    </Link>
                  </li>
                );
              })}
              {shownAlerts.length === 0 && (
                <PanelEmpty
                  message={sector === "All" ? "No active alerts." : `No ${sector} alerts.`}
                  icon={false}
                />
              )}
            </ul>
          )}
        </aside>
      </div>
    </AppShell>
  );
}
