"""server/routers/analysis.py -- the Stock Analyser's report assembly.

Written BEFORE A3 touches this file, because it had no tests at all: `tests/` referenced this
router only from the auth-enforcement matrix, so `_build_report`, `_narrate` and `_ai_confidence`
were entirely uncovered. This repository's most repeated failure is a green suite sitting over a
bug, and changing an untested assembler is how that happens again.

Offline throughout. Price history is monkeypatched the way tests/test_risk_analytics.py does it,
and the LLM is replaced with a function that returns a canned string -- no network, no key.
"""

import json

import pandas as pd
import pytest

from server import llm, llm_budget, risk_analytics
from server.cache import cache
from server.routers import analysis

# Same absolute-USD shape as tests/test_risk_analytics.py's FIGURES, trimmed to the drivers the
# report actually needs, so the two suites can be read side by side.
FACTS = {
    "revAnnual": 1_000_000_000.0, "cogs": 600_000_000.0, "ebitda": 250_000_000.0,
    "operatingIncome": 200_000_000.0, "interestExpense": 20_000_000.0,
    "pretaxIncome": 180_000_000.0, "taxExpense": 45_000_000.0,
    "netIncomeAnnual": 135_000_000.0, "assets": 2_000_000_000.0,
    "currentAssets": 500_000_000.0, "inventory": 150_000_000.0,
    "receivables": 200_000_000.0, "payables": 120_000_000.0,
    "currentLiabilities": 400_000_000.0, "totalDebt": 600_000_000.0,
    "cash": 100_000_000.0, "equity": 900_000_000.0,
    "asOf": "2025-12-31",
    "sources": {"revAnnual": {"end": "2025-12-31", "tag": "Revenues", "basis": "annual"}},
}


@pytest.fixture
def seeded(monkeypatch):
    """A ticker with facts, a price history and no news -- enough for a full report."""
    cache.set("sec:facts", {"NGC": dict(FACTS)})
    cache.set("fundamentals", {"NGC": {"beta": 1.1}})
    cache.set("news:ticker", [])
    closes = [100.0 + (i % 7) - 3 for i in range(260)]
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                        lambda *a, **k: pd.DataFrame({"Close": closes}))
    monkeypatch.setattr(analysis, "_filing_passages", lambda t: [])
    # _build_report is called directly throughout, so the per-ticker report store is never
    # consulted -- it is the ROUTE that caches. Left alone deliberately rather than reset.
    yield
    cache.set("sec:facts", {})
    cache.set("fundamentals", {})
    cache.set("news:ticker", [])


def _no_llm(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: False)


def _fake_llm(monkeypatch, raw):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: None)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: raw)


# --- _ai_confidence: rule-based, never self-reported by the model --------------------------

def test_full_inputs_and_a_working_narrative_score_the_top_of_the_range():
    quant = [{"key": f"q{i}"} for i in range(6)]
    ratios = [{"label": f"r{i}"} for i in range(8)]
    got = analysis._ai_confidence(quant, ratios, narration_ok=True)
    assert got["value"] == 10.0
    assert got["rationale"] == "Full data and narrative available."


@pytest.mark.parametrize("quant_n,ratio_n,ok,fragment", [
    (2, 8, True, "limited price history"),
    (6, 2, True, "limited SEC financial data"),
    (6, 8, False, "AI narrative unavailable this request"),
])
def test_each_thin_input_is_named_in_the_rationale(quant_n, ratio_n, ok, fragment):
    """The number alone tells a user nothing they can act on; the reason is the point."""
    got = analysis._ai_confidence([{}] * quant_n, [{}] * ratio_n, ok)
    assert got["value"] < 10.0
    assert fragment in got["rationale"]
    assert got["rationale"].startswith("Reduced confidence:")


