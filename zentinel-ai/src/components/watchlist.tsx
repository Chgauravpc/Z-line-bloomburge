import { Link } from "@tanstack/react-router";
import { Star } from "lucide-react";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useFlash } from "@/hooks/use-flash";
import { useWatchlist } from "@/hooks/use-watchlist";
import { useHistory } from "@/hooks/use-history";
import { fmtNum, fmtPct } from "@/lib/format";

/**
 * A real 1-day trend line from `/api/history`. This used to be a synthetic curve from
 * `generateCandles` -- a random walk seeded off the symbol, so the shape meant nothing next
 * to the real price beside it. Now it draws the actual intraday closes, or nothing while
 * loading / on error, rather than an invented shape.
 */
function Sparkline({ symbol, up }: { symbol: string; up: boolean }) {
  const { data } = useHistory(symbol, "1D");
  const closes = (data?.points ?? []).map((p) => p.c);
  const w = 64;
  const h = 20;

  if (closes.length < 2) {
    return <div style={{ width: w, height: h }} className="shrink-0" aria-hidden />;
  }

  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const path = closes
    .map((v, i) => {
      const x = (i / (closes.length - 1)) * w;
      const y = h - ((v - min) / Math.max(0.0001, max - min)) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg width={w} height={h} className="shrink-0">
      <path
        d={path}
        fill="none"
        stroke={up ? "var(--color-up)" : "var(--color-down)"}
        strokeWidth={1.2}
      />
    </svg>
  );
}

export function Watchlist({ current }: { current?: string }) {
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const { symbols: watched, toggle: toggleWatchlist } = useWatchlist();

  const rows = (universe ?? [])
    .filter((r) => watched.includes(r.t))
    .map((r) => {
      const live = quotes[r.t];
      return live ? { ...r, p: live.price, chg: live.chg } : r;
    });

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <div className="hairline-b flex items-center justify-between px-4 py-3">
        <div>
          <h2 className="text-[13px] font-semibold text-foreground">Watchlist</h2>
          <p className="text-[10.5px] text-muted-foreground">{rows.length} symbols · real-time</p>
        </div>
        <Link to="/" className="text-[11px] text-primary hover:underline">
          Edit
        </Link>
      </div>
      {rows.length === 0 ? (
        <div className="px-4 py-8 text-center text-[11.5px] text-muted-foreground">
          Star symbols in{" "}
          <Link to="/" className="text-primary hover:underline">
            Overview
          </Link>{" "}
          to add them here.
        </div>
      ) : (
        <div className="max-h-[520px] overflow-auto">
          <table className="w-full">
            <caption className="sr-only">Watchlist symbols with live price and change</caption>
            <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              <tr className="hairline-b">
                <th scope="col" className="px-3 py-1.5 text-left font-medium">
                  Symbol
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Last
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Chg %
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Trend
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((q) => (
                <WatchlistRow
                  key={q.t}
                  row={q}
                  current={current}
                  toggleWatchlist={toggleWatchlist}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function WatchlistRow({
  row,
  current,
  toggleWatchlist,
}: {
  row: { t: string; n: string; p: number | null; chg: number | null };
  current?: string;
  toggleWatchlist: (symbol: string) => void;
}) {
  const priceFlash = useFlash(row.p ?? undefined);
  const up = (row.chg ?? 0) >= 0;
  return (
    <tr
      className={`hairline-t transition hover:bg-surface ${current === row.t ? "bg-primary/[0.04]" : ""}`}
    >
      <td className="px-3 py-2">
        <div className="flex items-center gap-2">
          <button
            onClick={() => toggleWatchlist(row.t)}
            aria-label="Remove from watchlist"
            className="text-primary"
          >
            <Star className="h-3 w-3" fill="currentColor" />
          </button>
          <Link
            to="/company/$symbol"
            params={{ symbol: row.t }}
            className="flex min-w-0 items-center gap-2"
          >
            <span className="mono text-[12.5px] font-semibold text-foreground">{row.t}</span>
            <span className="hidden truncate text-[10.5px] text-muted-foreground xl:inline">
              {row.n}
            </span>
          </Link>
        </div>
      </td>
      <td className={`mono px-3 py-2 text-right text-[12.5px] text-foreground ${priceFlash}`}>
        {row.p != null ? fmtNum(row.p) : "—"}
      </td>
      <td className={`mono px-3 py-2 text-right text-[12px] ${up ? "text-up" : "text-down"}`}>
        {row.chg != null ? fmtPct(row.chg) : "—"}
      </td>
      <td className="px-3 py-2 text-right">
        <div className="ml-auto inline-block">
          <Sparkline symbol={row.t} up={up} />
        </div>
      </td>
    </tr>
  );
}
