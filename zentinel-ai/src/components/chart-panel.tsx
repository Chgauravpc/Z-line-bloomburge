import { useMemo, useRef, useState, useEffect } from "react";
import { useHistory } from "@/hooks/use-history";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { fmtNum } from "@/lib/format";
import { sma, ema, bollinger, rsi, macd } from "@/lib/indicators";
import type { HistoryPeriod } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";
import { Sparkles, TrendingUp, Plus, X } from "lucide-react";

const TIMEFRAMES: HistoryPeriod[] = ["1D", "5D", "1M", "3M", "6M", "1Y", "5Y", "MAX"];
type Mode = "candle" | "line";
type Indicator = "sma" | "ema" | "bb" | "rsi" | "macd";
const INDICATORS: { key: Indicator; label: string }[] = [
  { key: "sma", label: "SMA" },
  { key: "ema", label: "EMA" },
  { key: "bb", label: "BB" },
  { key: "rsi", label: "RSI" },
  { key: "macd", label: "MACD" },
];

const COMPARE_COLORS = ["oklch(0.7 0.18 60)", "oklch(0.65 0.2 300)"];
const MAX_COMPARE = 2;

function pctSeries(closes: (number | null)[]): (number | null)[] {
  const base = closes.find((c): c is number => c != null && c !== 0);
  if (!base) return closes.map(() => null);
  return closes.map((c) => (c == null ? null : ((c - base) / base) * 100));
}

type C = { t: number; o: number; h: number; l: number; c: number; v: number };

const PAD = { top: 12, right: 48, bottom: 24, left: 12 };

function pathFor(
  values: (number | null)[],
  xFor: (i: number) => number,
  yFor: (v: number) => number,
): string {
  let d = "";
  let started = false;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v === null) continue;
    d += `${started ? "L" : "M"}${xFor(i).toFixed(1)},${yFor(v).toFixed(1)} `;
    started = true;
  }
  return d;
}

/** One line of the compare-mode crosshair tooltip. `value` is null when this series has no
 * point at the hovered index (e.g. a compared symbol with a shorter history) -- shown as a
 * dash, never a fabricated 0%, matching the rule everywhere else a figure can be missing. */
function PctRow({ color, symbol, value }: { color: string; symbol: string; value: number | null }) {
  return (
    <div className="flex items-center gap-1.5 text-foreground">
      <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
      <span className="text-muted-foreground">{symbol}</span>
      <span className="ml-auto">
        {value === null ? "—" : `${value >= 0 ? "+" : ""}${value.toFixed(2)}%`}
      </span>
    </div>
  );
}

