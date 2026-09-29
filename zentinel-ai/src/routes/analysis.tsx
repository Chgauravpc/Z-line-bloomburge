import { createFileRoute } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { Send, Sparkles, ShieldAlert } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Markdown } from "@/components/markdown";
import { PanelEmpty, PanelError, PanelLoading } from "@/components/panel-state";
import { useUniverse } from "@/hooks/use-universe";
import { useAnalysis, useAnalysisAsk } from "@/hooks/use-analysis";
import { fmtNum, fmtPct, fmtUSD } from "@/lib/format";
import type {
  AnalysisReport,
  AnalysisScore,
  AnalysisTurn,
  RiskFactor,
  ScoreCategory,
} from "@/lib/repositories/types";

export const Route = createFileRoute("/analysis")({
  head: () => ({
    meta: [
      { title: "Stock Analyser · Z Terminal" },
      {
        name: "description",
        content:
          "Risk factors, quantitative risk measures, fundamentals, and bear/base/bull return scenarios for a single stock, with a grounded Q&A.",
      },
      { property: "og:title", content: "Stock Analyser · Z Terminal" },
      {
        property: "og:description",
        content:
          "Organizes public financial, market and filing data into a single risk/return report.",
      },
    ],
  }),
  component: AnalyserPage,
});

const HORIZONS = [
  { label: "3 Months", months: 3 },
  { label: "6 Months", months: 6 },
  { label: "1 Year", months: 12 },
  { label: "3 Years", months: 36 },
] as const;

const DISCLAIMER =
  "This report organizes public financial, market, and filing data into a summary. It does not predict what will happen, does not recommend buying or selling this or any security, and is not personalized investment advice. Estimates are illustrative, based on historical data, and are not a guarantee of future performance. Nothing here has been approved or endorsed by the SEC.";

type Submission = { ticker: string; capital: number; horizonMonths: number };

function AnalyserPage() {
  const { data: universe } = useUniverse();

  const [tickerInput, setTickerInput] = useState("");
  const [capitalInput, setCapitalInput] = useState("10000");
  const [horizonMonths, setHorizonMonths] = useState<number>(12);
  const [submitted, setSubmitted] = useState<Submission | null>(null);

  const capitalNum = Number(capitalInput);
  const canGenerate = tickerInput.trim().length > 0 && capitalNum > 0;

  const analysis = useAnalysis(
    submitted?.ticker ?? "",
    submitted?.capital ?? 0,
    submitted?.horizonMonths ?? 0,
  );

  const generate = () => {
    if (!canGenerate) return;
    setSubmitted({ ticker: tickerInput.trim().toUpperCase(), capital: capitalNum, horizonMonths });
  };

  return (
    <AppShell aiContext="Stock Analyser">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          Stock Analyser
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Risk &amp; return report</h1>
        <p className="mono mt-1 text-[11.5px] text-muted-foreground">
          Pick a company, your capital, and a horizon &mdash; get risk factors, quantitative risk
          measures, fundamentals, and bear/base/bull scenarios, organized from public data.
        </p>
      </div>

      <Disclaimer />

      <section className="mb-5 flex flex-wrap items-end gap-3 rounded-lg border border-hairline bg-card p-4">
        <Field label="Ticker">
          <input
            list="analyser-tickers"
            value={tickerInput}
            onChange={(e) => setTickerInput(e.target.value.toUpperCase())}
            placeholder="AAPL"
            className="mono h-9 w-28 rounded-md border border-hairline bg-background px-3 text-[13px] outline-none focus:border-primary"
          />
          <datalist id="analyser-tickers">
            {/* No slice -- this cap used to be a no-op (1,600 > the old 1,549-ticker
                universe) until the universe grew past it, which silently dropped ~3,900
                tickers from the autocomplete with no visible sign anything was missing.
                A native <datalist> handles the full universe fine; it's browser-native
                autocomplete, not a rendered table. */}
            {(universe ?? []).map((r) => (
              <option key={r.t} value={r.t}>
                {r.n}
              </option>
            ))}
          </datalist>
        </Field>

        <Field label="Capital ($)">
          <input
            type="number"
            min={0}
            step={100}
            value={capitalInput}
            onChange={(e) => setCapitalInput(e.target.value)}
            className="mono h-9 w-32 rounded-md border border-hairline bg-background px-3 text-[13px] outline-none focus:border-primary"
          />
        </Field>

        <Field label="Horizon">
          <select
            value={horizonMonths}
            onChange={(e) => setHorizonMonths(Number(e.target.value))}
            className="h-9 rounded-md border border-hairline bg-background px-3 text-[13px] outline-none focus:border-primary"
          >
            {HORIZONS.map((h) => (
              <option key={h.months} value={h.months}>
                {h.label}
              </option>
            ))}
          </select>
        </Field>

        <button
          onClick={generate}
          disabled={!canGenerate || analysis.isFetching}
          className="h-9 rounded-md bg-primary px-4 text-[12px] font-semibold text-primary-foreground disabled:opacity-50"
        >
          {analysis.isFetching ? "Generating…" : "Generate report"}
        </button>
      </section>

      {!submitted && (
        <PanelEmpty
          message="No report generated yet."
          hint="Enter a ticker and capital above, then Generate report."
        />
      )}

      {submitted && analysis.isLoading && (
        <PanelLoading label={`Assembling ${submitted.ticker}'s report…`} />
      )}

      {submitted && analysis.isError && (
        <PanelError error={analysis.error} onRetry={() => analysis.refetch()} />
      )}

      {submitted && analysis.data && <Report report={analysis.data} submitted={submitted} />}
    </AppShell>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </span>
      {children}
    </div>
  );
}

