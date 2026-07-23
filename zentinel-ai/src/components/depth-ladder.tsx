import { useMemo } from "react";
import { fmtNum } from "@/lib/format";

function mulberry32(seed: number) {
  return function () {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const LEVELS = 8;

export function DepthLadder({ symbol, price }: { symbol: string; price: number | null }) {
  const { bids, asks, maxSize } = useMemo(() => {
    if (!price) return { bids: [], asks: [], maxSize: 1 };
    const rnd = mulberry32(
      [...symbol].reduce((a, c) => a + c.charCodeAt(0), 0) + Math.floor(price),
    );
    const spread = price * 0.0006 + 0.01;
    const tick = Math.max(0.01, spread / 3);
    const bids = Array.from({ length: LEVELS }, (_, i) => ({
      px: price - spread / 2 - i * tick,
      sz: Math.round(200 + rnd() * 4000),
    }));
    const asks = Array.from({ length: LEVELS }, (_, i) => ({
      px: price + spread / 2 + i * tick,
      sz: Math.round(200 + rnd() * 4000),
    }));
    const maxSize = Math.max(...bids.map((b) => b.sz), ...asks.map((a) => a.sz));
    return { bids, asks, maxSize };
  }, [symbol, price]);

  if (!price) return null;

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b px-4 py-3">
        <h2 className="text-[13px] font-semibold text-foreground">Simulated Depth (L2)</h2>
        <p className="mt-0.5 text-[10.5px] text-muted-foreground">
          Synthetic order book — real L2 data requires a paid market-data feed, not available here.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-4 p-4">
        <DepthSide title="Bid" rows={bids} side="bid" maxSize={maxSize} />
        <DepthSide title="Ask" rows={asks} side="ask" maxSize={maxSize} />
      </div>
    </section>
  );
}

function DepthSide({
  title,
  rows,
  side,
  maxSize,
}: {
  title: string;
  rows: { px: number; sz: number }[];
  side: "bid" | "ask";
  maxSize: number;
}) {
  const color = side === "bid" ? "text-up" : "text-down";
  const barColor = side === "bid" ? "bg-up/25" : "bg-down/25";
  return (
    <div>
      <div className="mb-1.5 flex justify-between text-[9.5px] font-medium tracking-wider text-muted-foreground uppercase">
        <span>Size</span>
        <span>{title}</span>
      </div>
      <div className="flex flex-col gap-[3px]">
        {rows.map((r, i) => (
          <div
            key={i}
            className="relative flex items-center justify-between overflow-hidden rounded-sm px-1.5 py-0.5"
          >
            <div
              className={`absolute inset-y-0 ${side === "bid" ? "right-0" : "left-0"} ${barColor}`}
              style={{ width: `${(r.sz / maxSize) * 100}%` }}
            />
            <span className="mono relative z-10 text-[10.5px] text-muted-foreground">
              {r.sz.toLocaleString()}
            </span>
            <span className={`mono relative z-10 text-[10.5px] font-semibold ${color}`}>
              {fmtNum(r.px)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
