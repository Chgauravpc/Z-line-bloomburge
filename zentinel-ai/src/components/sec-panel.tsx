import { useSec } from "@/hooks/use-sec";
import { fmtCompact, fmtNum } from "@/lib/format";
import { ExternalLink } from "lucide-react";
import type { SecFacts, SecSourcing } from "@/lib/repositories/types";
import { txPrice, txTitle, txTone, txType } from "@/lib/form4";
import { epsLabel, epsTtmLabel, factTitle, netIncomeLabel, revenueLabel } from "@/lib/sec-labels";
import { PanelLoading, PanelError } from "@/components/panel-state";

function money(v: number | null | undefined): string {
  return v == null ? "N/A" : `$${fmtCompact(v)}`;
}

/**
 * "34 of 37 figures read from filings (91.9%) · 3 derived" -- from counts the server did, not a
 * claim the panel makes.
 *
 * Every row already carries its own provenance in a tooltip; this is the one-line version, so a
 * reader can see how much of the block is as-filed without opening every row. Deliberately not
 * called a confidence or accuracy score, and it does not say "estimated": a derived figure here is
 * arithmetic over reported ones that names its inputs. `untraced` shows only when it is non-zero,
 * because then it is a defect worth seeing rather than a property of the filing.
 */
function sourcingLine(s: SecSourcing): string {
  const parts = [
    `${s.reported} of ${s.figuresServed} figures read from filings` +
      (s.reportedPct != null ? ` (${s.reportedPct}%)` : ""),
  ];
  if (s.derived > 0) parts.push(`${s.derived} derived`);
  if (s.untraced > 0) parts.push(`${s.untraced} untraced`);
  if (s.restatedFigures.length > 0) parts.push(`restated: ${s.restatedFigures.join(", ")}`);
  return parts.join(" · ");
}

