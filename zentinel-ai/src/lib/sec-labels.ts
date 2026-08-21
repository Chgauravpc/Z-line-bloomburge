import type { SecFacts, SecProvenance } from "@/lib/repositories/types";

/**
 * Period and basis labels for the SEC panel's as-filed figures, derived from provenance rather
 * than hardcoded (A1 / I5).
 *
 * Every label here used to be a constant string asserting something the payload had never been
 * asked about:
 *
 *   "Revenue (qtr)"   -- `rev` comes from _latest_flow, whose second arm accepts any duration.
 *                        A filer that tags no quarters (a 20-F filer) puts a 365-day figure under
 *                        that "(qtr)".
 *   "EPS (diluted)"   -- the server prefers EarningsPerShareDiluted and FALLS BACK to
 *                        EarningsPerShareBasic. For a Basic-only filer the label names a tag the
 *                        filing does not contain.
 *   "EPS (TTM)"       -- epsTTM falls back to the latest FISCAL YEAR when the filer's quarters
 *                        cannot support a trailing figure. That is a year under a label promising
 *                        twelve trailing months.
 *
 * The rule throughout: a qualifier is shown only when the payload states it. An unknown basis
 * produces a bare label -- "Revenue" -- because a missing qualifier is a question the reader can
 * ask, while a wrong one is a claim they will repeat. That mirrors the server, which since the
 * flow-basis fix omits `basis` entirely for a duration it cannot name.
 */

const PERIOD: Record<string, string> = {
  quarterly: "qtr",
  annual: "FY",
  ltm: "TTM",
  instant: "as at",
};

/** The period a figure covers, or "" when the payload does not say. Never guesses. */
export function periodOf(prov: SecProvenance | undefined): string {
  const basis = prov?.basis;
  return basis ? (PERIOD[basis] ?? basis) : "";
}

function qualified(base: string, ...parts: (string | undefined)[]): string {
  const kept = parts.filter((p): p is string => Boolean(p));
  return kept.length ? `${base} (${kept.join(", ")})` : base;
}

function sourceOf(facts: SecFacts | undefined, key: string): SecProvenance | undefined {
  return facts?.sources?.[key];
}

export function revenueLabel(facts: SecFacts | undefined): string {
  return qualified("Revenue", periodOf(sourceOf(facts, "rev")));
}

export function netIncomeLabel(facts: SecFacts | undefined): string {
  return qualified("Net Income", periodOf(sourceOf(facts, "netIncome")));
}

/**
 * Both halves come from the payload: which tag was actually read, and which period it covers.
 * `_tag_for` resolves the tag that produced the point rather than a representative one, so this
 * is the filing's own answer, not an assumption about what a filer usually tags.
 */
export function epsLabel(facts: SecFacts | undefined): string {
  const prov = sourceOf(facts, "eps");
  const tag = prov?.tag;
  const flavour =
    tag === "EarningsPerShareDiluted"
      ? "diluted"
      : tag === "EarningsPerShareBasic"
        ? "basic"
        : undefined;
  return qualified("EPS", flavour, periodOf(prov));
}

/**
 * The one label that must never be wrong in the quiet direction.
 *
 * `basis: "ltm"` is four contiguous quarters and earns the letters TTM. `basis: "annual"` is the
 * fallback -- a single fiscal year -- and saying TTM over it is the defect A1 was written to
 * remove. With no basis at all, the figure is shown under a bare "EPS" rather than a guess.
 */
export function epsTtmLabel(facts: SecFacts | undefined): string {
  return qualified("EPS", periodOf(sourceOf(facts, "epsTTM")));
}

/** Hover text: the filing line behind a figure, when the payload carries one. */
export function provenanceTitle(prov: SecProvenance | undefined): string | undefined {
  if (!prov) return undefined;
  if (prov.derived) return `Derived: ${prov.derived}`;
  const bits = [prov.tag, prov.form, prov.end ? `ended ${prov.end}` : undefined].filter(Boolean);
  return bits.length ? bits.join(" · ") : undefined;
}

export function factTitle(facts: SecFacts | undefined, key: string): string | undefined {
  return provenanceTitle(sourceOf(facts, key));
}
