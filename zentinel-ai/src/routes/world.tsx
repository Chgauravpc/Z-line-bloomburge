import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { useWorld } from "@/hooks/use-world";
import { fmtNum, fmtPct } from "@/lib/format";
import type { WorldRow } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";
import { BASIS_LABEL } from "@/lib/world-basis";

export const Route = createFileRoute("/world")({
  head: () => ({
    meta: [
      { title: "World Markets · Z Terminal" },
      { name: "description", content: "Global indices, FX, commodities, and crypto." },
    ],
  }),
  component: WorldPage,
});

function WorldPage() {
  const { data, isLoading, isError, error, refetch } = useWorld();
  const total = data ? data.idx.length + data.fx.length + data.cmd.length + data.cry.length : 0;

  return (
    <AppShell aiContext="World Markets">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            World
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">World markets</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {total} instruments · indices, FX, commodities &amp; crypto · click a row for chart
            &amp; AI analysis
          </p>
        </div>
        {data?.asOf && (
          <p className="mono text-[11.5px] text-muted-foreground">as of {data.asOf}</p>
        )}
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelLoading label="Loading world markets…" />
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelError error={error} onRetry={() => refetch()} />
        </section>
      )}

      {data && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          <WorldTable title="Indices" rows={data.idx} />
          <WorldTable title="FX" rows={data.fx} />
          <WorldTable title="Commodities" rows={data.cmd} />
          <WorldTable title="Crypto" rows={data.cry} />
        </div>
      )}
    </AppShell>
  );
}

// Indices sit in the thousands while some crypto/FX trade well under a dollar. A flat two
// decimals renders those small names as "0.00", so widen the precision as the value shrinks.
function fmtWorldVal(v: number): string {
  const abs = Math.abs(v);
  if (abs !== 0 && abs < 1) return fmtNum(v, 4);
  return fmtNum(v, 2);
}

function WorldTable({ title, rows }: { title: string; rows: WorldRow[] }) {
  const navigate = useNavigate();
  const gainers = rows.filter((r) => (r.c ?? 0) >= 0).length;
  const basis = rows[0]?.basis;

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b flex items-center justify-between px-4 py-3">
        <div>
          <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
          {basis && (
            <p className="mono text-[10px] text-muted-foreground">
              {BASIS_LABEL[basis] ?? basis}
            </p>
          )}
        </div>
        <span className="mono text-[10px] text-muted-foreground">
          <span className="text-up">{gainers}↑</span>{" "}
          <span className="text-down">{rows.length - gainers}↓</span>
        </span>
      </div>
      <div className="max-h-[420px] overflow-auto">
        <table className="w-full">
          <tbody>
            {rows.map((r) => {
              const up = (r.c ?? 0) >= 0;
              return (
                <tr
                  key={r.sym}
                  onClick={() => navigate({ to: "/instrument/$symbol", params: { symbol: r.sym } })}
                  className="hairline-t cursor-pointer transition hover:bg-surface"
                >
                  <td className="px-3 py-1.5 text-[11.5px] text-foreground">{r.n}</td>
                  <td className="mono px-3 py-1.5 text-right text-[12px] text-foreground">
                    {fmtWorldVal(r.v)}
                  </td>
                  <td
                    className={`mono px-3 py-1.5 text-right text-[11.5px] ${up ? "text-up" : "text-down"}`}
                  >
                    {r.c != null ? fmtPct(r.c) : "—"}
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td className="px-3 py-4 text-center text-[11px] text-muted-foreground">
                  No data.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
