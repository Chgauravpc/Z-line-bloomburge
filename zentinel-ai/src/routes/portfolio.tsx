import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { usePositions } from "@/hooks/use-positions";
import { fmtUSD, fmtNum, fmtCompact, fmtPct } from "@/lib/format";
import { Sparkles, Plus, X } from "lucide-react";

export const Route = createFileRoute("/portfolio")({
  head: () => ({
    meta: [
      { title: "Portfolio & Risk · Z Terminal" },
      {
        name: "description",
        content: "Your positions, priced live from the feed, with portfolio risk metrics.",
      },
      { property: "og:title", content: "Portfolio & Risk · Z Terminal" },
      { property: "og:description", content: "Track positions and portfolio risk on live prices." },
    ],
  }),
  component: PortfolioPage,
});

function PortfolioPage() {
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const { items: stored, remove: removePosition } = usePositions();

  const positions = useMemo(() => {
    return stored.map((h) => {
      const row = universe?.find((r) => r.t === h.symbol);
      const live = quotes[h.symbol];
      const price = live?.price ?? row?.p ?? h.avgCost;
      const chgPct = live?.chg ?? row?.chg ?? 0;
      const mv = price * h.shares;
      const pl = (price - h.avgCost) * h.shares;
      const plPct = ((price - h.avgCost) / h.avgCost) * 100;
      const dayPl = mv * (chgPct / 100);
      return {
        ...h,
        price,
        chgPct,
        mv,
        pl,
        plPct,
        dayPl,
        sector: row?.s ?? "Unknown",
        beta: row?.beta ?? null,
      };
    });
  }, [stored, universe, quotes]);

  const totals = useMemo(() => {
    const mv = positions.reduce((a, h) => a + h.mv, 0);
    const cost = positions.reduce((a, h) => a + h.avgCost * h.shares, 0);
    const dayPl = positions.reduce((a, h) => a + h.dayPl, 0);
    const weightedBeta = positions.reduce((a, h) => a + (h.beta ?? 1) * h.mv, 0);
    return {
      mv,
      cost,
      pl: mv - cost,
      plPct: cost ? ((mv - cost) / cost) * 100 : 0,
      dayPl,
      dayPlPct: mv ? (dayPl / mv) * 100 : 0,
      beta: mv ? weightedBeta / mv : null,
    };
  }, [positions]);

  const sectorMix = useMemo(() => {
    const bySector = new Map<string, number>();
    for (const h of positions) bySector.set(h.sector, (bySector.get(h.sector) ?? 0) + h.mv);
    return [...bySector.entries()]
      .map(([sector, mv]) => ({ sector, mv, pct: totals.mv ? (mv / totals.mv) * 100 : 0 }))
      .sort((a, b) => b.mv - a.mv);
  }, [positions, totals.mv]);

  const topConcentration = sectorMix[0];
  const empty = positions.length === 0;

  return (
    <AppShell aiContext="Portfolio & Risk">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Portfolio & Risk
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">Aggregate positions</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {positions.length} {positions.length === 1 ? "position" : "positions"} · priced live ·
            stored in this browser
          </p>
        </div>
        {!empty && (
          <div className="flex flex-wrap gap-6">
            <Metric label="Market Value" value={fmtUSD(totals.mv, 0)} />
            <Metric
              label="Day P/L"
              value={`${totals.dayPl >= 0 ? "+" : ""}${fmtUSD(totals.dayPl, 0)}`}
              valueClass={totals.dayPl >= 0 ? "text-up" : "text-down"}
              sub={fmtPct(totals.dayPlPct)}
            />
            <Metric
              label="Unrealized P/L"
              value={`${totals.pl >= 0 ? "+" : ""}${fmtUSD(totals.pl, 0)}`}
              valueClass={totals.pl >= 0 ? "text-up" : "text-down"}
              sub={fmtPct(totals.plPct)}
            />
          </div>
        )}
      </div>

      <AddPosition />

      {empty ? (
        <section className="rounded-lg border border-hairline bg-card px-6 py-12 text-center">
          <p className="text-[13px] font-medium text-foreground">No positions yet.</p>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-relaxed text-muted-foreground">
            Add one above to build a book. It's priced live from the feed and kept in this browser —
            this terminal holds no custody and executes no trades.
          </p>
        </section>
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            <RiskTile
              label="Portfolio Beta"
              value={totals.beta != null ? fmtNum(totals.beta, 2) : "—"}
            />
            <RiskTile
              label="Day P/L %"
              value={fmtPct(totals.dayPlPct)}
              tone={totals.dayPl >= 0 ? "up" : "down"}
            />
            <RiskTile
              label="Top Sector Concentration"
              value={
                topConcentration
                  ? `${topConcentration.sector} ${fmtNum(topConcentration.pct, 0)}%`
                  : "—"
              }
              tone={topConcentration && topConcentration.pct > 50 ? "down" : undefined}
            />
            <RiskTile label="Positions" value={String(positions.length)} />
          </div>

          <div className="grid grid-cols-12 gap-4">
            <section className="col-span-12 rounded-lg border border-hairline bg-card xl:col-span-8">
              <div className="hairline-b flex items-center justify-between px-4 py-3">
                <h2 className="text-[13px] font-semibold">Sector Concentration</h2>
              </div>
              <div className="space-y-2 p-4">
                {sectorMix.map((s) => (
                  <div key={s.sector} className="flex items-center gap-3">
                    <span className="w-28 shrink-0 text-[11.5px] text-muted-foreground">
                      {s.sector}
                    </span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-surface-2">
                      <div
                        className="h-full rounded-full bg-primary"
                        style={{ width: `${s.pct}%` }}
                      />
                    </div>
                    <span className="mono w-14 shrink-0 text-right text-[11px] text-foreground">
                      {fmtNum(s.pct, 1)}%
                    </span>
                  </div>
                ))}
              </div>
              <div className="hairline-t flex items-start gap-2 bg-[color:var(--color-ai-bg)] px-4 py-3">
                <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
                <div>
                  <div className="text-[10px] font-semibold tracking-wider text-primary uppercase">
                    Risk summary · computed
                  </div>
                  <p className="text-[13px] leading-relaxed text-foreground">
                    Today the book is {totals.dayPl >= 0 ? "up" : "down"}{" "}
                    <span className="mono font-semibold">{fmtPct(totals.dayPlPct)}</span>, with a
                    weighted beta of{" "}
                    <span className="mono font-semibold">
                      {totals.beta != null ? fmtNum(totals.beta, 2) : "N/A"}
                    </span>
                    .
                    {topConcentration && topConcentration.pct > 50 && (
                      <>
                        {" "}
                        Concentration in {topConcentration.sector} sits at{" "}
                        <span className="mono font-semibold">
                          {fmtNum(topConcentration.pct, 0)}%
                        </span>{" "}
                        — consider rebalancing if that exceeds mandate.
                      </>
                    )}
                  </p>
                </div>
              </div>
            </section>

            <section className="col-span-12 rounded-lg border border-hairline bg-card xl:col-span-4">
              <div className="hairline-b flex items-center justify-between px-4 py-3">
                <h2 className="text-[13px] font-semibold">Holdings</h2>
                <span className="mono text-[10.5px] text-muted-foreground">
                  {positions.length} positions
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <caption className="sr-only">
                    Portfolio holdings with market value and profit or loss
                  </caption>
                  <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
                    <tr className="hairline-b">
                      <th scope="col" className="px-3 py-1.5 text-left font-medium">
                        Sym
                      </th>
                      <th scope="col" className="px-3 py-1.5 text-right font-medium">
                        Shares
                      </th>
                      <th scope="col" className="px-3 py-1.5 text-right font-medium">
                        MV
                      </th>
                      <th scope="col" className="px-3 py-1.5 text-right font-medium">
                        P/L
                      </th>
                      <th
                        scope="col"
                        className="px-3 py-1.5 text-right font-medium"
                        aria-label="Remove"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {positions.map((h) => (
                      <tr key={h.id} className="hairline-t transition hover:bg-surface">
                        <td className="px-3 py-2">
                          <Link
                            to="/company/$symbol"
                            params={{ symbol: h.symbol }}
                            className="mono text-[12.5px] font-semibold text-foreground"
                          >
                            {h.symbol}
                          </Link>
                        </td>
                        <td className="mono px-3 py-2 text-right text-[12px]">
                          {fmtNum(h.shares, 0)}
                        </td>
                        <td className="mono px-3 py-2 text-right text-[12px]">
                          ${fmtCompact(h.mv)}
                        </td>
                        <td
                          className={`mono px-3 py-2 text-right text-[12px] ${h.pl >= 0 ? "text-up" : "text-down"}`}
                        >
                          {fmtPct(h.plPct)}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <button
                            onClick={() => removePosition(h.id)}
                            aria-label={`Remove ${h.symbol}`}
                            className="text-muted-foreground hover:text-down"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        </>
      )}
    </AppShell>
  );
}

function AddPosition() {
  const { add: addPosition } = usePositions();
  const [symbol, setSymbol] = useState("");
  const [shares, setShares] = useState("");
  const [cost, setCost] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const s = Number(shares);
    const c = Number(cost);
    if (!symbol.trim() || !(s > 0) || !(c > 0)) return;
    addPosition(symbol, s, c);
    setSymbol("");
    setShares("");
    setCost("");
  };

  return (
    <form
      onSubmit={submit}
      className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-card px-3 py-2"
    >
      <input
        value={symbol}
        onChange={(e) => setSymbol(e.target.value)}
        placeholder="Symbol"
        className="mono w-24 rounded-md border border-hairline bg-background px-2 py-1.5 text-[12.5px] uppercase outline-none focus:border-primary"
      />
      <input
        value={shares}
        onChange={(e) => setShares(e.target.value)}
        placeholder="Shares"
        inputMode="decimal"
        className="mono w-24 rounded-md border border-hairline bg-background px-2 py-1.5 text-[12.5px] outline-none focus:border-primary"
      />
      <input
        value={cost}
        onChange={(e) => setCost(e.target.value)}
        placeholder="Avg cost"
        inputMode="decimal"
        className="mono w-28 rounded-md border border-hairline bg-background px-2 py-1.5 text-[12.5px] outline-none focus:border-primary"
      />
      <button
        type="submit"
        className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-[12px] font-semibold text-primary-foreground hover:opacity-90"
      >
        <Plus className="h-3.5 w-3.5" /> Add position
      </button>
    </form>
  );
}

function Metric({
  label,
  value,
  sub,
  valueClass,
  muted,
}: {
  label: string;
  value: string;
  sub?: string;
  valueClass?: string;
  muted?: boolean;
}) {
  return (
    <div>
      <div className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </div>
      <div
        className={`mono mt-0.5 text-xl font-semibold tracking-tight ${valueClass ?? (muted ? "text-muted-foreground" : "text-foreground")}`}
      >
        {value}
      </div>
      {sub && (
        <div className={`mono text-[11px] ${valueClass ?? "text-muted-foreground"}`}>{sub}</div>
      )}
    </div>
  );
}

function RiskTile({ label, value, tone }: { label: string; value: string; tone?: "up" | "down" }) {
  return (
    <div className="rounded-lg border border-hairline bg-card px-4 py-3">
      <div className="text-[9.5px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </div>
      <div
        className={`mono mt-0.5 text-base font-semibold ${tone === "up" ? "text-up" : tone === "down" ? "text-down" : "text-foreground"}`}
      >
        {value}
      </div>
    </div>
  );
}