def test_confidence_never_falls_below_one_even_when_everything_is_missing():
    """10 - 3 - 3 - 3 is 1, but the floor is what stops a future fourth penalty going to zero
    or negative -- a 0/10 badge reads as 'broken', which is a different claim from 'thin'."""
    got = analysis._ai_confidence([], [], narration_ok=False)
    assert got["value"] == 1.0
    assert got["category"] == risk_analytics.bucket_for(1.0)


# --- _narrate: the LLM layer degrades alone -----------------------------------------------

def test_no_llm_configured_means_no_narration_rather_than_an_error(monkeypatch):
    _no_llm(monkeypatch)
    assert analysis._narrate("NGC", [], [], [], [], "user:1") is None


def test_being_over_budget_declines_without_calling_the_model(monkeypatch):
    """Budget is checked BEFORE the request, so an exhausted account costs nothing further."""
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: "daily cap reached")
    called = []
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: called.append(1) or "{}")
    assert analysis._narrate("NGC", [], [], [], [], "user:1") is None
    assert called == []


def test_unparseable_model_output_is_dropped_rather_than_propagated(monkeypatch):
    """The free model is documented as inventing fields beside real tool data; prose where JSON
    was demanded is the benign version of that, and it must not reach the report."""
    _fake_llm(monkeypatch, "Sure! Here is my analysis of the company.")
    assert analysis._narrate("NGC", [], [], [], [], "user:1") is None


def test_a_fenced_json_block_is_still_read(monkeypatch):
    """Models fence JSON unprompted. Rejecting that would degrade the narrative on a response
    that is actually correct."""
    _fake_llm(monkeypatch, '```json\n{"narrative": "ok", "riskFactors": []}\n```')
    assert analysis._narrate("NGC", [], [], [], [], "user:1") == {
        "narrative": "ok", "riskFactors": []}


# --- _build_report: every server-computed number survives a failed narration ---------------

def test_a_failed_narration_still_serves_the_whole_computed_report(seeded, monkeypatch):
    """The rule the whole file is built on: a missing key disables the FEATURE, not the
    terminal. Scores, ratios and the disclaimer are arithmetic and owe the model nothing."""
    _no_llm(monkeypatch)
    report = analysis._build_report("NGC", "user:1")

    assert report["narrative"] is None
    assert report["riskFactors"] == []
    assert report["ratios"], "ratios are computed here, not narrated"
    assert report["disclaimer"] == analysis.DISCLAIMER
    assert report["asOf"] == "2025-12-31"
    conf = next(s for s in report["scores"] if s["key"] == "ai_confidence")
    assert "AI narrative unavailable this request" in conf["rationale"]


def test_risk_factors_missing_a_label_or_explanation_are_dropped(seeded, monkeypatch):
    """Server-side validation of model output, which is the pattern A4's counter-case has to
    inherit: an instruction is not a control."""
    _fake_llm(monkeypatch, json.dumps({"riskFactors": [
        {"label": "Leverage", "explanation": "Debt/EBITDA is 2.4x", "severity": "high",
         "source": "fundamental"},
        {"label": "No explanation here"},
        {"explanation": "no label here"},
    ], "newsFactors": [], "narrative": "n"}))
    report = analysis._build_report("NGC", "user:1")
    assert [f["label"] for f in report["riskFactors"]] == ["Leverage"]


def test_a_severity_or_source_outside_its_enum_falls_back_rather_than_reaching_the_ui(
        seeded, monkeypatch):
    """A model that invents 'catastrophic' must not have that rendered as a severity badge."""
    _fake_llm(monkeypatch, json.dumps({"riskFactors": [
        {"label": "L", "explanation": "e", "severity": "catastrophic", "source": "vibes"},
    ], "newsFactors": [], "narrative": "n"}))
    factor = analysis._build_report("NGC", "user:1")["riskFactors"][0]
    assert factor["severity"] == "moderate"
    assert factor["source"] == "fundamental"


