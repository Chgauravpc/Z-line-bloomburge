import { createFileRoute } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { DemoNotice } from "@/components/demo-notice";
import { SCREENER, fmtCompact, fmtNum } from "@/lib/mock-data";
import { Sparkles, Filter, Search } from "lucide-react";
import { Link } from "@tanstack/react-router";

export const Route = createFileRoute("/screener")({
  head: () => ({
    meta: [
      { title: "Screener · Z Terminal" },
      {
        name: "description",
        content: "Sample small and mid-cap list with placeholder signal tags.",
      },
      { property: "og:title", content: "Screener · Z Terminal" },
      { property: "og:description", content: "Sample screener layout — not a live signal feed." },
    ],
  }),
  component: ScreenerPage,
});

const SIGNAL_STYLES: Record<string, string> = {
  sentiment: "bg-primary/10 text-primary",
  filing: "bg-surface-2 text-foreground",
  flow: "bg-primary/10 text-primary",
  dev: "bg-surface-2 text-foreground",
  insider: "bg-primary/10 text-primary",
};

function ScreenerPage() {
  const [q, setQ] = useState("");
  const [sector, setSector] = useState<string>("All");
  const sectors = useMemo(() => ["All", ...Array.from(new Set(SCREENER.map((r) => r.sector)))], []);
  const rows = useMemo(
    () =>
      SCREENER.filter(
        (r) =>
          (sector === "All" || r.sector === sector) &&
          (q === "" ||
            r.symbol.toLowerCase().includes(q.toLowerCase()) ||
            r.name.toLowerCase().includes(q.toLowerCase())),
      ),
    [q, sector],
  );

  return (
    <AppShell aiContext="Screener · Small/Mid-cap">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          Screener
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">
          Small &amp; mid-cap discovery
        </h1>
        <p className="mono mt-1 text-[11.5px] text-muted-foreground">
          {rows.length} names · filtered by sector
        </p>
      </div>

      <DemoNotice>
        This list, its prices, and the signal tags beside each row are a fixed sample. There is no
        screening or signal pipeline behind them — no <code>/api/screener</code> endpoint exists,
        and nothing here refreshes. Use <strong>Universe</strong> for live coverage of all 524
        names.
      </DemoNotice>

      <div className="mb-3 flex flex-wrap gap-2">
        <div className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-card px-3">
          <Search className="h-3.5 w-3.5 text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Filter by symbol or name"
            className="w-56 bg-transparent text-[12.5px] outline-none placeholder:text-muted-foreground/70"
          />
        </div>
        <div className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-card px-3">
          <Filter className="h-3.5 w-3.5 text-muted-foreground" />
          <select
            value={sector}
            onChange={(e) => setSector(e.target.value)}
            className="bg-transparent text-[12.5px] outline-none"
          >
            {sectors.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="ml-auto flex h-9 items-center gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 text-[11.5px] text-primary">
          <Sparkles className="h-3.5 w-3.5" /> Signal tags are sample data
        </div>
      </div>

      <section className="overflow-hidden rounded-lg border border-hairline bg-card">
        <table className="w-full">
          <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
            <tr className="hairline-b">
              <th className="px-4 py-2 text-left font-medium">Symbol</th>
              <th className="px-4 py-2 text-left font-medium">Sector</th>
              <th className="px-4 py-2 text-right font-medium">Price</th>
              <th className="px-4 py-2 text-right font-medium">Chg %</th>
              <th className="px-4 py-2 text-right font-medium">Mkt Cap</th>
              <th className="px-4 py-2 text-right font-medium">P/E</th>
              <th className="px-4 py-2 text-left font-medium">Signals (sample)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const up = r.changePct >= 0;
              return (
                <tr key={r.symbol} className="hairline-t transition hover:bg-surface">
                  <td className="px-4 py-2.5">
                    <Link
                      to="/company/$symbol"
                      params={{ symbol: r.symbol }}
                      className="flex items-center gap-2"
                    >
                      <span className="mono text-[12.5px] font-semibold text-foreground">
                        {r.symbol}
                      </span>
                      <span className="text-[11px] text-muted-foreground">{r.name}</span>
                    </Link>
                  </td>
                  <td className="px-4 py-2.5 text-[11px] text-muted-foreground">{r.sector}</td>
                  <td className="mono px-4 py-2.5 text-right text-[12.5px]">{fmtNum(r.price)}</td>
                  <td
                    className={`mono px-4 py-2.5 text-right text-[12px] ${up ? "text-up" : "text-down"}`}
                  >
                    {up ? "+" : ""}
                    {fmtNum(r.changePct)}%
                  </td>
                  <td className="mono px-4 py-2.5 text-right text-[12px] text-muted-foreground">
                    ${fmtCompact(r.marketCap * 1_000_000)}
                  </td>
                  <td className="mono px-4 py-2.5 text-right text-[12px] text-muted-foreground">
                    {r.pe < 0 ? "—" : fmtNum(r.pe, 1)}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap gap-1">
                      {r.aiSignals.map((s, i) => (
                        <span
                          key={i}
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${SIGNAL_STYLES[s.kind]}`}
                        >
                          <Sparkles className="h-2.5 w-2.5" /> {s.label}
                        </span>
                      ))}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
    </AppShell>
  );
}
