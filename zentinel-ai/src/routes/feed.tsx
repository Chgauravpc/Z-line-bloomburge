import { createFileRoute } from "@tanstack/react-router";
import { Link } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { useFeed } from "@/hooks/use-feed";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useFlash } from "@/hooks/use-flash";
import { fmtNum, fmtPct } from "@/lib/format";
import type { FeedItem } from "@/lib/repositories/types";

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
  const { data, isLoading, isError, error } = useFeed();
  const quotes = useQuoteStream();

  return (
    <AppShell aiContext="Live Feed">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          Live Feed
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Real-time tape</h1>
        <p className="mono mt-1 text-[11.5px] text-muted-foreground">
          {data?.length ?? 0} symbols · streaming via /ws/quotes
        </p>
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card p-8 text-center text-[12px] text-muted-foreground">
          Loading feed…
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card p-8 text-center text-[12px] text-destructive">
          Couldn't reach the market data backend —{" "}
          {error instanceof Error ? error.message : "unknown error"}.
        </section>
      )}

      {data && (
        <section className="rounded-lg border border-hairline bg-card">
          <div className="max-h-[760px] overflow-auto">
            <table className="w-full border-collapse">
              <thead className="sticky top-0 z-10 bg-surface text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
                <tr className="hairline-b">
                  <th className="px-3 py-1.5 text-left font-medium">Sym</th>
                  <th className="px-3 py-1.5 text-right font-medium">Last</th>
                  <th className="px-3 py-1.5 text-right font-medium">Bid</th>
                  <th className="px-3 py-1.5 text-right font-medium">Ask</th>
                  <th className="px-3 py-1.5 text-right font-medium">Chg %</th>
                  <th className="px-3 py-1.5 text-right font-medium">Vol</th>
                </tr>
              </thead>
              <tbody>
                {data.map((row) => (
                  <FeedRow key={row.sym} row={row} live={quotes[row.sym]} />
                ))}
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
}: {
  row: FeedItem;
  live: { price: number; chg: number } | undefined;
}) {
  const price = live?.price ?? row.p;
  const chg = live?.chg ?? row.chg;
  const priceFlash = useFlash(price);
  const up = chg >= 0;
  const halfSpread = (row.ask - row.bid) / 2;
  const bid = price - halfSpread;
  const ask = price + halfSpread;

  return (
    <tr className="hairline-t transition hover:bg-surface">
      <td className="px-3 py-1.5">
        <Link
          to="/company/$symbol"
          params={{ symbol: row.sym }}
          className="mono text-[12px] font-semibold text-foreground hover:text-primary"
        >
          {row.sym}
        </Link>
      </td>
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