def test_the_scores_are_computed_not_narrated(seeded, monkeypatch):
    """A model that returns nothing at all cannot move a score -- they come from the filing."""
    _no_llm(monkeypatch)
    report = analysis._build_report("NGC", "user:1")
    scores = {s["key"]: s["value"] for s in report["scores"]}
    assert set(scores) >= {"financial_strength", "risk", "momentum", "ai_confidence"}

    # Financial Strength is built from margin, ROE, liquidity and leverage, all of which FACTS
    # supplies -- so a real value here proves the score survived a model that never answered.
    assert scores["financial_strength"] is not None
    assert 0 <= scores["financial_strength"] <= 10


# --- A3: provenance carried through to each ratio -----------------------------------------
#
# _ratio_drivers already read facts["sources"] and used it for exactly one thing -- a period date
# off revAnnual -- discarding every per-driver entry. So a ratio on the Analyser was untraceable
# even though the fact underneath carried its XBRL tag, form and accession number.

SOURCED = dict(FACTS)
SOURCED["sources"] = {
    "revAnnual": {"tag": "Revenues", "form": "10-K", "end": "2025-12-31",
                  "accn": "0000320193-26-000001", "url": "https://sec.gov/x", "basis": "annual"},
    "cogs": {"tag": "CostOfRevenue", "form": "10-K", "accn": "0000320193-26-000001"},
    "netIncomeAnnual": {"tag": "NetIncomeLoss", "form": "10-K", "accn": "0000320193-26-000001"},
    "equity": {"tag": "StockholdersEquity", "form": "10-K", "accn": "0000320193-26-000001"},
    "totalDebt": {"tag": "LongTermDebt", "form": "10-K", "accn": "0000320193-26-000001"},
    # EBITDA is DERIVED by sec_client, not read off a line -- the case the disclosure exists for.
    "ebitda": {"derived": "operating income + D&A", "from": ["operatingIncome", "da"]},
}


@pytest.fixture
def sourced_facts():
    cache.set("sec:facts", {"NGC": dict(SOURCED)})
    yield
    cache.set("sec:facts", {})


def test_a_ratio_carries_the_filing_lines_that_produced_it(sourced_facts):
    """The claim the feature makes is that a number is clickable back to a filing. That means
    the tag and the accession number, not merely the word 'SEC'."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    net_margin = next(r for r in ratios if r["label"] == "Net Margin")
    drivers = {d["driver"]: d for d in net_margin["provenance"]["drivers"]}
    assert set(drivers) == {"netIncome", "revenue"}
    assert drivers["revenue"]["tag"] == "Revenues"
    assert drivers["revenue"]["accn"] == "0000320193-26-000001"
    assert drivers["revenue"]["url"] == "https://sec.gov/x"
    assert net_margin["provenance"]["derived"] == []


def test_a_ratio_resting_on_a_derived_figure_says_which_one(sourced_facts):
    """Debt / EBITDA is the sharp case: the leverage number an analyst reads first rests on an
    EBITDA no filer tagged. Naming it is the difference between sourced and sourced-looking."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    debt_ebitda = next(r for r in ratios if r["label"] == "Debt / EBITDA")
    derived = debt_ebitda["provenance"]["derived"]
    assert len(derived) == 1
    assert "operating income + D&A" in derived[0]
    assert derived[0].startswith("ebitda,")


def test_a_locally_computed_input_is_disclosed_the_same_way_as_a_sec_derived_one(sourced_facts):
    """Gross profit is computed HERE when the filer tags no gross-profit line. That is the same
    kind of claim as sec_client's own derivations and must not be quieter for being closer."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    gross = next(r for r in ratios if r["label"] == "Gross Margin")
    assert any("revenue - cost of revenue" in x for x in gross["provenance"]["derived"])


def test_only_the_drivers_actually_consumed_are_listed(sourced_facts):
    """Listing the whole driver set per ratio would overstate what was consulted -- Current
    Ratio does not touch revenue, and saying it did is a false citation."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    current = next(r for r in ratios if r["label"] == "Current Ratio")
    assert {d["driver"] for d in current["provenance"]["drivers"]} == {
        "currentAssets", "currentLiabilities"}


# --- A3: the report-level summary ----------------------------------------------------------

