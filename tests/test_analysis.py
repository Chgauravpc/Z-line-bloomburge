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
