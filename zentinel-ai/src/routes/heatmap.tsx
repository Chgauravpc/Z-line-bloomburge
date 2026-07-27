import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useMemo, useRef, useState, useEffect } from "react";
import { AppShell } from "@/components/app-shell";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { squarify } from "@/lib/treemap";
import { fmtPct } from "@/lib/format";
import { PanelLoading, PanelError } from "@/components/panel-state";
import { SectorFilter, sectorsOf } from "@/components/sector-filter";

export const Route = createFileRoute("/heatmap")({
  head: () => ({
    meta: [
      { title: "Heatmap · Z Terminal" },
      {
        name: "description",
        content: "Universe heatmap sized by market cap, colored by day change.",
      },
    ],
  }),
  component: HeatmapPage,
});

const MAX_TILES = 50;

// A tile's color runs from a visible floor tint up to a near-solid peak. Without the floor a
// day where one name is up +8% and the rest up ~0.3% renders almost entirely white, because
// each tile is normalised against that +8% extreme -- so any non-flat move gets at least
// FLOOR% of its side's color, and the darkest gainer/loser reaches PEAK%.
const TINT_FLOOR = 75;
const TINT_PEAK = 100;

function HeatmapPage() {
  const { data, isLoading, isError, error, refetch } = useUniverse();
  const quotes = useQuoteStream();
  const navigate = useNavigate();
  const containerRef = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState({ w: 1000, h: 560 });
  const [sector, setSector] = useState("All");
  const sectors = useMemo(() => sectorsOf(data), [data]);

  useEffect(() => {
    if (!containerRef.current) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setDims({ w: e.contentRect.width, h: e.contentRect.height });
    });
    ro.observe(containerRef.current);
    return () => ro.disconnect();
  }, []);

  const { tiles, maxGain, maxLoss } = useMemo(() => {
    if (!data) return { tiles: [], maxGain: 0, maxLoss: 0 };
    const rows = data
      .filter((r) => r.mc != null && r.mc > 0 && (sector === "All" || r.s === sector))
      .map((r) => {
        const live = quotes[r.t];
        return { t: r.t, n: r.n, mc: r.mc as number, chg: live?.chg ?? r.chg ?? 0 };
      })
      .sort((a, b) => b.mc - a.mc)
      .slice(0, MAX_TILES);

    // Shade relative to the tiles actually shown: the biggest gainer is the darkest green
    // and the biggest loser the darkest red, with everything scaled between. Recomputed as
    // prices move, so the map re-normalises live rather than against a fixed +/-3% band.
    const changes = rows.map((r) => r.chg);
    const maxGain = Math.max(0, ...changes);
    const maxLoss = Math.min(0, ...changes);

    return {
      tiles: squarify(
        rows.map((r) => ({ value: r.mc, item: r })),
        { x: 0, y: 0, w: dims.w, h: dims.h },
      ),
      maxGain,
      maxLoss,
    };
  }, [data, quotes, dims, sector]);

  return (
    <AppShell aiContext="Heatmap">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Heatmap
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">
            Top 50 by market cap, shaded by day's move
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <SectorFilter value={sector} onChange={setSector} sectors={sectors} />
          <div className="flex items-center gap-2 text-[10.5px] text-muted-foreground">
            <span className="mono">{maxLoss < 0 ? fmtPct(maxLoss) : "0%"}</span>
            <div
              className="h-2 w-20 rounded-full"
              style={{
                background: "linear-gradient(to right, var(--color-down), var(--color-surface-2))",
              }}
            />
            <span>0</span>
            <div
              className="h-2 w-20 rounded-full"
              style={{
                background: "linear-gradient(to right, var(--color-surface-2), var(--color-up))",
              }}
            />
            <span className="mono">{maxGain > 0 ? fmtPct(maxGain) : "0%"}</span>
          </div>
        </div>
      </div>

      <div
        ref={containerRef}
        className="relative h-[620px] w-full overflow-hidden rounded-lg border border-hairline bg-card"
      >
        {tiles.map((t) => {
          const chg = t.item.chg;
          const up = chg >= 0;
          // Normalise each tile to its side's extreme in the current view, so the biggest
          // gainer/loser is the darkest shade and everything else scales toward neutral.
          const denom = up ? maxGain : maxLoss;
          const frac = denom ? Math.min(1, chg / denom) : 0;
          // Ease with a sqrt so small moves still pick up meaningful color instead of hugging
          // zero, then lift onto a visible floor so anything green is tinted green and anything
          // red is tinted red. Only a dead-flat 0% stays neutral.
          const intensity = chg === 0 ? 0 : TINT_FLOOR + Math.sqrt(frac) * (TINT_PEAK - TINT_FLOOR);
          const tone = up ? "var(--color-up)" : "var(--color-down)";
          const showLabel = t.w > 42 && t.h > 26;
          return (
            <button
              key={t.item.t}
              onClick={() => navigate({ to: "/company/$symbol", params: { symbol: t.item.t } })}
              className="absolute flex flex-col items-center justify-center overflow-hidden border border-background/40 text-left transition hover:z-10 hover:outline hover:outline-1 hover:outline-primary"
              style={{
                left: t.x,
                top: t.y,
                width: Math.max(0, t.w - 1),
                height: Math.max(0, t.h - 1),
                background: `color-mix(in oklch, ${tone} ${intensity}%, var(--color-surface-2))`,
              }}
              title={`${t.item.t} · ${t.item.n} · ${fmtPct(chg)}`}
            >
              {showLabel && (
                <>
                  <span className="mono text-[11px] font-bold text-foreground">{t.item.t}</span>
                  <span className="mono text-[9.5px] text-foreground/80">{fmtPct(chg)}</span>
                </>
              )}
            </button>
          );
        })}
        {tiles.length === 0 &&
          (isError ? (
            <div className="flex h-full items-center justify-center">
              <PanelError error={error} onRetry={() => refetch()} />
            </div>
          ) : isLoading ? (
            <div className="flex h-full items-center justify-center">
              <PanelLoading label="Loading universe…" />
            </div>
          ) : null)}
      </div>
    </AppShell>
  );
}
