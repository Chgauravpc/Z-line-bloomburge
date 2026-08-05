import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { useFeed } from "@/hooks/use-feed";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useFlash } from "@/hooks/use-flash";
import { fmtNum, fmtPct } from "@/lib/format";
import type { FeedItem } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";
import { SectorFilter, sectorsOf } from "@/components/sector-filter";

export const Route = createFileRoute("/feed")({
  head: () => ({
    meta: [
      { title: "Live Feed · Z Terminal" },
      { name: "description", content: "Real-time price feed across the full coverage universe." },
    ],
  }),
  component: FeedPage,
});

function FeedPage() {
  const { data, isLoading, isError, error, refetch } = useFeed();
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const [sector, setSector] = useState("All");

  const sectorByTicker = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of universe ?? []) m.set(r.t, r.s);
    return m;
  }, [universe]);
  const sectors = useMemo(() => sectorsOf(universe), [universe]);

  const rows = useMemo(
    () => (data ?? []).filter((r) => sector === "All" || sectorByTicker.get(r.sym) === sector),
    [data, sector, sectorByTicker],
  );

  return (
    <AppShell aiContext="Live Feed">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Live Feed
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">Real-time tape</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {rows.length} symbols · streaming via /ws/quotes
          </p>
        </div>
        <SectorFilter value={sector} onChange={setSector} sectors={sectors} />
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelLoading label="Loading feed…" />
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelError error={error} onRetry={() => refetch()} />
        </section>
      )}

      {data && (
        <section className="rounded-lg border border-hairline bg-card">
          <div className="max-h-[760px] overflow-auto">
            <table className="w-full border-collapse">
              <caption className="sr-only">
                Live feed of filings and news across the universe
              </caption>
              <thead className="sticky top-0 z-10 bg-surface text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
                <tr className="hairline-b">
                  <th scope="col" className="px-3 py-1.5 text-left font-medium">
                    Sym
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-left font-medium">
                    Sector
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-right font-medium">
                    Last
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-right font-medium">
                    Bid
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-right font-medium">
                    Ask
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-right font-medium">
                    Chg %
                  </th>
                  <th scope="col" className="px-3 py-1.5 text-right font-medium">
                    Vol
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <FeedRow
                    key={row.sym}
                    row={row}
                    live={quotes[row.sym]}
                    sector={sectorByTicker.get(row.sym) ?? "—"}
                  />
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={7}
                      className="px-4 py-8 text-center text-[12px] text-muted-foreground"
                    >
                      No symbols in {sector}.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="hairline-t px-4 py-2 text-[10px] text-muted-foreground">
            Bid/ask are a synthetic spread approximation — real NBBO requires a paid market-data
            feed.
          </div>
        </section>
      )}
    </AppShell>
  );
}

function FeedRow({
  row,
  live,
  sector,
}: {
  row: FeedItem;
  live: { price: number; chg: number } | undefined;
  sector: string;
}) {
  const price = live?.price ?? row.p;
  const chg = live?.chg ?? row.chg;
  const priceFlash = useFlash(price);
  const up = chg >= 0;
  const halfSpread = (row.ask - row.bid) / 2;
  const bid = price - halfSpread;
  const ask = price + halfSpread;
  const navigate = useNavigate();

  return (
    <tr
      onClick={() => navigate({ to: "/company/$symbol", params: { symbol: row.sym } })}
      className="hairline-t cursor-pointer transition hover:bg-surface"
    >
      <td className="px-3 py-1.5">
        <Link
          to="/company/$symbol"
          params={{ symbol: row.sym }}
          onClick={(e) => e.stopPropagation()}
          className="mono text-[12px] font-semibold text-foreground hover:text-primary"
        >
          {row.sym}
        </Link>
      </td>
      <td className="px-3 py-1.5 text-[11px] text-muted-foreground">{sector}</td>
      <td className={`mono px-3 py-1.5 text-right text-[12px] text-foreground ${priceFlash}`}>
        {fmtNum(price)}
      </td>
      <td className="mono px-3 py-1.5 text-right text-[11.5px] text-up">{fmtNum(bid)}</td>
      <td className="mono px-3 py-1.5 text-right text-[11.5px] text-down">{fmtNum(ask)}</td>
      <td className={`mono px-3 py-1.5 text-right text-[11.5px] ${up ? "text-up" : "text-down"}`}>
        {fmtPct(chg)}
      </td>
      <td className="mono px-3 py-1.5 text-right text-[11.5px] text-muted-foreground">
        {(row.vol / 1_000_000).toFixed(1)}M
      </td>
    </tr>
  );
}