def test_the_summary_counts_per_category_and_emits_no_global_percentage(seeded, monkeypatch):
    """The denominator is the whole design. Averaging filing-sourced ratios, price-derived risk
    measures and an unofficial market feed into one headline would produce exactly the
    plausible-but-baseless number this feature exists to argue against."""
    _no_llm(monkeypatch)
    prov = analysis._build_report("NGC", "user:1")["provenance"]

    assert set(prov) >= {"fundamentalRatios", "quantitativeRisk", "marketData", "note"}
    assert prov["quantitativeRisk"]["everyInputTracedToAFiling"] == 0
    assert "no filing to cite" in prov["quantitativeRisk"]["basis"]
    assert "no contract" in prov["marketData"]["basis"]

    # Every number emitted is a COUNT, not a rate. Asserted on the values rather than on the
    # prose, because the note is allowed -- required, in fact -- to use the word "percentage"
    # while explaining why it does not report one.
    def _numbers(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from _numbers(v)
        elif isinstance(node, list):
            for v in node:
                yield from _numbers(v)
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            yield node

    values = list(_numbers(prov))
    assert values, "the summary emits at least one count"
    assert all(isinstance(v, int) for v in values), f"expected counts only, got {values}"

    # And no KEY reads as a rating -- two numbers on one panel have to be about different things.
    keys = {k.lower() for k in prov} | {
        k.lower() for v in prov.values() if isinstance(v, dict) for k in v}
    assert not any("confidence" in k or "score" in k or "pct" in k for k in keys)


def test_a_ratio_is_counted_as_traced_only_when_every_input_is(sourced_facts, monkeypatch):
    """Counting a ratio as sourced because one of its four inputs was would overstate the exact
    thing being claimed. Interest Coverage has no source entry for either driver here."""
    _no_llm(monkeypatch)
    monkeypatch.setattr(analysis, "_filing_passages", lambda t: [])
    cache.set("fundamentals", {"NGC": {"beta": 1.1}})
    cache.set("news:ticker", [])
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                        lambda *a, **k: pd.DataFrame({"Close": [100.0 + (i % 5) for i in range(260)]}))

    prov = analysis._build_report("NGC", "user:1")["provenance"]["fundamentalRatios"]
    assert prov["total"] > prov["everyInputTracedToAFiling"] > 0
    assert "Interest Coverage" in prov["untraced"]
    assert prov["restingOnADerivedInput"] >= 1


def test_the_two_numbers_on_the_panel_measure_different_things(seeded, monkeypatch):
    """_ai_confidence answers 'how much data did we have'; provenance answers 'where did it come
    from'. A report with FULL data and NO sources must show a high confidence and a low traced
    count -- if one moved with the other, one of them would be redundant."""
    _no_llm(monkeypatch)
    report = analysis._build_report("NGC", "user:1")
    conf = next(s for s in report["scores"] if s["key"] == "ai_confidence")
    traced = report["provenance"]["fundamentalRatios"]["everyInputTracedToAFiling"]

    assert conf["value"] >= 7.0, "inputs are plentiful, so confidence is high"
    assert traced == 0, "but FACTS carries almost no source entries, so nothing is traced"


# --- A3: mixed periods, found by this code on its first run against real filings ------------

MIXED = dict(FACTS)
# The drivers whose PERIODS are being compared have to exist as values, not just as source
# entries -- a driver absent from the filing is never in the arithmetic and so cannot mismatch.
MIXED["grossProfit"] = 400_000_000.0
MIXED["equityPrior"] = 850_000_000.0
MIXED["sources"] = {
    # Apple's real shape as at 2026-08: revenue on a trailing twelve months to 2026-06-27,
    # gross profit tagged for fiscal 2025 ending 2025-09-27. Both individually correct.
    "revAnnual": {"tag": "Revenues", "basis": "ltm", "end": "2026-06-27", "accn": "a"},
    "grossProfit": {"tag": "GrossProfit", "basis": "annual", "end": "2025-09-27", "accn": "a"},
    "netIncomeAnnual": {"tag": "NetIncomeLoss", "basis": "ltm", "end": "2026-06-27", "accn": "a"},
    "equity": {"tag": "StockholdersEquity", "basis": "instant", "end": "2026-06-27", "accn": "a"},
    "equityPrior": {"tag": "StockholdersEquity", "basis": "instant", "end": "2025-09-27",
                    "accn": "a"},
}


