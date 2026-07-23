import { createFileRoute } from "@tanstack/react-router";
import { useMemo, useRef, useState, useEffect } from "react";
import { AppShell } from "@/components/app-shell";
import { useEcon } from "@/hooks/use-econ";
import { PanelLoading, PanelError } from "@/components/panel-state";

export const Route = createFileRoute("/econ")({
  head: () => ({
    meta: [
      { title: "Econ / Macro · Z Terminal" },
      { name: "description", content: "Macro backdrop and Treasury yield curve." },
    ],
  }),
  component: EconPage,
});

function EconPage() {
  const { data, isLoading, isError, error, refetch } = useEcon();

  return (
    <AppShell aiContext="Econ / Macro">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          Econ / Macro
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Macro backdrop</h1>
        {data?.asOf && (
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">as of {data.asOf}</p>
        )}
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelLoading label="Loading macro data…" />
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelError error={error} onRetry={() => refetch()} />
        </section>
      )}

      {data && (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {data.macros.map((m) => (
              <div
                key={m.l}
                className={`rounded-lg border border-hairline bg-card px-4 py-3 ${m.stale ? "opacity-50" : ""}`}
              >
                <div className="text-[9.5px] font-medium tracking-wider text-muted-foreground uppercase">
                  {m.l}
                </div>
                <div className="mono mt-0.5 text-lg font-semibold text-foreground">{m.v}</div>
                {m.stale && <div className="mt-0.5 text-[9px] text-muted-foreground">stale</div>}
              </div>
            ))}
          </div>

          <YieldCurve points={data.yields} />
        </div>
      )}
    </AppShell>
  );
}

function YieldCurve({ points }: { points: { t: string; r: number | null; stale: boolean }[] }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  const h = 260;
  const pad = { top: 16, right: 20, bottom: 28, left: 44 };

  useEffect(() => {
    if (!containerRef.current) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setW(e.contentRect.width);
    });
    ro.observe(containerRef.current);
    return () => ro.disconnect();
  }, []);

  const valid = points.filter((p) => p.r !== null);
  const { lo, hi } = useMemo(() => {
    const values = valid.map((p) => p.r as number);
    if (values.length === 0) return { lo: 0, hi: 5 };
    const rawLo = Math.min(...values);
    const rawHi = Math.max(...values);
    const pad = (rawHi - rawLo) * 0.15 || 0.5;
    return { lo: rawLo - pad, hi: rawHi + pad };
  }, [valid]);

  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;
  const xFor = (i: number) =>
    pad.left + (points.length > 1 ? (i / (points.length - 1)) * plotW : plotW / 2);
  const yFor = (v: number) => pad.top + (1 - (v - lo) / (hi - lo || 1)) * plotH;

  const path = points
    .map((p, i) =>
      p.r !== null
        ? `${i === 0 || points[i - 1]?.r === null ? "M" : "L"}${xFor(i).toFixed(1)},${yFor(p.r).toFixed(1)}`
        : "",
    )
    .filter(Boolean)
    .join(" ");

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b px-4 py-3">
        <h2 className="text-[13px] font-semibold text-foreground">Treasury Yield Curve</h2>
      </div>
      <div ref={containerRef} className="p-2">
        <svg width="100%" height={h} viewBox={`0 0 ${w} ${h}`}>
          {[0, 0.25, 0.5, 0.75, 1].map((f) => {
            const v = lo + (hi - lo) * f;
            const y = yFor(v);
            return (
              <g key={f}>
                <line
                  x1={pad.left}
                  x2={w - pad.right}
                  y1={y}
                  y2={y}
                  stroke="var(--color-hairline)"
                  strokeDasharray="2 3"
                />
                <text
                  x={pad.left - 6}
                  y={y + 3}
                  textAnchor="end"
                  fill="var(--color-muted-foreground)"
                  fontSize={10}
                  fontFamily="var(--font-mono)"
                >
                  {v.toFixed(1)}%
                </text>
              </g>
            );
          })}
          <path d={path} fill="none" stroke="var(--color-primary)" strokeWidth={1.6} />
          {points.map((p, i) =>
            p.r !== null ? (
              <circle
                key={p.t}
                cx={xFor(i)}
                cy={yFor(p.r)}
                r={2.5}
                fill={p.stale ? "var(--color-muted-foreground)" : "var(--color-primary)"}
              />
            ) : null,
          )}
          {points.map((p, i) => (
            <text
              key={p.t}
              x={xFor(i)}
              y={h - 8}
              textAnchor="middle"
              fill="var(--color-muted-foreground)"
              fontSize={10}
              fontFamily="var(--font-mono)"
            >
              {p.t}
            </text>
          ))}
        </svg>
      </div>
    </section>
  );
}