export function ChartPanel({ symbol = "NVDA" }: { symbol?: string }) {
  const [tf, setTf] = useState<HistoryPeriod>("1M");
  const [mode, setMode] = useState<Mode>("candle");
  const [indicators, setIndicators] = useState<Set<Indicator>>(new Set());
  const [showAi, setShowAi] = useState(true);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [compare, setCompare] = useState<string[]>([]);
  const [compareInput, setCompareInput] = useState("");
  const [showCompareInput, setShowCompareInput] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState({ w: 800 });

  const addCompare = () => {
    const sym = compareInput.trim().toUpperCase();
    if (!sym || sym === symbol.toUpperCase() || compare.includes(sym)) return;
    if (compare.length >= MAX_COMPARE) return;
    setCompare((c) => [...c, sym]);
    setCompareInput("");
    setShowCompareInput(false);
  };
  const removeCompare = (sym: string) => setCompare((c) => c.filter((s) => s !== sym));

  const { data: history, isLoading, isError, error, refetch } = useHistory(symbol, tf);
  const { data: compareHistA } = useHistory(compare[0] ?? "", tf);
  const { data: compareHistB } = useHistory(compare[1] ?? "", tf);
  const compareHists = [compareHistA, compareHistB];
  const quotes = useQuoteStream();
  const live = quotes[symbol];

  useEffect(() => {
    if (!containerRef.current) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setDims({ w: e.contentRect.width });
    });
    ro.observe(containerRef.current);
    return () => ro.disconnect();
  }, []);

  const candles: C[] = useMemo(() => {
    if (!history) return [];
    return history.points.map((p) => ({
      t: Date.parse(p.t),
      o: p.o,
      h: p.h,
      l: p.l,
      c: p.c,
      v: p.v,
    }));
  }, [history]);

  const toggleIndicator = (key: Indicator) => {
    setIndicators((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const closes = useMemo(() => candles.map((c) => c.c), [candles]);

  const comparing = compare.length > 0;
  const compareSeries = useMemo(() => {
    if (!comparing) return [];
    return compare.map((sym, i) => {
      const pts = compareHists[i]?.points ?? [];
      return {
        sym,
        color: COMPARE_COLORS[i % COMPARE_COLORS.length],
        series: pctSeries(pts.map((p) => p.c)),
      };
    });
  }, [comparing, compare, compareHistA, compareHistB]);
  const mainPctSeries = useMemo(() => (comparing ? pctSeries(closes) : []), [comparing, closes]);

  const smaSeries = useMemo(
    () => (indicators.has("sma") ? sma(closes, 20) : null),
    [closes, indicators],
  );
  const emaSeries = useMemo(
    () => (indicators.has("ema") ? ema(closes, 20) : null),
    [closes, indicators],
  );
  const bbSeries = useMemo(
    () => (indicators.has("bb") ? bollinger(closes, 20, 2) : null),
    [closes, indicators],
  );
  const rsiSeries = useMemo(
    () => (indicators.has("rsi") ? rsi(closes, 14) : null),
    [closes, indicators],
  );
  const macdSeries = useMemo(
    () => (indicators.has("macd") ? macd(closes, 12, 26, 9) : null),
    [closes, indicators],
  );

  const pad = PAD;
  const mainH = 280;
  const volH = 56;
  const subH = 64;
  const plotW = Math.max(50, dims.w - pad.left - pad.right);

  const { lo, hi, yFromPrice } = useMemo(() => {
    if (candles.length === 0) return { lo: 0, hi: 1, yFromPrice: () => pad.top };
    const values = [...candles.map((c) => c.l), ...candles.map((c) => c.h)];
    if (bbSeries) {
      for (const b of bbSeries) {
        if (b.upper !== null) values.push(b.upper);
        if (b.lower !== null) values.push(b.lower);
      }
    }
    const rawLo = Math.min(...values);
    const rawHi = Math.max(...values);
    const p = (rawHi - rawLo) * 0.08 || 1;
    const lo = rawLo - p;
    const hi = rawHi + p;
    const plotH = mainH - pad.top - pad.bottom;
    const yFromPrice = (v: number) => pad.top + ((hi - v) / (hi - lo)) * plotH;
    return { lo, hi, yFromPrice };
  }, [candles, bbSeries]);

  const xStep = candles.length ? plotW / candles.length : 0;
  const xFor = (i: number) => pad.left + i * xStep + xStep / 2;

  const { loPct, hiPct, yFromPct } = useMemo(() => {
    if (!comparing) return { loPct: 0, hiPct: 1, yFromPct: () => pad.top };
    const values = [mainPctSeries, ...compareSeries.map((c) => c.series)]
      .flat()
      .filter((v): v is number => v !== null);
    const rawLo = values.length ? Math.min(...values, 0) : 0;
    const rawHi = values.length ? Math.max(...values, 0) : 1;
    const p = (rawHi - rawLo) * 0.1 || 1;
    const loPct = rawLo - p;
    const hiPct = rawHi + p;
    const plotH = mainH - pad.top - pad.bottom;
    const yFromPct = (v: number) => pad.top + ((hiPct - v) / (hiPct - loPct)) * plotH;
    return { loPct, hiPct, yFromPct };
  }, [comparing, mainPctSeries, compareSeries]);

  const pctGridLines = useMemo(() => {
    if (!comparing) return [];
    const n = 4;
    return Array.from({ length: n + 1 }, (_, i) => {
      const v = loPct + ((hiPct - loPct) * i) / n;
      return { v, y: yFromPct(v) };
    });
  }, [comparing, loPct, hiPct, yFromPct]);

  const gridLines = useMemo(() => {
    const n = 4;
    return Array.from({ length: n + 1 }, (_, i) => {
      const v = lo + ((hi - lo) * i) / n;
      return { v, y: yFromPrice(v) };
    });
  }, [lo, hi, yFromPrice]);

  const xTicks = useMemo(() => {
    const count = 6;
    const step = Math.max(1, Math.floor(candles.length / count));
    return candles.map((c, i) => ({ i, c })).filter(({ i }) => i % step === 0);
  }, [candles]);

  const first = candles[0];
  const last = candles[candles.length - 1];
  const lastPrice = live?.price ?? last?.c ?? 0;
  const prevClose = candles.length > 1 ? candles[candles.length - 2].c : (first?.c ?? lastPrice);
  const chg = lastPrice - prevClose;
  const chgPct = prevClose ? (chg / prevClose) * 100 : 0;
  const up = chg >= 0;
  const rangeChange = first && last ? ((last.c - first.c) / first.c) * 100 : 0;
  const lastY = candles.length ? yFromPrice(lastPrice) : 0;

  const maxVol = Math.max(1, ...candles.map((c) => c.v));
  const yFromVol = (v: number) => pad.top + (1 - v / maxVol) * (volH - pad.top - 6);

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left - pad.left;
    const i = Math.max(0, Math.min(candles.length - 1, Math.floor(x / xStep)));
    setHover({ i, x: xFor(i), y: yFromPrice(candles[i].c) });
  };

  if (isLoading) {
    return (
      <section className="flex h-[320px] items-center justify-center rounded-lg border border-hairline bg-card shadow-panel">
        <PanelLoading label={`Loading ${symbol} history…`} />
      </section>
    );
  }
  if (isError) {
    return (
      <section className="flex h-[320px] items-center justify-center rounded-lg border border-hairline bg-card shadow-panel">
        <PanelError error={error} onRetry={() => refetch()} />
      </section>
    );
  }
  if (candles.length === 0) {
    return (
      <section className="flex h-[320px] items-center justify-center rounded-lg border border-hairline bg-card shadow-panel text-[12px] text-muted-foreground">
        No price history for {symbol}.
      </section>
    );
  }

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <div className="flex flex-wrap items-start justify-between gap-4 p-5">
        <div>
          <div className="flex items-baseline gap-3">
            <span className="mono text-lg font-semibold text-foreground">{symbol}</span>
            {history?.fallback && (
              <span className="rounded border border-hairline px-1.5 py-0.5 text-[10px] tracking-wider text-muted-foreground uppercase">
                fallback: {history.fallback}
              </span>
            )}
          </div>
          <div className="mt-1.5 flex items-baseline gap-3">
            <span className="mono text-3xl font-semibold tracking-tight text-foreground">
              {fmtNum(lastPrice)}
            </span>
            <span className={`mono text-sm font-medium ${up ? "text-up" : "text-down"}`}>
              {up ? "▲" : "▼"} {fmtNum(Math.abs(chg))} ({fmtNum(Math.abs(chgPct))}%)
            </span>
            <span className="text-[11px] text-muted-foreground">
              vs. prev close · {tf} range {rangeChange >= 0 ? "+" : ""}
              {fmtNum(rangeChange)}%
            </span>
          </div>
        </div>

        <div className="flex flex-col items-end gap-2">
          <div className="flex items-center gap-1 rounded-md border border-hairline p-0.5">
            {TIMEFRAMES.map((t) => (
              <button
                key={t}
                onClick={() => setTf(t)}
                className={`mono rounded px-2.5 py-1 text-[11px] font-medium tracking-wider transition ${
                  tf === t
                    ? "bg-foreground text-background"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <button
              onClick={() => setMode((m) => (m === "candle" ? "line" : "candle"))}
              className="mono rounded-md border border-hairline px-2 py-1 text-[10.5px] font-medium tracking-wider text-muted-foreground hover:text-foreground"
            >
              {mode === "candle" ? "LINE" : "CANDLE"}
            </button>
            {INDICATORS.map((ind) => (
              <button
                key={ind.key}
                onClick={() => toggleIndicator(ind.key)}
                className={`mono rounded-md border px-2 py-1 text-[10.5px] font-semibold tracking-wider transition ${
                  indicators.has(ind.key)
                    ? "border-primary/60 bg-primary/10 text-primary"
                    : "border-hairline text-muted-foreground hover:text-foreground"
                }`}
              >
                {ind.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <span className="mono flex items-center gap-1.5 rounded-md border border-hairline px-2 py-1 text-[10.5px] font-semibold">
              <span className="h-2 w-2 rounded-full bg-primary" /> {symbol}
            </span>
            {compare.map((sym, i) => (
              <span
                key={sym}
                className="mono flex items-center gap-1.5 rounded-md border border-hairline px-2 py-1 text-[10.5px] font-semibold"
                style={{ color: COMPARE_COLORS[i % COMPARE_COLORS.length] }}
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ background: COMPARE_COLORS[i % COMPARE_COLORS.length] }}
                />
                {sym}
                <button onClick={() => removeCompare(sym)} aria-label={`Remove ${sym}`}>
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
            {compare.length < MAX_COMPARE &&
              (showCompareInput ? (
                <div className="flex items-center gap-1">
                  <input
                    autoFocus
                    value={compareInput}
                    onChange={(e) => setCompareInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && addCompare()}
                    onBlur={() => !compareInput && setShowCompareInput(false)}
                    placeholder="Symbol"
                    className="mono w-20 rounded-md border border-hairline bg-background px-2 py-1 text-[10.5px] uppercase outline-none focus:border-primary"
                  />
                </div>
              ) : (
                <button
                  onClick={() => setShowCompareInput(true)}
                  className="mono flex items-center gap-1 rounded-md border border-hairline px-2 py-1 text-[10.5px] font-medium tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <Plus className="h-3 w-3" /> Compare
                </button>
              ))}
          </div>
        </div>
      </div>

      <div ref={containerRef} className="relative">
        {comparing && (
          <svg
            width="100%"
            height={mainH}
            viewBox={`0 0 ${dims.w} ${mainH}`}
            onMouseMove={onMove}
            onMouseLeave={() => setHover(null)}
            className="block"
          >
            {pctGridLines.map((g, i) => (
              <g key={i}>
                <line
                  x1={pad.left}
                  x2={dims.w - pad.right}
                  y1={g.y}
                  y2={g.y}
                  stroke="var(--color-hairline)"
                  strokeDasharray={g.v === 0 ? "" : "2 3"}
                />
                <text
                  x={dims.w - pad.right + 6}
                  y={g.y + 3}
                  fill="var(--color-muted-foreground)"
                  fontSize={10}
                  fontFamily="var(--font-mono)"
                >
                  {g.v >= 0 ? "+" : ""}
                  {g.v.toFixed(1)}%
                </text>
              </g>
            ))}
            <path
              d={pathFor(mainPctSeries, xFor, yFromPct)}
              fill="none"
              stroke="var(--color-primary)"
              strokeWidth={1.5}
            />
            {compareSeries.map((c) => (
              <path
                key={c.sym}
                d={pathFor(c.series, xFor, yFromPct)}
                fill="none"
                stroke={c.color}
                strokeWidth={1.5}
              />
            ))}
            {xTicks.map(({ i, c }) => (
              <text
                key={i}
                x={xFor(i)}
                y={mainH - 6}
                textAnchor="middle"
                fill="var(--color-muted-foreground)"
                fontSize={10}
                fontFamily="var(--font-mono)"
              >
                {new Date(c.t).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
              </text>
            ))}

            {hover && (
              <g pointerEvents="none">
                <line
                  x1={hover.x}
                  x2={hover.x}
                  y1={pad.top}
                  y2={mainH - pad.bottom}
                  stroke="var(--color-hairline)"
                />
              </g>
            )}
          </svg>
        )}

        {comparing && hover && (
          <div
            className="pointer-events-none absolute rounded-md border border-hairline bg-popover px-2 py-1.5 text-[10.5px] shadow-sm"
            style={{
              left: Math.min(dims.w - 190, Math.max(0, hover.x + 8)),
              top: pad.top + 4,
              fontFamily: "var(--font-mono)",
            }}
          >
            <div className="mb-1 font-semibold text-muted-foreground">
              {new Date(candles[hover.i].t).toLocaleDateString("en-US", {
                month: "short",
                day: "numeric",
                year: "numeric",
              })}
            </div>
            <div className="space-y-0.5">
              <PctRow color="var(--color-primary)" symbol={symbol} value={mainPctSeries[hover.i]} />
              {compareSeries.map((c) => (
                <PctRow key={c.sym} color={c.color} symbol={c.sym} value={c.series[hover.i]} />
              ))}
            </div>
          </div>
        )}

        {!comparing && (
          <>
            <svg
              width="100%"
              height={mainH}
              viewBox={`0 0 ${dims.w} ${mainH}`}
              onMouseMove={onMove}
              onMouseLeave={() => setHover(null)}
              className="block"
            >
              {gridLines.map((g, i) => (
                <g key={i}>
                  <line
                    x1={pad.left}
                    x2={dims.w - pad.right}
                    y1={g.y}
                    y2={g.y}
                    stroke="var(--color-hairline)"
                    strokeDasharray={i === 0 || i === gridLines.length - 1 ? "" : "2 3"}
                  />
                  <text
                    x={dims.w - pad.right + 6}
                    y={g.y + 3}
                    fill="var(--color-muted-foreground)"
                    fontSize={10}
                    fontFamily="var(--font-mono)"
                  >
                    {g.v.toFixed(1)}
                  </text>
                </g>
              ))}

              {bbSeries && (
                <path
                  d={`${pathFor(
                    bbSeries.map((b) => b.upper),
                    xFor,
                    yFromPrice,
                  )} L${bbSeries
                    .map((b, i) =>
                      b.lower !== null
                        ? `${xFor(i).toFixed(1)},${yFromPrice(b.lower).toFixed(1)}`
                        : "",
                    )
                    .filter(Boolean)
                    .reverse()
                    .join(" L")} Z`}
                  fill="var(--color-primary)"
                  opacity={0.06}
                  stroke="none"
                />
              )}

              {mode === "candle" ? (
                candles.map((c, i) => {
                  const cx = xFor(i);
                  const bw = Math.max(1.5, xStep * 0.62);
                  const isUp = c.c >= c.o;
                  const color = isUp ? "var(--color-up)" : "var(--color-down)";
                  const yH = yFromPrice(c.h);
                  const yL = yFromPrice(c.l);
                  const yO = yFromPrice(c.o);
                  const yC = yFromPrice(c.c);
                  const bodyY = Math.min(yO, yC);
                  const bodyH = Math.max(1, Math.abs(yO - yC));
                  return (
                    <g key={i}>
                      <line x1={cx} x2={cx} y1={yH} y2={yL} stroke={color} strokeWidth={1} />
                      <rect
                        x={cx - bw / 2}
                        y={bodyY}
                        width={bw}
                        height={bodyH}
                        fill={isUp ? color : "var(--color-background)"}
                        stroke={color}
                        strokeWidth={1}
                      />
                    </g>
                  );
                })
              ) : (
                <path
                  d={pathFor(closes, xFor, yFromPrice)}
                  fill="none"
                  stroke="var(--color-primary)"
                  strokeWidth={1.5}
                />
              )}

              {smaSeries && (
                <path
                  d={pathFor(smaSeries, xFor, yFromPrice)}
                  fill="none"
                  stroke="var(--color-up)"
                  strokeWidth={1.2}
                />
              )}
              {emaSeries && (
                <path
                  d={pathFor(emaSeries, xFor, yFromPrice)}
                  fill="none"
                  stroke="oklch(0.7 0.18 60)"
                  strokeWidth={1.2}
                />
              )}
              {bbSeries && (
                <>
                  <path
                    d={pathFor(
                      bbSeries.map((b) => b.upper),
                      xFor,
                      yFromPrice,
                    )}
                    fill="none"
                    stroke="var(--color-primary)"
                    strokeWidth={1}
                    opacity={0.5}
                  />
                  <path
                    d={pathFor(
                      bbSeries.map((b) => b.lower),
                      xFor,
                      yFromPrice,
                    )}
                    fill="none"
                    stroke="var(--color-primary)"
                    strokeWidth={1}
                    opacity={0.5}
                  />
                </>
              )}

              <line
                x1={pad.left}
                x2={dims.w - pad.right}
                y1={lastY}
                y2={lastY}
                stroke="var(--color-primary)"
                strokeDasharray="2 3"
                strokeWidth={1}
                opacity={0.6}
              />
              <rect
                x={dims.w - pad.right + 2}
                y={lastY - 8}
                width={44}
                height={16}
                fill="var(--color-primary)"
                rx={2}
              />
              <text
                x={dims.w - pad.right + 24}
                y={lastY + 3}
                textAnchor="middle"
                fill="var(--color-primary-foreground)"
                fontSize={10}
                fontFamily="var(--font-mono)"
                fontWeight={600}
              >
                {lastPrice.toFixed(2)}
              </text>

              {xTicks.map(({ i, c }) => (
                <text
                  key={i}
                  x={xFor(i)}
                  y={mainH - 6}
                  textAnchor="middle"
                  fill="var(--color-muted-foreground)"
                  fontSize={10}
                  fontFamily="var(--font-mono)"
                >
                  {new Date(c.t).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
                </text>
              ))}

              {hover && (
                <g pointerEvents="none">
                  <line
                    x1={hover.x}
                    x2={hover.x}
                    y1={pad.top}
                    y2={mainH - pad.bottom}
                    stroke="var(--color-hairline)"
                  />
                </g>
              )}
            </svg>

            {hover && (
              <div
                className="pointer-events-none absolute rounded-md border border-hairline bg-popover px-2 py-1.5 text-[10.5px] shadow-sm"
                style={{
                  left: Math.min(dims.w - 190, Math.max(0, hover.x + 8)),
                  top: pad.top + 4,
                  fontFamily: "var(--font-mono)",
                }}
              >
                <div className="mb-1 font-semibold text-muted-foreground">
                  {new Date(candles[hover.i].t).toLocaleDateString("en-US", {
                    month: "short",
                    day: "numeric",
                    year: "numeric",
                  })}
                </div>
                <div className="grid grid-cols-4 gap-x-3 text-foreground">
                  <span>O {candles[hover.i].o.toFixed(2)}</span>
                  <span>H {candles[hover.i].h.toFixed(2)}</span>
                  <span>L {candles[hover.i].l.toFixed(2)}</span>
                  <span>C {candles[hover.i].c.toFixed(2)}</span>
                </div>
              </div>
            )}

            {}
            <svg
              width="100%"
              height={volH}
              viewBox={`0 0 ${dims.w} ${volH}`}
              className="hairline-t block"
            >
              {candles.map((c, i) => {
                const cx = xFor(i);
                const bw = Math.max(1, xStep * 0.62);
                const isUp = c.c >= c.o;
                const barH = volH - yFromVol(c.v) - 6;
                return (
                  <rect
                    key={i}
                    x={cx - bw / 2}
                    y={yFromVol(c.v)}
                    width={bw}
                    height={Math.max(0.5, barH)}
                    fill={isUp ? "var(--color-up)" : "var(--color-down)"}
                    opacity={0.5}
                  />
                );
              })}
            </svg>

            {rsiSeries && (
              <svg
                width="100%"
                height={subH}
                viewBox={`0 0 ${dims.w} ${subH}`}
                className="hairline-t block"
              >
                {[30, 70].map((level) => {
                  const y = pad.top + (1 - level / 100) * (subH - pad.top - 6);
                  return (
                    <line
                      key={level}
                      x1={pad.left}
                      x2={dims.w - pad.right}
                      y1={y}
                      y2={y}
                      stroke="var(--color-hairline)"
                      strokeDasharray="2 3"
                    />
                  );
                })}
                <path
                  d={pathFor(
                    rsiSeries,
                    xFor,
                    (v) => pad.top + (1 - v / 100) * (subH - pad.top - 6),
                  )}
                  fill="none"
                  stroke="oklch(0.7 0.18 60)"
                  strokeWidth={1.2}
                />
                <text
                  x={dims.w - pad.right + 6}
                  y={pad.top + 8}
                  fill="var(--color-muted-foreground)"
                  fontSize={9}
                  fontFamily="var(--font-mono)"
                >
                  RSI
                </text>
              </svg>
            )}

            {macdSeries && (
              <svg
                width="100%"
                height={subH}
                viewBox={`0 0 ${dims.w} ${subH}`}
                className="hairline-t block"
              >
                {(() => {
                  const hists = macdSeries.map((m) => m.hist ?? 0);
                  const maxAbs = Math.max(0.01, ...hists.map((h) => Math.abs(h)));
                  const zeroY = pad.top + (subH - pad.top - 6) / 2;
                  const yFromHist = (v: number) =>
                    zeroY - ((v / maxAbs) * (subH - pad.top - 6)) / 2;
                  return (
                    <>
                      <line
                        x1={pad.left}
                        x2={dims.w - pad.right}
                        y1={zeroY}
                        y2={zeroY}
                        stroke="var(--color-hairline)"
                      />
                      {macdSeries.map((m, i) => {
                        if (m.hist === null) return null;
                        const cx = xFor(i);
                        const bw = Math.max(1, xStep * 0.62);
                        const y = yFromHist(m.hist);
                        const barY = Math.min(y, zeroY);
                        const barH = Math.max(0.5, Math.abs(y - zeroY));
                        return (
                          <rect
                            key={i}
                            x={cx - bw / 2}
                            y={barY}
                            width={bw}
                            height={barH}
                            fill={m.hist >= 0 ? "var(--color-up)" : "var(--color-down)"}
                            opacity={0.6}
                          />
                        );
                      })}
                      <path
                        d={pathFor(
                          macdSeries.map((m) => m.macd),
                          xFor,
                          yFromHist,
                        )}
                        fill="none"
                        stroke="var(--color-primary)"
                        strokeWidth={1.1}
                      />
                      <path
                        d={pathFor(
                          macdSeries.map((m) => m.signal),
                          xFor,
                          yFromHist,
                        )}
                        fill="none"
                        stroke="oklch(0.7 0.18 60)"
                        strokeWidth={1.1}
                      />
                    </>
                  );
                })()}
                <text
                  x={dims.w - pad.right + 6}
                  y={pad.top + 8}
                  fill="var(--color-muted-foreground)"
                  fontSize={9}
                  fontFamily="var(--font-mono)"
                >
                  MACD
                </text>
              </svg>
            )}
          </>
        )}
      </div>

      {comparing && (
        <div className="hairline-t overflow-x-auto">
          <table className="w-full">
            <caption className="sr-only">Comparison of the selected symbols</caption>
            <thead className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              <tr className="hairline-b">
                <th scope="col" className="px-4 py-2 text-left font-medium">
                  Symbol
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Price
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Change
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  % Change
                </th>
              </tr>
            </thead>
            <tbody>
              <tr className="hairline-t">
                <td className="px-4 py-2">
                  <span className="mono flex items-center gap-1.5 text-[12px] font-semibold">
                    <span className="h-2 w-2 rounded-full bg-primary" /> {symbol}
                  </span>
                </td>
                <td className="mono px-3 py-2 text-right text-[12px]">{fmtNum(lastPrice)}</td>
                <td
                  className={`mono px-3 py-2 text-right text-[12px] ${up ? "text-up" : "text-down"}`}
                >
                  {up ? "+" : ""}
                  {fmtNum(chg)}
                </td>
                <td
                  className={`mono px-3 py-2 text-right text-[12px] ${up ? "text-up" : "text-down"}`}
                >
                  {up ? "+" : ""}
                  {fmtNum(chgPct)}%
                </td>
              </tr>
              {compareSeries.map((c, i) => {
                const pts = compareHists[i]?.points ?? [];
                const validCloses = pts.map((p) => p.c).filter((v): v is number => v != null);
                const lastClose = validCloses[validCloses.length - 1] ?? null;
                const firstClose = validCloses[0] ?? null;
                const cChg = lastClose != null && firstClose != null ? lastClose - firstClose : 0;
                const cPct = c.series.filter((v): v is number => v != null).at(-1) ?? 0;
                const cUp = cChg >= 0;
                return (
                  <tr key={c.sym} className="hairline-t">
                    <td className="px-4 py-2">
                      <span
                        className="mono flex items-center gap-1.5 text-[12px] font-semibold"
                        style={{ color: c.color }}
                      >
                        <span className="h-2 w-2 rounded-full" style={{ background: c.color }} />
                        {c.sym}
                      </span>
                    </td>
                    <td className="mono px-3 py-2 text-right text-[12px]">
                      {lastClose != null ? fmtNum(lastClose) : "—"}
                    </td>
                    <td
                      className={`mono px-3 py-2 text-right text-[12px] ${cUp ? "text-up" : "text-down"}`}
                    >
                      {cUp ? "+" : ""}
                      {fmtNum(cChg)}
                    </td>
                    <td
                      className={`mono px-3 py-2 text-right text-[12px] ${cUp ? "text-up" : "text-down"}`}
                    >
                      {cUp ? "+" : ""}
                      {fmtNum(cPct)}%
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {showAi && (
        <div className="hairline-t flex items-start gap-3 bg-[color:var(--color-ai-bg)] px-5 py-3">
          <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-primary/15">
            <Sparkles className="h-3 w-3 text-primary" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-[10px] font-semibold tracking-wider text-primary uppercase">
              Chart summary <span className="text-muted-foreground">· computed</span>
            </div>
            <p className="mt-0.5 text-[13px] leading-relaxed text-foreground">
              {symbol} is {rangeChange >= 0 ? "trading higher" : "trading lower"} over the {tf}{" "}
              window, a {rangeChange >= 0 ? "+" : ""}
              {fmtNum(rangeChange)}% move.{" "}
              {indicators.has("rsi") && rsiSeries && rsiSeries[rsiSeries.length - 1] !== null
                ? `RSI(14) is at ${fmtNum(rsiSeries[rsiSeries.length - 1] as number, 1)}${(rsiSeries[rsiSeries.length - 1] as number) > 70 ? " — overbought territory." : (rsiSeries[rsiSeries.length - 1] as number) < 30 ? " — oversold territory." : "."}`
                : ""}
            </p>
          </div>
          <button
            onClick={() => setShowAi(false)}
            className="text-[10px] text-muted-foreground hover:text-foreground"
          >
            hide
          </button>
        </div>
      )}
      {!showAi && (
        <button
          onClick={() => setShowAi(true)}
          className="hairline-t flex w-full items-center gap-2 px-5 py-2 text-[11px] text-muted-foreground hover:bg-surface"
        >
          <TrendingUp className="h-3 w-3 text-primary" /> Show AI insight
        </button>
      )}
    </section>
  );
}
