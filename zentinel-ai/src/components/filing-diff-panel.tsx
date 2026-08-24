import { useState } from "react";
import { ExternalLink, GitCompareArrows, TriangleAlert } from "lucide-react";
import { useFilingDiff } from "@/hooks/use-filing-diff";
import { PanelError, PanelLoading } from "@/components/panel-state";
import type { FilingDiffSection } from "@/lib/repositories/types";
import { countsLine, hasSummary, viewStateFor } from "@/lib/filing-diff-view";

/**
 * A6 -- what changed between a company's two most recent filings of the same form.
 *
 * The one thing this panel must never do is render an UNAVAILABLE comparison as an empty one.
 * "Nothing changed between these two 10-Ks" is a finding, and a reassuring one; "we could not
 * fetch the prior filing" is not a finding at all. The server keeps `available` separate from
 * whether any section changed precisely so the two cannot be confused, and the branch below is
 * where that distinction either survives into pixels or is quietly lost.
 *
 * It also loads ON DEMAND. See use-filing-diff.ts: a miss costs two complete filings from
 * EDGAR and a third of the user's hourly allowance.
 */

const FORMS = ["10-K", "10-Q"] as const;

/** Statuses worth a reader's attention, in the order they deserve it. */
const TONE: Record<string, string> = {
  added: "text-emerald-400",
  removed: "text-rose-400",
  changed: "text-amber-400",
  "numbers only": "text-muted-foreground",
  reordered: "text-muted-foreground",
};

function Passage({ text, tone }: { text: string; tone: string }) {
  return <p className={`border-l-2 pl-2 text-[11px] leading-relaxed ${tone}`}>{text}</p>;
}

