import { describe, expect, it } from "vitest";
import { countsLine, hasSummary, viewStateFor } from "./filing-diff-view";
import type {
  FilingDiffAvailable,
  FilingDiffSection,
  FilingDiffUnavailable,
} from "./repositories/types";

function section(overrides: Partial<FilingDiffSection> = {}): FilingDiffSection {
  return {
    key: "Part I Item 1A",
    title: "Risk Factors",
    status: "changed",
    counts: {
      added: 0,
      removed: 0,
      edited: 0,
      moved: 0,
      numbersOnly: 0,
      sentencesNow: 10,
      sentencesBefore: 10,
    },
    added: [],
    removed: [],
    edits: [],
    truncated: false,
    pairingSkipped: false,
    ...overrides,
  };
}

function available(sections: FilingDiffSection[]): FilingDiffAvailable {
  return {
    ticker: "AAPL",
    form: "10-K",
    available: true,
    comparing: {
      new: { filed: "2025-10-31", accession: "a", url: "http://x" },
      old: { filed: "2024-11-01", accession: "b", url: "http://y" },
    },
    sectionsCompared: sections.length,
    sectionsChanged: sections.filter((s) => s.status !== "unchanged" && s.status !== "reordered")
      .length,
    sections,
    summary: null,
  };
}

const unavailable: FilingDiffUnavailable = {
  ticker: "XOM",
  form: "10-K",
  available: false,
  reason: "XOM has 0 10-K on file through EDGAR; a comparison needs two.",
  filingsFound: [],
  sections: [],
  summary: null,
};

describe("viewStateFor", () => {
  it("shows nothing before a comparison is requested", () => {
    // The panel loads on demand: a miss costs two complete filings from EDGAR.
    expect(viewStateFor(undefined)).toEqual({ kind: "idle" });
  });

  it("keeps an unavailable comparison distinct from one with no changes", () => {
    // The rule the whole feature rests on. "Nothing changed" is a finding and a reassuring
    // one; "we could not fetch the prior filing" is not a finding at all, and collapsing them
    // makes every outage read as good news.
    const view = viewStateFor(unavailable);
    expect(view.kind).toBe("unavailable");
    expect(view.kind).not.toBe("no-changes");
    if (view.kind === "unavailable") {
      expect(view.reason).toContain("a comparison needs two");
    }
  });

  it("reports a genuine no-change comparison as its own state", () => {
    // The positive control. Without it the test above would pass against a mapping that
    // called EVERYTHING unavailable, which would be just as dishonest in the other direction.
    const view = viewStateFor(available([section({ status: "unchanged" })]));
    expect(view.kind).toBe("no-changes");
  });

  it("does not count a reordered section as a change", () => {
    // A reshuffled risk-factor list is not a rewritten one.
    const view = viewStateFor(
      available([
        section({
          status: "reordered",
          counts: {
            added: 0,
            removed: 0,
            edited: 0,
            moved: 4,
            numbersOnly: 0,
            sentencesNow: 10,
            sentencesBefore: 10,
          },
        }),
      ]),
    );
    expect(view.kind).toBe("no-changes");
  });

  it("surfaces the sections that did change, and the dates compared", () => {
    const view = viewStateFor(
      available([
        section({ status: "changed" }),
        section({ key: "Part I Item 1", status: "unchanged" }),
      ]),
    );
    expect(view.kind).toBe("changes");
    if (view.kind === "changes") {
      expect(view.changed).toHaveLength(1);
      expect(view.changed[0].key).toBe("Part I Item 1A");
      expect(view.oldFiled).toBe("2024-11-01");
      expect(view.newFiled).toBe("2025-10-31");
    }
  });
});

describe("countsLine", () => {
  it("names moved and numbers-only separately from real edits", () => {
    // Folding these into the others would overstate what the filer actually did: a fiscal
    // year rolling forward is not a revision.
    const line = countsLine(
      section({
        counts: {
          added: 3,
          removed: 1,
          edited: 2,
          moved: 4,
          numbersOnly: 12,
          sentencesNow: 20,
          sentencesBefore: 18,
        },
      }),
    );
    expect(line).toBe("+3 added · −1 removed · 2 reworded · 4 moved · 12 numbers only");
  });

  it("omits the parts that are zero", () => {
    expect(
      countsLine(
        section({
          counts: {
            added: 2,
            removed: 0,
            edited: 0,
            moved: 0,
            numbersOnly: 0,
            sentencesNow: 3,
            sentencesBefore: 1,
          },
        }),
      ),
    ).toBe("+2 added");
  });

  it("says so plainly when nothing moved at sentence level", () => {
    expect(countsLine(section())).toBe("no sentence-level changes");
  });
});

describe("hasSummary", () => {
  const base = { proposed: 0, discarded: 0, withheld: 0 };

  it("is false for no summary at all", () => {
    expect(hasSummary(null)).toBe(false);
    expect(hasSummary(undefined)).toBe(false);
  });

  it("is false when every point was discarded, which is not the same as null", () => {
    // `_summarise` returns an object whenever the model's JSON parsed, so a run whose points
    // were all thrown out by the validator arrives non-null and empty. Gating on non-null alone
    // rendered a bordered card containing nothing AND skipped the "no written summary" line --
    // the same empty-surface-asserting-something failure viewStateFor exists to prevent.
    expect(hasSummary({ ...base, headline: "", points: [], discarded: 4 })).toBe(false);
    expect(hasSummary({ ...base, headline: "   ", points: [] })).toBe(false);
  });

  it("is true when there is a headline or at least one surviving point", () => {
    expect(hasSummary({ ...base, headline: "Risk factors expanded.", points: [] })).toBe(true);
    expect(
      hasSummary({
        ...base,
        headline: "",
        points: [
          {
            section: "Part I Item 1A",
            title: "Risk Factors",
            change: "added",
            quote: "A new supply-chain risk.",
            note: "one new risk factor",
          },
        ],
      }),
    ).toBe(true);
  });
});
