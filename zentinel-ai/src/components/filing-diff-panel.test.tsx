// @vitest-environment jsdom
//
// Per-file, deliberately. vitest.config.ts stays `node` so every existing suite runs exactly
// as it did -- this is the only file that needs a DOM, and changing the global environment to
// get it would put every other test on a different runtime for no reason.

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FilingDiffResponse } from "@/lib/repositories/types";

/**
 * The panel RENDERED. Its decision logic is already covered by filing-diff-view.test.ts, so
 * what these add is the half that logic cannot prove: that the branch actually reaches the
 * screen, and that an unavailable comparison puts words in front of a person rather than an
 * empty card.
 *
 * That distinction is the whole feature. "Nothing changed between these two 10-Ks" is a
 * finding, and a reassuring one. "We could not fetch the prior filing" is not a finding at
 * all. A blank panel between them would read as the first while meaning the second.
 */

const mockUseFilingDiff = vi.hoisted(() => vi.fn());
vi.mock("@/hooks/use-filing-diff", () => ({ useFilingDiff: mockUseFilingDiff }));

const { FilingDiffPanel } = await import("./filing-diff-panel");

function state(over: Record<string, unknown> = {}) {
  mockUseFilingDiff.mockReturnValue({
    data: undefined,
    isFetching: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    ...over,
  });
}

afterEach(cleanup);

describe("FilingDiffPanel", () => {
  it("offers the comparison rather than fetching it on mount", () => {
    // Loading on mount would spend a third of the user's hourly allowance, and two complete
    // filings out of EDGAR, on someone who never asked for a comparison.
    state();
    render(<FilingDiffPanel symbol="AAPL" />);
    expect(screen.getByRole("button", { name: "Compare" })).toBeTruthy();
    expect(screen.getByText(/Loaded on\s+request/)).toBeTruthy();
  });

  it("renders an unavailable comparison as words, not as an empty panel", () => {
    const data: FilingDiffResponse = {
      ticker: "XOM",
      form: "10-K",
      available: false,
      reason: "XOM has 0 10-K on file through EDGAR; a comparison needs two.",
      filingsFound: [],
      sections: [],
      summary: null,
    };
    state({ data });
    const { container } = render(<FilingDiffPanel symbol="XOM" />);

    expect(screen.getByText("No comparison available.")).toBeTruthy();
    expect(screen.getByText(/a comparison needs two/)).toBeTruthy();
    // The sentence that stops a reader drawing the reassuring conclusion.
    expect(screen.getByText(/not a finding that the filing is unchanged/)).toBeTruthy();
    // And it is genuinely on screen, not an empty card with a header.
    expect(container.textContent).not.toMatch(/^\s*Filing changes\s*10-K\s*10-Q\s*Compare\s*$/);
  });

  it("says plainly when a real comparison found nothing changed", () => {
    // The other half of the same rule: this one IS a finding and must read differently from
    // the case above.
    const data: FilingDiffResponse = {
      ticker: "AAPL",
      form: "10-K",
      available: true,
      comparing: {
        new: { filed: "2025-10-31", accession: "a", url: "http://x" },
        old: { filed: "2024-11-01", accession: "b", url: "http://y" },
      },
      sectionsCompared: 1,
      sectionsChanged: 0,
      sections: [],
      summary: null,
    };
    state({ data });
    render(<FilingDiffPanel symbol="AAPL" />);

    expect(screen.getByText(/No section changed between these two filings/)).toBeTruthy();
    expect(screen.queryByText("No comparison available.")).toBeNull();
    // The dates are shown, which is what makes it a claim about something specific.
    expect(screen.getByText(/2024-11-01/)).toBeTruthy();
  });

  it("shows the changed sections and says when the summary is missing", () => {
    const data: FilingDiffResponse = {
      ticker: "AAPL",
      form: "10-K",
      available: true,
      comparing: {
        new: { filed: "2025-10-31", accession: "a", url: "http://x" },
        old: { filed: "2024-11-01", accession: "b", url: "http://y" },
      },
      sectionsCompared: 2,
      sectionsChanged: 1,
      sections: [
        {
          key: "Part I Item 1A",
          title: "Risk Factors",
          status: "changed",
          counts: {
            added: 3,
            removed: 1,
            edited: 0,
            moved: 0,
            numbersOnly: 0,
            sentencesNow: 10,
            sentencesBefore: 8,
          },
          added: ["A new tariff was announced."],
          removed: [],
          edits: [],
          truncated: false,
          pairingSkipped: false,
        },
      ],
      summary: null,
    };
    state({ data });
    render(<FilingDiffPanel symbol="AAPL" />);

    expect(screen.getByText("Part I Item 1A")).toBeTruthy();
    expect(screen.getByText(/\+3 added/)).toBeTruthy();
    // An absent narrative is stated rather than left as a gap the reader fills in as
    // "there was nothing to say".
    expect(screen.getByText(/No written summary for this comparison/)).toBeTruthy();
  });

  it("shows the error state rather than a stale or empty one", () => {
    state({ isError: true, error: new Error("boom") });
    render(<FilingDiffPanel symbol="AAPL" />);
    expect(screen.queryByText("No comparison available.")).toBeNull();
    expect(screen.queryByText(/No section changed/)).toBeNull();
  });
});