function Section({ section }: { section: FilingDiffSection }) {
  const [open, setOpen] = useState(false);
  const hasDetail =
    section.added.length > 0 || section.removed.length > 0 || section.edits.length > 0;

  return (
    <div className="border-t border-hairline py-2">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        disabled={!hasDetail}
        className="flex w-full items-baseline justify-between gap-3 text-left disabled:cursor-default"
      >
        <span className="min-w-0">
          <span className="text-[12px] font-medium">{section.key}</span>
          {section.title ? (
            <span className="ml-2 text-[11px] text-muted-foreground">{section.title}</span>
          ) : null}
        </span>
        <span className={`shrink-0 text-[11px] ${TONE[section.status] ?? "text-muted-foreground"}`}>
          {section.status}
        </span>
      </button>
      <p className="mt-0.5 text-[11px] text-muted-foreground">{countsLine(section)}</p>

      {open && hasDetail ? (
        <div className="mt-2 space-y-2">
          {section.edits.map((e, i) => (
            <div key={`e${i}`} className="space-y-1">
              <Passage text={e.before} tone="border-rose-500/40 text-muted-foreground" />
              <Passage text={e.after} tone="border-emerald-500/40 text-foreground" />
            </div>
          ))}
          {section.added.map((t, i) => (
            <Passage key={`a${i}`} text={t} tone="border-emerald-500/40 text-foreground" />
          ))}
          {section.removed.map((t, i) => (
            <Passage key={`r${i}`} text={t} tone="border-rose-500/40 text-muted-foreground" />
          ))}
          {/* Says when the list is shorter than the counts above it, rather than letting a
              capped list read as the complete set of changes. */}
          {section.truncated ? (
            <p className="text-[10px] text-muted-foreground">
              More changes than are shown here — the list is capped.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export function FilingDiffPanel({ symbol }: { symbol: string }) {
  const [form, setForm] = useState<string>("10-K");
  const { data, isFetching, isError, error, refetch } = useFilingDiff(symbol, form);

  const shell = (children: React.ReactNode) => (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <header className="flex items-center justify-between gap-3 border-b border-hairline px-3 py-2">
        <h2 className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wide">
          <GitCompareArrows className="h-3.5 w-3.5" />
          Filing changes
        </h2>
        <div className="flex items-center gap-2">
          {FORMS.map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setForm(f)}
              className={`rounded px-1.5 py-0.5 text-[11px] ${
                form === f ? "bg-surface text-foreground" : "text-muted-foreground"
              }`}
            >
              {f}
            </button>
          ))}
          <button
            type="button"
            onClick={() => refetch()}
            disabled={isFetching}
            className="rounded border border-hairline px-2 py-0.5 text-[11px] disabled:opacity-50"
          >
            {data ? "Refresh" : "Compare"}
          </button>
        </div>
      </header>
      {children}
    </section>
  );

  if (isFetching) return shell(<PanelLoading label={`Comparing ${symbol} ${form} filings…`} />);
  if (isError) return shell(<PanelError error={error} onRetry={() => refetch()} compact />);

  // The available/unchanged decision lives in filing-diff-view.ts so every branch of it can be
  // tested cheaply, one input at a time -- this is the one rule in the feature that must not be
  // left to an untested `if`. filing-diff-panel.test.tsx then checks that the branch chosen here
  // actually reaches the screen.
  const view = viewStateFor(data);

  if (view.kind === "idle") {
    return shell(
      <p className="p-4 text-[11px] text-muted-foreground">
        Compare {symbol}&apos;s two most recent {form} filings, section by section. Loaded on
        request: each comparison fetches both filings from EDGAR.
      </p>,
    );
  }

  // NOT an empty diff. A comparison that could not be made says so, in its own words, and
  // never borrows the shape of "nothing changed".
  if (view.kind === "unavailable") {
    return shell(
      <div className="flex gap-2 p-4">
        <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
        <div className="space-y-1">
          <p className="text-[12px]">No comparison available.</p>
          <p className="text-[11px] text-muted-foreground">{view.reason}</p>
          <p className="text-[11px] text-muted-foreground">
            This is not a finding that the filing is unchanged.
          </p>
          {view.filedDates.length > 0 ? (
            <p className="text-[10px] text-muted-foreground">
              On file: {view.filedDates.join(", ")}
            </p>
          ) : null}
        </div>
      </div>,
    );
  }

  // Past this point `data` is the available shape -- narrowed by the view state above, which
  // TypeScript cannot see through, so this reasserts it rather than re-deriving it.
  //
  // Unreachable today: every remaining view state is derived from an available response. It
  // says something rather than rendering an empty panel because a blank panel asserts "nothing
  // here", which is the silent fourth state rule 3.3 exists to forbid -- and if a later edit to
  // viewStateFor ever made this reachable, a wrong answer is far cheaper to notice than a
  // convincing empty one.
  if (!data || !data.available) {
    return shell(
      <p className="p-4 text-[11px] text-muted-foreground">
        This comparison could not be displayed. Reload the page; if it persists, the response shape
        and this panel have diverged.
      </p>,
    );
  }
  const changed = view.kind === "changes" ? view.changed : [];

  return shell(
    <div className="p-3">
      <p className="text-[11px] text-muted-foreground">
        {data.comparing.old.filed} → {data.comparing.new.filed} · {data.sectionsChanged} of{" "}
        {data.sectionsCompared} sections changed
        <a
          href={data.comparing.new.url}
          target="_blank"
          rel="noreferrer"
          className="ml-2 inline-flex items-center gap-0.5 hover:text-foreground"
        >
          new <ExternalLink className="h-3 w-3" />
        </a>
        <a
          href={data.comparing.old.url}
          target="_blank"
          rel="noreferrer"
          className="ml-2 inline-flex items-center gap-0.5 hover:text-foreground"
        >
          prior <ExternalLink className="h-3 w-3" />
        </a>
      </p>

      {hasSummary(data.summary) ? (
        <div className="mt-3 rounded border border-hairline bg-surface/50 p-2">
          <p className="text-[12px]">{data.summary.headline}</p>
          <ul className="mt-1 space-y-1.5">
            {data.summary.points.map((p, i) => (
              <li key={i} className="text-[11px]">
                <span className="text-muted-foreground">{p.section}</span> — {p.note}
                <p className="mt-0.5 border-l-2 border-hairline pl-2 text-[10px] text-muted-foreground">
                  {p.quote}
                </p>
              </li>
            ))}
          </ul>
          {data.summary.withheld > 0 ? (
            <p className="mt-1 text-[10px] text-muted-foreground">
              {data.summary.withheld} further point{data.summary.withheld === 1 ? "" : "s"} not
              shown.
            </p>
          ) : null}
        </div>
      ) : (
        // Says the narrative layer is absent rather than leaving a gap the reader reads as
        // "there was nothing to say".
        <p className="mt-2 text-[10px] text-muted-foreground">
          No written summary for this comparison — the changes below are the computed diff.
        </p>
      )}

      <div className="mt-2">
        {changed.length === 0 ? (
          <p className="py-3 text-[11px] text-muted-foreground">
            No section changed between these two filings.
          </p>
        ) : (
          changed.map((s) => <Section key={s.key} section={s} />)
        )}
      </div>

      {data.summaryOmitted && data.summaryOmitted.length > 0 ? (
        <p className="mt-2 text-[10px] text-muted-foreground">
          The summary did not look at: {data.summaryOmitted.join(", ")}.
        </p>
      ) : null}
    </div>,
  );
}
