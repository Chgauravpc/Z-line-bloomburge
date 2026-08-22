import { describe, expect, it } from "vitest";

import {
  epsLabel,
  epsTtmLabel,
  factTitle,
  netIncomeLabel,
  periodOf,
  revenueLabel,
} from "@/lib/sec-labels";
import type { SecFacts } from "@/lib/repositories/types";

function facts(sources: SecFacts["sources"]): SecFacts {
  return {
    rev: 1000,
    netIncome: 100,
    eps: 2.02,
    epsTTM: 8.71,
    shares: 15_000_000_000,
    assets: 2000,
    liabilities: 1200,
    equity: 800,
    asOf: "2026-06-27",
    trend: [],
    restated: { rev: [], eps: [] },
    sources,
  };
}

describe("a period is shown only when the payload states one", () => {
  it("says qtr for a quarterly figure", () => {
    expect(revenueLabel(facts({ rev: { basis: "quarterly" } }))).toBe("Revenue (qtr)");
  });

  it("says FY for an annual one", () => {
    // The 20-F filer. `rev` comes from _latest_flow, whose second arm accepts any duration, so
    // this figure really is a year -- and the label used to read "(qtr)" regardless.
    expect(revenueLabel(facts({ rev: { basis: "annual" } }))).toBe("Revenue (FY)");
  });

  it("says nothing when the basis is absent", () => {
    // Since the flow-basis fix an absent basis means a duration the server cannot name. A
    // missing qualifier is a question the reader can ask; a wrong one is a claim they repeat.
    expect(revenueLabel(facts({ rev: { tag: "Revenues" } }))).toBe("Revenue");
    expect(revenueLabel(facts({}))).toBe("Revenue");
    expect(revenueLabel(undefined)).toBe("Revenue");
  });

  it("applies the same rule to net income", () => {
    expect(netIncomeLabel(facts({ netIncome: { basis: "annual" } }))).toBe("Net Income (FY)");
    expect(netIncomeLabel(facts({}))).toBe("Net Income");
  });
});

describe("EPS names the tag that was actually read", () => {
  it("says diluted for a diluted tag", () => {
    expect(epsLabel(facts({ eps: { tag: "EarningsPerShareDiluted", basis: "quarterly" } }))).toBe(
      "EPS (diluted, qtr)",
    );
  });

  it("says basic for a Basic-only filer instead of claiming diluted", () => {
    // The server prefers Diluted and falls back to Basic. The label was hardcoded "diluted", so
    // for this filer it named a tag the filing does not contain.
    expect(epsLabel(facts({ eps: { tag: "EarningsPerShareBasic", basis: "quarterly" } }))).toBe(
      "EPS (basic, qtr)",
    );
  });

  it("claims neither flavour when the tag is something else", () => {
    expect(epsLabel(facts({ eps: { tag: "SomeOtherTag", basis: "annual" } }))).toBe("EPS (FY)");
    expect(epsLabel(facts({ eps: {} }))).toBe("EPS");
  });
});

describe("epsTTM must not say TTM over a fiscal year", () => {
  it("says TTM for a genuine trailing figure", () => {
    expect(epsTtmLabel(facts({ epsTTM: { basis: "ltm", end: "2026-06-27" } }))).toBe("EPS (TTM)");
  });

  it("says FY when the quarters could not support a trailing figure", () => {
    // The A1 defect, at the point a reader sees it: _eps_ttm falls back to the latest fiscal
    // year, and the old label promised twelve trailing months over it.
    expect(epsTtmLabel(facts({ epsTTM: { basis: "annual", end: "2025-12-31" } }))).toBe("EPS (FY)");
  });

  it("says neither when the payload carries no basis", () => {
    expect(epsTtmLabel(facts({}))).toBe("EPS");
  });
});

describe("periodOf", () => {
  it("passes an unrecognised basis through rather than dropping or renaming it", () => {
    // Better to show a basis the server named and this map does not know than to silently
    // present the figure as unqualified.
    expect(periodOf({ basis: "semiannual" })).toBe("semiannual");
    expect(periodOf({})).toBe("");
    expect(periodOf(undefined)).toBe("");
  });
});

describe("hover text carries the filing line", () => {
  it("names the tag, form and period end", () => {
    expect(
      factTitle(facts({ rev: { tag: "Revenues", form: "10-Q", end: "2026-06-27" } }), "rev"),
    ).toBe("Revenues · 10-Q · ended 2026-06-27");
  });

  it("says a derived figure is derived rather than citing a filing line", () => {
    // Claiming a filing line for a computed figure would point an auditor at something that is
    // not there -- the reason _derived_prov exists on the server.
    expect(
      factTitle(facts({ epsTTM: { derived: "trailing twelve months, summed" } }), "epsTTM"),
    ).toBe("Derived: trailing twelve months, summed");
  });

  it("is undefined when there is no provenance to show", () => {
    expect(factTitle(facts({}), "rev")).toBeUndefined();
    expect(factTitle(undefined, "rev")).toBeUndefined();
  });
});