@pytest.fixture
def mixed_facts():
    cache.set("sec:facts", {"NGC": dict(MIXED)})
    yield
    cache.set("sec:facts", {})


def test_a_ratio_dividing_a_year_by_a_trailing_twelve_months_is_flagged(mixed_facts):
    """The defect this detector was written after finding. Apple's Gross Margin reads 41.8%
    against roughly 46.9% on a consistent fiscal-2025 basis -- a five-point error on a headline
    profitability metric, invisible because both inputs are individually correct as-filed
    figures and nothing compared their period ends."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    gross = next(r for r in ratios if r["label"] == "Gross Margin")
    mixed = gross["provenance"]["mixedPeriods"]
    assert {(m["driver"], m["end"]) for m in mixed} == {
        ("grossProfit", "2025-09-27"), ("revenue", "2026-06-27")}


def test_a_ratio_whose_flows_agree_is_not_flagged(mixed_facts):
    """The positive control. Without it the detector could flag everything and still pass the
    assertion above, which would train a reader to ignore the flag."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    net = next(r for r in ratios if r["label"] == "Net Margin")
    assert net["provenance"]["mixedPeriods"] == []


def test_a_balance_sheet_input_dated_differently_from_a_flow_is_not_a_mismatch(mixed_facts):
    """Return on Equity pairs a trailing-twelve-month profit with a period-end equity, and
    averages that equity against the PRIOR period end. That is the correct construction, not a
    mismatch -- an instant is measured AT a date, a flow OVER a span, so only flows can disagree
    about which span they cover."""
    ratios, _ = risk_analytics.compute_ratios("NGC")
    roe = next(r for r in ratios if r["label"] == "Return on Equity")
    ends = {d.get("end") for d in roe["provenance"]["drivers"]}
    assert ends == {"2026-06-27", "2025-09-27"}, "the inputs really are dated differently"
    assert roe["provenance"]["mixedPeriods"] == [], "...and that is correct here"


# --- A3 denominator: DECLARED driver set, not whatever happened to arrive -------------------

def test_coverage_counts_against_the_declared_set_not_the_payload(sourced_facts):
    """`sources` drops falsy entries, so "no provenance" and "no figure" are the same absence in
    the payload. A denominator taken from len(sources) would score a filer supplying three
    drivers exactly as well as one supplying twenty."""
    cov = risk_analytics.driver_coverage("NGC")
    assert cov["declared"] == len(risk_analytics._DRIVER_FACT)
    assert cov["supplied"] < cov["declared"], "SOURCED omits several drivers"
    assert cov["notSupplied"], "and it names which"


def test_a_driver_present_without_provenance_is_supplied_but_untraced(sourced_facts):
    """The distinction the whole block exists for: the figure is on the page, and nothing can
    say where it came from. Counting it as covered would overstate exactly what is claimed."""
    cov = risk_analytics.driver_coverage("NGC")
    # SOURCED carries values for far more drivers than it carries source entries for.
    assert cov["traced"] < cov["supplied"]
    assert "interestExpense" in cov["suppliedButUntraced"]
    assert "revenue" not in cov["suppliedButUntraced"], "revenue HAS a source entry"


def test_a_filer_with_no_facts_reports_zero_rather_than_an_empty_denominator():
    """A division by len(sources) would be a ZeroDivisionError here, or worse, a 100%."""
    cache.set("sec:facts", {})
    cov = risk_analytics.driver_coverage("NOPE")
    assert cov["declared"] == len(risk_analytics._DRIVER_FACT)
    assert cov["supplied"] == 0 and cov["traced"] == 0
    assert len(cov["notSupplied"]) == cov["declared"]


