import type { FilingDiffResponse, FilingDiffSection } from "@/lib/repositories/types";

/**
 * The filing-diff panel's decision, as a pure function.
 *
 * This exists so the rule the whole feature rests on is TESTED rather than trusted to a JSX
 * branch: an unavailable comparison must never be rendered as an empty one. "Nothing changed
 * between these two 10-Ks" is a finding, and a reassuring one. "We could not fetch the prior
 * filing" is not a finding at all. Collapsing them makes every outage look like good news, and
 * that mistake is one `if` away at all times.
 *
 * Vitest runs in a node environment here with no component-testing library, so a rendered
 * assertion is not available. Pulling the decision out of the component is what makes it
 * checkable with what the project actually has.
 */

export type FilingDiffView =
  /** Nothing asked for yet -- the panel loads on demand. */
  | { kind: "idle" }
  /** A comparison could NOT be made. Never to be shown as an absence of changes. */
  | { kind: "unavailable"; reason: string; filedDates: string[] }
  /** A real comparison in which nothing changed. This one IS a finding. */
  | { kind: "no-changes"; oldFiled: string; newFiled: string }
  | {
      kind: "changes";
      oldFiled: string;
      newFiled: string;
      changed: FilingDiffSection[];
      sectionsCompared: number;
      sectionsChanged: number;
    };

const INERT = new Set(["unchanged", "reordered"]);

export function viewStateFor(data: FilingDiffResponse | undefined): FilingDiffView {
  if (!data) return { kind: "idle" };

  if (!data.available) {
    return {
      kind: "unavailable",
      reason: data.reason,
      filedDates: data.filingsFound.map((f) => f.filed),
    };
  }

  const changed = data.sections.filter((s) => !INERT.has(s.status));
  if (changed.length === 0) {
    return {
      kind: "no-changes",
      oldFiled: data.comparing.old.filed,
      newFiled: data.comparing.new.filed,
    };
  }
  return {
    kind: "changes",
    oldFiled: data.comparing.old.filed,
    newFiled: data.comparing.new.filed,
    changed,
    sectionsCompared: data.sectionsCompared,
    sectionsChanged: data.sectionsChanged,
  };
}

/**
 * "+3 added · 1 reworded · 12 numbers only".
 *
 * Moved and numbers-only are named rather than folded into the others: a reordered risk-factor
 * list is not a rewritten one, and a fiscal year rolling forward is not a revision. Reporting
 * them together would overstate what the filer actually did.
 */
export function countsLine(section: FilingDiffSection): string {
  const c = section.counts;
  const parts: string[] = [];
  if (c.added) parts.push(`+${c.added} added`);
  if (c.removed) parts.push(`−${c.removed} removed`);
  if (c.edited) parts.push(`${c.edited} reworded`);
  if (c.moved) parts.push(`${c.moved} moved`);
  if (c.numbersOnly) parts.push(`${c.numbersOnly} numbers only`);
  if (parts.length === 0) return "no sentence-level changes";
  return parts.join(" · ");
}
