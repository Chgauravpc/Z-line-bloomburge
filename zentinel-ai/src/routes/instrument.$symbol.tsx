import { createFileRoute, Link } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { ChartPanel } from "@/components/chart-panel";
import { useWorld } from "@/hooks/use-world";
import { fmtNum, fmtPct } from "@/lib/format";
import type { WorldRow } from "@/lib/repositories/types";
import { BASIS_LABEL } from "@/lib/world-basis";

export const Route = createFileRoute("/instrument/$symbol")({
  head: ({ params }) => {
    const s = decodeURIComponent(params.symbol);
    return {
      meta: [
        { title: `${s} · Z Terminal` },
        { name: "description", content: `Chart and AI analysis for ${s}.` },
        { property: "og:title", content: `${s} · Z Terminal` },
      ],
    };
  },
  component: InstrumentPage,
});

function findRow(
  data: { idx: WorldRow[]; fx: WorldRow[]; cmd: WorldRow[]; cry: WorldRow[] } | undefined,
  sym: string,
) {
  if (!data) return null;
  for (const list of [data.idx, data.fx, data.cmd, data.cry]) {
    const hit = list.find((r) => r.sym === sym);
    if (hit) return hit;
  }
  return null;
}

function InstrumentPage() {
  const { symbol } = Route.useParams();
  const sym = decodeURIComponent(symbol);
  const { data } = useWorld();
  const row = findRow(data, sym);
  const up = (row?.c ?? 0) >= 0;

  return (
    <AppShell aiContext={`${row?.n ?? sym} · Market instrument`}>
      <div className="mb-4 flex items-center gap-2 text-[11px] text-muted-foreground">
        <Link to="/world" className="hover:text-foreground">
          World
        </Link>
        <span>/</span>
        <span className="mono text-foreground">{row?.n ?? sym}</span>
      </div>

      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{row?.n ?? sym}</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">{sym}</p>
        </div>
        {row && (
          <div className="flex flex-col items-end gap-1">
            <div className="flex items-baseline gap-3">
              <span className="mono text-2xl font-semibold text-foreground">{fmtNum(row.v)}</span>
              <span className={`mono text-sm font-medium ${up ? "text-up" : "text-down"}`}>
                {row.c != null ? `${up ? "▲" : "▼"} ${fmtPct(row.c)}` : "—"}
              </span>
            </div>
            <span className="mono text-[10px] text-muted-foreground">
              {BASIS_LABEL[row.basis] ?? row.basis}
            </span>
          </div>
        )}
      </div>

      <ChartPanel symbol={sym} />
    </AppShell>
  );
}
