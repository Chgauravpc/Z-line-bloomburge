import { useMemo } from "react";
import { Link } from "@tanstack/react-router";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { fmtNum, fmtPct } from "@/lib/format";

export function TickerTape() {
  const { data } = useUniverse();
  const quotes = useQuoteStream();

  const items = useMemo(() => {
    if (!data) return [];
    return data.slice(0, 24).map((r) => {
      const live = quotes[r.t];
      return { t: r.t, p: live?.price ?? r.p, chg: live?.chg ?? r.chg };
    });
  }, [data, quotes]);

  if (items.length === 0) return null;

  return (
    <div className="hairline-b overflow-hidden bg-surface/40 py-1">
      <div className="flex w-max animate-[ticker-scroll_60s_linear_infinite] gap-6 hover:[animation-play-state:paused]">
        {[items, items].map((group, gi) => (
          <div key={gi} className="flex shrink-0 gap-6">
            {group.map((q, i) => {
              const up = (q.chg ?? 0) >= 0;
              return (
                <Link
                  key={`${gi}-${i}`}
                  to="/company/$symbol"
                  params={{ symbol: q.t }}
                  className="mono flex shrink-0 items-center gap-1.5 text-[10.5px] whitespace-nowrap hover:opacity-70"
                >
                  <span className="font-semibold text-foreground">{q.t}</span>
                  <span className="text-muted-foreground">{q.p != null ? fmtNum(q.p) : "—"}</span>
                  <span className={up ? "text-up" : "text-down"}>
                    {q.chg != null ? fmtPct(q.chg) : "—"}
                  </span>
                </Link>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}