function Disclaimer() {
  return (
    <div className="mb-5 flex items-start gap-2 rounded-lg border border-hairline bg-card p-3 text-[11px] leading-relaxed text-muted-foreground">
      <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
      <p>{DISCLAIMER}</p>
    </div>
  );
}

const SCORE_STYLE: Record<ScoreCategory, string> = {
  strong_positive: "border-up/40 bg-up/10 text-up",
  moderate_positive: "border-up/25 bg-up/5 text-up",
  neutral: "border-hairline bg-surface text-muted-foreground",
  moderate_negative: "border-down/25 bg-down/5 text-down",
  strong_negative: "border-down/40 bg-down/10 text-down",
};

function ScoreBadge({ score }: { score: AnalysisScore }) {
  return (
    <div className={`rounded-lg border p-3 ${SCORE_STYLE[score.category]}`}>
      <div className="text-[10px] font-semibold tracking-wider uppercase opacity-80">
        {score.label}
      </div>
      <div className="mono mt-1 text-xl font-semibold">
        {score.value != null ? fmtNum(score.value, 1) : "—"}
      </div>
      {score.rationale && <p className="mt-1 text-[11px] opacity-80">{score.rationale}</p>}
    </div>
  );
}

const SEVERITY_STYLE: Record<RiskFactor["severity"], string> = {
  high: "text-down",
  moderate: "text-primary",
  low: "text-muted-foreground",
};

