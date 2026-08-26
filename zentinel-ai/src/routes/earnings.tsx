import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { useUniverse } from "@/hooks/use-universe";
import { ExternalLink } from "lucide-react";
import { fmtNum } from "@/lib/format";
import { PanelLoading, PanelError } from "@/components/panel-state";
import { SectorFilter, sectorsOf } from "@/components/sector-filter";

export const Route = createFileRoute("/earnings")({
  head: () => ({
    meta: [
      { title: "Earnings Calendar · Z Terminal" },
      { name: "description", content: "Upcoming and recent earnings across the universe." },
    ],
  }),
  component: EarningsPage,
});

type Status = "upcoming" | "beat" | "miss" | "inline" | "reported";

function status(eps: number | null, epsE: number | null, eDatePast: boolean): Status {
  if (!eDatePast) return "upcoming";
  if (eps == null || epsE == null || epsE === 0) return "reported";
  const surprise = (eps - epsE) / Math.abs(epsE);
  if (surprise > 0.02) return "beat";
  if (surprise < -0.02) return "miss";
  return "inline";
}

const STATUS_STYLE: Record<Status, string> = {
  upcoming: "bg-surface-2 text-foreground",
  beat: "bg-up/15 text-up",
  miss: "bg-down/15 text-down",
  inline: "bg-primary/10 text-primary",
  reported: "bg-surface-2 text-muted-foreground",
};

function EarningsPage() {
  const { data, isLoading, isError, error, refetch } = useUniverse();
  const [filter, setFilter] = useState<"all" | "upcoming" | "reported">("all");
  const [sector, setSector] = useState("All");
  const sectors = useMemo(() => sectorsOf(data), [data]);

  const rows = useMemo(() => {
    if (!data) return [];
    return data
      .filter((r) => r.eDate)
      .filter((r) => sector === "All" || r.s === sector)
      .map((r) => ({ ...r, status: status(r.eps, r.epsE, r.eDatePast) }))
      .filter((r) =>
        filter === "all"
          ? true
          : filter === "upcoming"
            ? r.status === "upcoming"
            : r.status !== "upcoming",
      )
      .sort((a, b) => {
        if (a.eDatePast !== b.eDatePast) return a.eDatePast ? 1 : -1;
        return (a.eDate ?? "").localeCompare(b.eDate ?? "") * (a.eDatePast ? -1 : 1);
      });
  }, [data, filter, sector]);

  const beatRate = useMemo(() => {
    const reported = rows.filter(
      (r) => r.status === "beat" || r.status === "miss" || r.status === "inline",
    );
    if (reported.length === 0) return null;
    const beats = reported.filter((r) => r.status === "beat").length;
    return (beats / reported.length) * 100;
  }, [rows]);

  return (
    <AppShell aiContext="Earnings Calendar">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Earnings
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">Earnings calendar</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {rows.length} events{beatRate != null ? ` · beat rate ${fmtNum(beatRate, 0)}%` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SectorFilter value={sector} onChange={setSector} sectors={sectors} />
          <div className="flex items-center gap-1 rounded-md border border-hairline p-0.5 text-[10.5px] font-medium tracking-wider uppercase">
            {(["all", "upcoming", "reported"] as const).map((f) => (
              <button
                key={f}
                onClick={() => setFilter(f)}
                className={`rounded px-2.5 py-1 transition ${filter === f ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground"}`}
              >
                {f}
              </button>
            ))}
          </div>
        </div>
      </div>

      {isLoading && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelLoading label="Loading earnings…" rows={8} />
        </section>
      )}
      {isError && (
        <section className="rounded-lg border border-hairline bg-card">
          <PanelError error={error} onRetry={() => refetch()} />
        </section>
      )}

      {data && (
        <section className="overflow-hidden rounded-lg border border-hairline bg-card">
          <div className="overflow-x-auto">
            <table className="w-full">
              <caption className="sr-only">
                Earnings calendar with reported and estimated EPS
              </caption>
              <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
                <tr className="hairline-b">
                  <th scope="col" className="px-4 py-2 text-left font-medium">
                    Sym
                  </th>
                  <th scope="col" className="px-4 py-2 text-left font-medium">
                    Name
                  </th>
                  <th scope="col" className="px-4 py-2 text-left font-medium">
                    Sector
                  </th>
                  <th scope="col" className="px-4 py-2 text-left font-medium">
                    Date
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    EPS
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Est.
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Status
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Source
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.t} className="hairline-t transition hover:bg-surface">
                    <td className="px-4 py-2">
                      <Link
                        to="/company/$symbol"
                        params={{ symbol: r.t }}
                        className="mono text-[12.5px] font-semibold text-foreground"
                      >
                        {r.t}
                      </Link>
                    </td>
                    <td className="max-w-[220px] truncate px-4 py-2 text-[11.5px] text-muted-foreground">
                      {r.n}
                    </td>
                    <td className="px-4 py-2 text-[11.5px] text-muted-foreground">{r.s}</td>
                    <td className="mono px-4 py-2 text-[11.5px] text-muted-foreground">
                      {r.eDate}
                    </td>
                    <td className="mono px-4 py-2 text-right text-[12px]">
                      {r.eps != null ? fmtNum(r.eps, 2) : "—"}
                    </td>
                    <td className="mono px-4 py-2 text-right text-[12px] text-muted-foreground">
                      {r.epsE != null ? fmtNum(r.epsE, 2) : "—"}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] tracking-wider uppercase ${STATUS_STYLE[r.status]}`}
                      >
                        {r.status}
                      </span>
                    </td>
                    <td className="px-4 py-2 text-right">
                      <a
                        href={`https://finance.yahoo.com/quote/${encodeURIComponent(r.t)}/analysis`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary"
                        title={`EPS estimate vs. reported detail for ${r.t} on Yahoo Finance`}
                      >
                        Yahoo
                        <ExternalLink className="h-2.5 w-2.5" />
                      </a>
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={8}
                      className="px-4 py-8 text-center text-[12px] text-muted-foreground"
                    >
                      No earnings events match.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="hairline-t px-4 py-2 text-[10px] text-muted-foreground">
            EPS and estimates are the reported print and analyst consensus from Yahoo Finance
            (via yfinance) for this earnings date only -- a future date always shows a dash here,
            never a prior quarter's figure. The source link opens each name&apos;s Yahoo Finance
            analysis page for the full estimate history and detail.
          </div>
        </section>
      )}
    </AppShell>
  );
}
