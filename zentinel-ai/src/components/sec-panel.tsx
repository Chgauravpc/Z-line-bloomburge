import { useSec } from "@/hooks/use-sec";
import { fmtCompact, fmtNum } from "@/lib/format";
import { ExternalLink } from "lucide-react";
import type { SecFacts, SecInsiderTx, SecProvenance, SecSource } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";

function money(v: number | null | undefined): string {
  return v == null ? "N/A" : `$${fmtCompact(v)}`;
}

// Same wording as the modelling engine's `_BASIS_LABELS` (server/modeling/templates.py), so a
// figure reads the same in the panel as it does in a workbook cell note.
const BASIS_LABELS: Record<string, string> = {
  quarterly: "quarter to",
  annual: "FY to",
  ltm: "LTM to",
  instant: "as at",
};

/**
 * The period a figure covers, read off the payload's provenance -- never inferred from the field
 * name. Returns null when the server did not state a basis, and the row then makes no claim about
 * its period: "EPS (diluted)" beside "EPS (TTM)" read as a data error precisely because the panel
 * was guessing which was which, and the header said "Revenue (qtr)" over whatever `_latest_flow`
 * happened to return.
 */
function periodHint(src: SecSource | undefined): string | null {
  const label = src?.basis ? BASIS_LABELS[src.basis] : null;
  return label && src?.end ? `${label} ${src.end}` : null;
}

/**
 * What the Type column says about a Form 4 line. The transaction CODE decides.
 *
 * This column used to render `ad === "A" ? "Buy" : "Sell"`, and `ad` is acquired/disposed -- so a
 * share award came out as an insider "Buy" at $0.00, shares withheld to cover tax on a vesting
 * came out as a "Sell" (the most over-read signal on a Form 4), and a row whose code element is
 * missing entirely fell into the else branch and was asserted to be a sale.
 */
function txType(tx: SecInsiderTx): string {
  if (tx.label) return tx.label;
  if (!tx.code) return "—";
  // A code the server does not map: show it, plus the one thing `ad` genuinely does say.
  const dir = tx.ad === "A" ? "acquired" : tx.ad === "D" ? "disposed" : null;
  return dir ? `Code ${tx.code} (${dir})` : `Code ${tx.code}`;
}

/** Green and red are for an actual open-market decision, and nothing else claims to be one. */
function txTone(tx: SecInsiderTx): string {
  if (tx.code === "P") return "text-up";
  if (tx.code === "S") return "text-down";
  return "text-muted-foreground";
}

/**
 * A dash rather than "$0.00" when the code says no consideration passed -- the zero is real, it
 * is in the filing, and it means "not applicable here", which is what read as a data error.
 * A zero on a code that DOES imply a price is left visible: that one is worth looking at.
 */
function txPrice(tx: SecInsiderTx): string {
  if (tx.price == null) return "—";
  if (tx.price === 0 && tx.impliesPrice === false) return "—";
  return fmtNum(tx.price);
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
  const src = facts?.sources ?? {};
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
            {facts?.provenance && (
              <p className="mt-0.5 text-[10px] text-muted-foreground/70">
                {sourcing(facts.provenance)}
              </p>
            )}
          </div>
          {facts ? (
            <div className="space-y-1 text-[12px]">
              <FactRow label="Revenue" hint={periodHint(src.rev)} value={money(facts.rev)} />
              <FactRow
                label="Net Income"
                hint={periodHint(src.netIncome)}
                value={money(facts.netIncome)}
              />
              <FactRow
                label="EPS (diluted)"
                hint={periodHint(src.eps)}
                value={facts.eps != null ? fmtNum(facts.eps, 2) : "N/A"}
              />
              <FactRow
                label={ttmLabel(src.epsTTM)}
                hint={periodHint(src.epsTTM)}
                value={facts.epsTTM != null ? fmtNum(facts.epsTTM, 2) : "N/A"}
              />
              <FactRow
                label="Shares Out."
                hint={periodHint(src.shares)}
                value={facts.shares != null ? fmtCompact(facts.shares) : "N/A"}
              />
              <FactRow
                label="Total Assets"
                hint={periodHint(src.assets)}
                value={money(facts.assets)}
              />
              <FactRow
                label="Total Liabilities"
                hint={periodHint(src.liabilities)}
                value={money(facts.liabilities)}
              />
              <FactRow
                label="Stockholders' Equity"
                hint={periodHint(src.equity)}
                value={money(facts.equity)}
              />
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
                    <td className={`p-1.5 font-medium ${txTone(tx)}`}>{txType(tx)}</td>
                    <td className="mono p-1.5 text-right">
                      {tx.shares != null ? fmtNum(tx.shares, 0) : "—"}
                    </td>
                    <td className="mono p-1.5 text-right">{txPrice(tx)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[10px] text-muted-foreground italic">
            Transaction types are the filer's own Form 4 codes. A dash for price means the code
            implies no consideration — a grant, a gift, or shares withheld to cover tax — not a
            missing figure. Informational only, not investment advice — sourced from public SEC
            filings.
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

/**
 * `EPS (TTM)` is a claim, and it is only true on one of the two paths the server can take: when
 * the filer's quarters do not support a trailing figure it falls back to the latest fiscal year.
 * The label follows the basis rather than the field name, so a fiscal year is never presented as
 * twelve trailing months.
 */
/**
 * "24 of 31 figures read from filings (77%), 7 derived" -- the sourcing line, from counts the
 * server did rather than a claim the panel makes.
 *
 * Deliberately not called a confidence or accuracy score, and it does not say "estimated": a
 * derived figure here is arithmetic over reported ones that names its own inputs, so "estimated"
 * would invent an uncertainty the number does not have. `untraced` is only shown when it is
 * non-zero, because then it is a defect worth seeing rather than a property of the filing.
 */
function sourcing(p: SecProvenance): string {
  const parts = [
    `${p.reported} of ${p.figuresServed} figures read from filings` +
      (p.reportedPct != null ? ` (${p.reportedPct}%)` : ""),
  ];
  if (p.derived > 0) parts.push(`${p.derived} derived`);
  if (p.untraced > 0) parts.push(`${p.untraced} untraced`);
  if (p.restatedFigures.length > 0) parts.push(`restated: ${p.restatedFigures.join(", ")}`);
  return parts.join(" · ");
}

function ttmLabel(src: SecSource | undefined): string {
  if (src?.basis === "ltm") return "EPS (TTM)";
  if (src?.basis === "annual") return "EPS (latest FY)";
  return "EPS";
}

function FactRow({ label, value, hint }: { label: string; value: string; hint?: string | null }) {
  return (
    <div className="flex items-center justify-between border-b border-dashed border-hairline py-1 last:border-0">
      <span className="text-muted-foreground">
        {label}
        {hint && <span className="ml-1.5 text-[10px] text-muted-foreground/60">{hint}</span>}
      </span>
      <span className="mono font-medium text-foreground">{value}</span>
    </div>
  );
}