export function SecPanel({ symbol }: { symbol: string }) {
  const { data, isLoading, isError, error, refetch } = useSec(symbol);

  if (isLoading) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel">
        <PanelLoading label="Loading SEC filings…" />
      </section>
    );
  }
  if (isError) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel">
        <PanelError error={error} onRetry={() => refetch()} compact />
      </section>
    );
  }
  if (!data) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel p-6 text-center text-[12px] text-muted-foreground">
        No SEC data on file for {symbol}.
      </section>
    );
  }

  const facts = "rev" in data.facts ? (data.facts as SecFacts) : null;
  const hasSegments = "rows" in data.segments && data.segments.rows.length > 0;

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <div className="hairline-b px-4 py-3">
        <h2 className="text-[13px] font-semibold text-foreground">SEC (As-Filed)</h2>
        {data.meta?.name && (
          <p className="mt-0.5 text-[10.5px] text-muted-foreground">
            {data.meta.name}
            {data.meta.sicDescription ? ` · ${data.meta.sicDescription}` : ""}
            {data.meta.fiscalYearEnd ? ` · FY end ${data.meta.fiscalYearEnd}` : ""}
          </p>
        )}
      </div>

      <div className="grid grid-cols-1 gap-0 md:grid-cols-2">
        <div className="hairline-r p-4">
          <div className="mb-2">
            <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
              Financials {facts?.asOf ? `· as of ${facts.asOf}` : ""}
            </div>
            {facts?.sourcing && (
              <p className="mt-0.5 text-[10px] text-muted-foreground/70">
                {sourcingLine(facts.sourcing)}
              </p>
            )}
          </div>
          {facts ? (
            <div className="space-y-1 text-[12px]">
              <FactRow
                label={revenueLabel(facts)}
                value={money(facts.rev)}
                title={factTitle(facts, "rev")}
              />
              <FactRow
                label={netIncomeLabel(facts)}
                value={money(facts.netIncome)}
                title={factTitle(facts, "netIncome")}
              />
              <FactRow
                label={epsLabel(facts)}
                value={facts.eps != null ? fmtNum(facts.eps, 2) : "N/A"}
                title={factTitle(facts, "eps")}
              />
              <FactRow
                label={epsTtmLabel(facts)}
                value={facts.epsTTM != null ? fmtNum(facts.epsTTM, 2) : "N/A"}
                title={factTitle(facts, "epsTTM")}
              />
              <FactRow
                label="Shares Out."
                value={facts.shares != null ? fmtCompact(facts.shares) : "N/A"}
              />
              <FactRow label="Total Assets" value={money(facts.assets)} />
              <FactRow label="Total Liabilities" value={money(facts.liabilities)} />
              <FactRow label="Stockholders' Equity" value={money(facts.equity)} />
            </div>
          ) : (
            <p className="text-[11.5px] text-muted-foreground">
              No as-filed financials found for this company.
            </p>
          )}
        </div>

        <div className="p-4">
          <div className="mb-2 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
            Recent Filings
          </div>
          {data.filings.length > 0 ? (
            <ul className="space-y-1.5 text-[11.5px]">
              {data.filings.slice(0, 8).map((f) => (
                <li
                  key={f.accn}
                  className="flex items-center justify-between gap-2 border-b border-dashed border-hairline pb-1 last:border-0"
                >
                  <span className="mono font-semibold text-foreground">{f.form}</span>
                  <span className="text-muted-foreground">{f.filingDate}</span>
                  <a
                    href={f.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-primary hover:underline"
                  >
                    view <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[11.5px] text-muted-foreground">No recent filings found.</p>
          )}
        </div>
      </div>

      {hasSegments && "rows" in data.segments && (
        <div className="hairline-t p-4">
          <div className="mb-2 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
            Segment Revenue {data.segments.form ? `· ${data.segments.form}` : ""}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[11.5px]">
              <caption className="sr-only">Segment revenue by reporting period</caption>
              <thead className="text-muted-foreground">
                <tr className="hairline-b">
                  <th scope="col" className="p-1.5 text-left font-medium">
                    Segment
                  </th>
                  {data.segments.periods.map((p) => (
                    <th scope="col" key={p} className="p-1.5 text-right font-medium">
                      {p}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="mono">
                {data.segments.rows.map((r) => (
                  <tr key={r.segment} className="hairline-t">
                    <td className="p-1.5 text-left font-sans text-foreground">{r.segment}</td>
                    {r.values.map((v, i) => (
                      <td key={i} className="p-1.5 text-right text-muted-foreground">
                        {v != null ? money(v) : "—"}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {data.insider.length > 0 && (
        <div className="hairline-t p-4">
          <div className="mb-2 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
            Insider Activity (Form 4)
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[11.5px]">
              <caption className="sr-only">Recent insider transactions reported on Form 4</caption>
              <thead className="text-muted-foreground">
                <tr className="hairline-b">
                  <th scope="col" className="p-1.5 text-left font-medium">
                    Owner
                  </th>
                  <th scope="col" className="p-1.5 text-left font-medium">
                    Date
                  </th>
                  <th scope="col" className="p-1.5 text-left font-medium">
                    Type
                  </th>
                  <th scope="col" className="p-1.5 text-right font-medium">
                    Shares
                  </th>
                  <th scope="col" className="p-1.5 text-right font-medium">
                    Price
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.insider.slice(0, 10).map((tx, i) => (
                  <tr key={i} className="hairline-t">
                    <td className="p-1.5 text-foreground">{tx.owner}</td>
                    <td className="mono p-1.5 text-muted-foreground">{tx.date}</td>
                    <td className={`mono p-1.5 font-semibold ${txTone(tx)}`}>
                      <span title={txTitle(tx)}>{txType(tx)}</span>
                    </td>
                    <td className="mono p-1.5 text-right">
                      {tx.shares != null ? fmtNum(tx.shares, 0) : "—"}
                    </td>
                    <td className="mono p-1.5 text-right">{txPrice(tx, (n) => fmtNum(n))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[10px] text-muted-foreground italic">
            Informational only, not investment advice — sourced from public SEC filings.
          </p>
        </div>
      )}

      {data.exhibit21.length > 0 && (
        <div className="hairline-t p-4">
          <div className="mb-2 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
            Subsidiaries (10-K EX-21)
          </div>
          <div className="columns-1 gap-4 text-[11px] text-muted-foreground sm:columns-2 md:columns-3">
            {data.exhibit21.map((s, i) => (
              <div key={i} className="break-inside-avoid py-0.5">
                {s.name} <span className="text-muted-foreground/60">— {s.jurisdiction}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

function FactRow({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="flex items-center justify-between border-b border-dashed border-hairline py-1 last:border-0">
      <span className="text-muted-foreground" title={title}>
        {label}
      </span>
      <span className="mono font-medium text-foreground">{value}</span>
    </div>
  );
}