def test_the_report_carries_the_coverage_alongside_the_ratio_counts(seeded, monkeypatch):
    _no_llm(monkeypatch)
    drivers = analysis._build_report("NGC", "user:1")["provenance"]["fundamentalRatios"]["drivers"]
    assert drivers["declared"] == len(risk_analytics._DRIVER_FACT)
    assert drivers["supplied"] > 0
    # Still counts, never a rate -- the rule the rest of the block follows.
    assert all(isinstance(v, int) for v in drivers.values() if not isinstance(v, list))


# --- A4: the counter-case, and the validation that is the actual feature -------------------
#
# A model asked to argue the other side will ALWAYS produce something. That is what makes this
# dangerous rather than merely useful, and it is why the prompt's "cite only what you were given"
# is backed by a server-side check: an instruction is not a control.

SCORES = [
    {"key": "financial_strength", "label": "Financial Strength", "value": 8.1},
    {"key": "valuation", "label": "Valuation", "value": 4.0},
    {"key": "risk", "label": "Risk", "value": 6.5},
    {"key": "momentum", "label": "Momentum", "value": 7.2},
]
QUANT = [{"label": "Max Drawdown", "value": -31.0, "unit": "%"}]
RATIOS = [{"label": "Debt / EBITDA", "value": 2.4, "unit": "x"},
          {"label": "Net Margin", "value": 13.5, "unit": "%"}]
FILINGS = [{"source": "10-K 2025 · Item 1A", "body": "competition is intense"}]
NEWS = [{"title": "Regulator opens inquiry", "source": "Reuters"}]


def _counter(points, cannot=()):
    return {"counterPoints": points, "cannotChallenge": list(cannot)}


def _validate(points, cannot=()):
    counter = _counter(points, cannot)
    kept = analysis._validated_counter_points(counter, SCORES, QUANT, RATIOS, FILINGS, NEWS)
    survived = analysis._validated_cannot_challenge(
        counter, SCORES, {cp["target"] for cp in kept})
    return kept, survived


def test_a_counter_point_citing_real_evidence_survives():
    kept, _ = _validate([{
        "target": "financial_strength",
        "claim": "Leverage at 2.4x EBITDA limits headroom",
        "evidence": {"kind": "ratio", "ref": "Debt / EBITDA"},
        "strength": "moderate",
    }])
    assert len(kept) == 1
    assert kept[0]["target"] == "financial_strength"
    assert kept[0]["evidence"] == {"kind": "ratio", "ref": "Debt / EBITDA"}


def test_a_counter_point_citing_a_ratio_that_was_never_shown_is_discarded():
    """The anti-fabrication gate. "Interest Coverage" is a plausible ratio name and is not in
    this payload -- a well-argued point resting on it is still an invented citation."""
    kept, _ = _validate([{
        "target": "financial_strength",
        "claim": "Interest cover is thin",
        "evidence": {"kind": "ratio", "ref": "Interest Coverage"},
    }])
    assert kept == []


def test_a_headline_index_out_of_range_is_discarded():
    """Indices are the easiest thing for a model to hallucinate confidently."""
    kept, _ = _validate([{
        "target": "risk", "claim": "A second inquiry",
        "evidence": {"kind": "news", "ref": "7"},
    }])
    assert kept == []
    kept, _ = _validate([{
        "target": "risk", "claim": "A regulator has opened an inquiry",
        "evidence": {"kind": "news", "ref": "0"},
    }])
    assert len(kept) == 1


def test_a_point_aimed_at_something_other_than_a_score_is_discarded():
    """Then it is not a counter-case, it is a second list of risk factors -- which the report
    already has, from a model given the same inputs."""
    kept, _ = _validate([{
        "target": "supply_chain", "claim": "Concentration risk",
        "evidence": {"kind": "filing", "ref": "10-K 2025 · Item 1A"},
    }])
    assert kept == []


