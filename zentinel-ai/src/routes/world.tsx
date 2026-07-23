import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { useWorld } from "@/hooks/use-world";
import { fmtNum, fmtPct } from "@/lib/format";
import type { WorldRow } from "@/lib/repositories/types";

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
  const { data, isLoading, isError } = useWorld();

  return (
    <AppShell aiContext="World Markets">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          World
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">World markets</h1>
        {data?.asOf && (
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">as of {data.asOf}</p>
        )}
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card p-8 text-center text-[12px] text-muted-foreground">
          Loading world markets…
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card p-8 text-center text-[12px] text-destructive">
          Couldn't reach the market data backend.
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

function WorldTable({ title, rows }: { title: string; rows: WorldRow[] }) {
  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b px-4 py-3">
        <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
      </div>
      <table className="w-full">
        <tbody>
          {rows.map((r) => {
            const up = r.c >= 0;
            return (
              <tr key={r.n} className="hairline-t">
                <td className="px-3 py-1.5 text-[11.5px] text-foreground">{r.n}</td>
                <td className="mono px-3 py-1.5 text-right text-[12px] text-foreground">
                  {fmtNum(r.v)}
                </td>
                <td
                  className={`mono px-3 py-1.5 text-right text-[11.5px] ${up ? "text-up" : "text-down"}`}
                >
                  {fmtPct(r.c)}
                </td>
              </tr>
            );
          })}
          {rows.length === 0 && (
            <tr>
              <td className="px-3 py-4 text-center text-[11px] text-muted-foreground">No data.</td>
            </tr>
          )}
        </tbody>
      </table>
    </section>
  );
}