function Report({ report, submitted }: { report: AnalysisReport; submitted: Submission }) {
  return (
    <div className="flex flex-col gap-4">
      <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {report.scores.map((s) => (
          <ScoreBadge key={s.key} score={s} />
        ))}
      </section>

      {report.narrative && (
        <section className="rounded-lg border border-hairline bg-card p-4">
          <SectionTitle>Summary</SectionTitle>
          <Markdown>{report.narrative}</Markdown>
        </section>
      )}

      <section className="rounded-lg border border-hairline bg-card p-4">
        <SectionTitle>Company Risk Summary</SectionTitle>
        {report.riskFactors.length === 0 ? (
          <p className="text-[12px] text-muted-foreground">No flagged risk factors returned.</p>
        ) : (
          <div className="divide-y divide-dashed divide-[color:var(--color-hairline)]">
            {report.riskFactors.map((f) => (
              <div key={f.id} className="py-2.5 first:pt-0 last:pb-0">
                <div className="flex items-center gap-2">
                  <span
                    className={`text-[10px] font-semibold tracking-wider uppercase ${SEVERITY_STYLE[f.severity]}`}
                  >
                    {f.severity}
                  </span>
                  <span className="text-[12.5px] font-semibold text-foreground">{f.label}</span>
                  <span className="text-[10px] text-muted-foreground">· {f.source}</span>
                </div>
                <div className="mt-1 text-[12px] text-muted-foreground">
                  <Markdown>{f.explanation}</Markdown>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-hairline bg-card p-4">
          <SectionTitle>Quantitative Risk Measures</SectionTitle>
          <MetricList
            rows={report.quantRisk.map((m) => ({ label: m.label, value: m.value, unit: m.unit }))}
          />
        </section>

        <section className="rounded-lg border border-hairline bg-card p-4">
          <SectionTitle>Fundamentals (Ratios)</SectionTitle>
          <MetricList
            rows={report.ratios.map((m) => ({ label: m.label, value: m.value, unit: m.unit }))}
          />
        </section>
      </div>

      <section className="rounded-lg border border-hairline bg-card p-4">
        <SectionTitle>
          Return Scenarios &mdash; {fmtUSD(submitted.capital, 0)} over{" "}
          {HORIZONS.find((h) => h.months === submitted.horizonMonths)?.label ??
            `${submitted.horizonMonths}mo`}
        </SectionTitle>
        <p className="mb-2 text-[10.5px] text-muted-foreground italic">{report.methodology}</p>
        <div className="overflow-x-auto">
          <table className="w-full text-[12px]">
            <caption className="sr-only">Analysis report figures</caption>
            <thead className="text-muted-foreground">
              <tr className="hairline-b">
                <th scope="col" className="p-1.5 text-left font-medium">
                  Case
                </th>
                <th scope="col" className="p-1.5 text-right font-medium">
                  Est. Return
                </th>
                <th scope="col" className="p-1.5 text-right font-medium">
                  Est. Value
                </th>
                <th scope="col" className="p-1.5 text-right font-medium">
                  Gain / Loss
                </th>
              </tr>
            </thead>
            <tbody className="mono">
              {report.scenarios.map((row) => {
                const up = (row.gainLoss ?? 0) >= 0;
                return (
                  <tr key={row.case} className="hairline-t">
                    <td className="p-1.5 text-left font-sans font-semibold text-foreground capitalize">
                      {row.case}
                    </td>
                    <td className={`p-1.5 text-right ${up ? "text-up" : "text-down"}`}>
                      {row.estReturnPct != null ? fmtPct(row.estReturnPct) : "—"}
                    </td>
                    <td className="p-1.5 text-right text-foreground">
                      {row.estValue != null ? fmtUSD(row.estValue, 0) : "—"}
                    </td>
                    <td
                      className={`p-1.5 text-right font-semibold ${up ? "text-up" : "text-down"}`}
                    >
                      {row.gainLoss != null
                        ? `${row.gainLoss >= 0 ? "+" : ""}${fmtUSD(row.gainLoss, 0)}`
                        : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-lg border border-hairline bg-card p-4">
        <SectionTitle>Current Factors (News)</SectionTitle>
        {report.newsFactors.length === 0 ? (
          <p className="text-[12px] text-muted-foreground">No related news found.</p>
        ) : (
          <ul className="space-y-1.5 text-[11.5px]">
            {report.newsFactors.map((n) => (
              <li
                key={n.id}
                className="flex items-start gap-2 border-b border-dashed border-hairline pb-1.5 last:border-0"
              >
                <span
                  className={`mt-0.5 shrink-0 text-[10px] font-semibold uppercase tracking-wider ${
                    n.tone === "supporting"
                      ? "text-up"
                      : n.tone === "weakening"
                        ? "text-down"
                        : "text-muted-foreground"
                  }`}
                >
                  {n.tone}
                </span>
                {n.link ? (
                  <a
                    href={n.link}
                    target="_blank"
                    rel="noreferrer"
                    className="text-foreground hover:text-primary"
                  >
                    {n.title}
                  </a>
                ) : (
                  <span className="text-foreground">{n.title}</span>
                )}
                <span className="ml-auto shrink-0 text-muted-foreground">{n.source}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <AskBox submitted={submitted} />

      <p className="text-[10px] text-muted-foreground">
        Report as of {report.asOf ?? "—"}. {report.disclaimer}
      </p>
    </div>
  );
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <div className="mb-3 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
      {children}
    </div>
  );
}

function MetricList({
  rows,
}: {
  rows: { label: string; value: number | null; unit: string | null }[];
}) {
  if (rows.length === 0) {
    return <p className="text-[12px] text-muted-foreground">Not available for this company.</p>;
  }
  return (
    <div className="space-y-1 text-[12px]">
      {rows.map((r) => (
        <div
          key={r.label}
          className="flex items-center justify-between border-b border-dashed border-hairline py-1 last:border-0"
        >
          <span className="text-muted-foreground">{r.label}</span>
          <span className="mono font-medium text-foreground">
            {r.value != null ? `${fmtNum(r.value, 2)}${r.unit ?? ""}` : "—"}
          </span>
        </div>
      ))}
    </div>
  );
}

function AskBox({ submitted }: { submitted: Submission }) {
  const [turns, setTurns] = useState<AnalysisTurn[]>([]);
  const [input, setInput] = useState("");
  const ask = useAnalysisAsk();

  const send = () => {
    const question = input.trim();
    if (!question || ask.isPending) return;
    const history = turns.slice(-20);
    setTurns((t) => [...t, { role: "user", content: question }]);
    setInput("");
    ask.mutate(
      {
        ticker: submitted.ticker,
        capital: submitted.capital,
        horizonMonths: submitted.horizonMonths,
        question,
        history,
      },
      {
        onSuccess: (res) => setTurns((t) => [...t, { role: "assistant", content: res.answer }]),
        onError: (err) =>
          setTurns((t) => [
            ...t,
            {
              role: "assistant",
              content: `ANALYSER ERROR: ${err instanceof Error ? err.message : "request failed"}`,
            },
          ]),
      },
    );
  };

  return (
    <section className="rounded-lg border border-hairline bg-card p-4">
      <SectionTitle>Ask about this report</SectionTitle>
      {turns.length > 0 && (
        <div className="mb-3 flex flex-col gap-3">
          {turns.map((t, i) =>
            t.role === "user" ? (
              <div
                key={i}
                className="max-w-[85%] self-end rounded-lg bg-primary px-3 py-2 text-[13px] text-primary-foreground"
              >
                {t.content}
              </div>
            ) : (
              <div key={i} className="max-w-[92%] space-y-1.5">
                <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-primary uppercase">
                  <Sparkles className="h-3 w-3" /> Analyser
                </div>
                <div className="rounded-lg border border-hairline bg-background px-3 py-2 text-[13px] leading-relaxed">
                  <Markdown>{t.content}</Markdown>
                </div>
              </div>
            ),
          )}
        </div>
      )}
      <div className="flex items-end gap-2 rounded-lg border border-border bg-background px-3 py-2">
        <textarea
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
          placeholder={`Ask about ${submitted.ticker}'s risk, scores, or scenarios…`}
          className="flex-1 resize-none bg-transparent text-[13px] outline-none placeholder:text-muted-foreground/70"
        />
        <button
          onClick={send}
          disabled={ask.isPending}
          className="mb-0.5 rounded-md bg-primary p-1.5 text-primary-foreground disabled:opacity-50"
          aria-label="Send"
        >
          <Send className="h-3.5 w-3.5" />
        </button>
      </div>
      {ask.isPending && (
        <div className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Sparkles className="h-3 w-3 animate-pulse text-primary" /> thinking…
        </div>
      )}
    </section>
  );
}