def test_an_invented_strength_falls_back_rather_than_reaching_the_ui():
    kept, _ = _validate([{
        "target": "valuation", "claim": "Multiple looks full",
        "evidence": {"kind": "quant", "ref": "Max Drawdown"},
        "strength": "devastating",
    }])
    assert kept[0]["strength"] == "moderate"


def test_a_malformed_point_does_not_take_the_others_down():
    kept, _ = _validate([
        "not a dict",
        {"target": "risk"},
        {"target": "risk", "claim": "Drawdown of 31% is deep",
         "evidence": {"kind": "quant", "ref": "Max Drawdown"}},
    ])
    assert len(kept) == 1


def test_naming_a_score_it_could_not_challenge_is_a_valid_answer():
    """The honesty valve, and the feature rather than the fallback: an objection the model had
    to invent is worse than none, and saying a score survived scrutiny is information."""
    kept, survived = _validate([], cannot=["momentum", "valuation"])
    assert kept == []
    assert survived == ["momentum", "valuation"]


def test_a_score_cannot_be_both_challenged_and_unchallengeable():
    kept, survived = _validate([{
        "target": "risk", "claim": "Drawdown is deep",
        "evidence": {"kind": "quant", "ref": "Max Drawdown"},
    }], cannot=["risk", "momentum"])
    assert [cp["target"] for cp in kept] == ["risk"]
    assert survived == ["momentum"]


def test_an_unknown_score_key_in_cannot_challenge_is_dropped():
    _, survived = _validate([], cannot=["momentum", "vibes"])
    assert survived == ["momentum"]


def test_no_counter_case_at_all_is_an_empty_list_not_an_error():
    kept = analysis._validated_counter_points(None, SCORES, QUANT, RATIOS, FILINGS, NEWS)
    assert kept == []
    assert analysis._validated_cannot_challenge(None, SCORES, set()) == []


# --- the second call, and how it degrades --------------------------------------------------

def test_the_counter_case_does_not_run_when_the_primary_narration_failed(seeded, monkeypatch):
    """A counter-case to a narrative that was never produced is unanchored, and skipping it keeps
    the extra spend strictly additive to a working path."""
    _no_llm(monkeypatch)
    calls = []
    monkeypatch.setattr(analysis, "_counter_case", lambda *a, **k: calls.append(1) or None)
    report = analysis._build_report("NGC", "user:1")
    assert calls == []
    assert report["counterPoints"] == []
    assert report["cannotChallenge"] == []


def test_a_failed_counter_case_leaves_the_rest_of_the_report_intact(seeded, monkeypatch):
    """Same degradation contract as _narrate: the feature disables, not the terminal."""
    _fake_llm(monkeypatch, json.dumps({"riskFactors": [], "newsFactors": [], "narrative": "n"}))
    monkeypatch.setattr(analysis, "_counter_case", lambda *a, **k: None)
    report = analysis._build_report("NGC", "user:1")
    assert report["narrative"] == "n"
    assert report["counterPoints"] == []
    assert report["ratios"], "server-computed numbers are untouched"


def test_the_counter_case_reaches_the_report_when_it_validates(seeded, monkeypatch):
    _fake_llm(monkeypatch, json.dumps({"riskFactors": [], "newsFactors": [], "narrative": "n"}))

    def fake_counter(ticker, quant, ratios, scores, narrative, filings, news, subject):
        label = ratios[0]["label"]
        return {"counterPoints": [{
            "target": "financial_strength", "claim": f"{label} is the weak point",
            "evidence": {"kind": "ratio", "ref": label}, "strength": "strong"}],
            "cannotChallenge": ["momentum"]}

    monkeypatch.setattr(analysis, "_counter_case", fake_counter)
    report = analysis._build_report("NGC", "user:1")
    assert len(report["counterPoints"]) == 1
    assert report["counterPoints"][0]["strength"] == "strong"
    assert report["cannotChallenge"] == ["momentum"]
