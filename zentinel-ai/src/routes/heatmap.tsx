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

const MAX_TILES = 150;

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

  const tiles = useMemo(() => {
    if (!data) return [];
    const rows = data
      .filter((r) => r.mc != null && r.mc > 0 && (sector === "All" || r.s === sector))
      .map((r) => {
        const live = quotes[r.t];
        return { t: r.t, n: r.n, mc: r.mc as number, chg: live?.chg ?? r.chg ?? 0 };
      })
      .sort((a, b) => b.mc - a.mc)
      .slice(0, MAX_TILES);

    return squarify(
      rows.map((r) => ({ value: r.mc, item: r })),
      { x: 0, y: 0, w: dims.w, h: dims.h },
    );
  }, [data, quotes, dims, sector]);

  return (
    <AppShell aiContext="Heatmap">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Heatmap
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">
            Sized by market cap, colored by day change
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <SectorFilter value={sector} onChange={setSector} sectors={sectors} />
          <div className="flex items-center gap-2 text-[10.5px] text-muted-foreground">
          <span>-3%</span>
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
          <span>+3%</span>
          </div>
        </div>
      </div>

      <div
        ref={containerRef}
        className="relative h-[620px] w-full overflow-hidden rounded-lg border border-hairline bg-card"
      >
        {tiles.map((t) => {
          const chg = t.item.chg;
          const intensity = Math.min(1, Math.abs(chg) / 3) * 70;
          const tone = chg >= 0 ? "var(--color-up)" : "var(--color-down)";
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
