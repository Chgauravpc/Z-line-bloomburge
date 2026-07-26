"""server/risk_analytics.py: the Stock Analyser's quant risk measures, fundamental ratios,
return scenarios, and deterministic scores.

Same rules as tests/test_modeling_ratios.py, which this deliberately mirrors:

  * A ratio whose drivers the filing does not provide is ABSENT, not zero. A bank's missing
    cost-of-revenue means its gross margin is genuinely uncomputable, not 0%.
  * Divisions are guarded -- a zero denominator (no debt, no interest expense) is ordinary,
    not an error, and must not appear as a metric at all rather than crash or fabricate.
  * Price-history math never touches the network: every test seeds a fake close-price
    series via monkeypatch, same pattern as tests/test_options_api.py.

The scenario tests exist specifically to pin the bug found and fixed this session: Bear/Base/
Bull must never be centered on this stock's own historical MEAN RETURN, because a strong
trailing period reads back as an (illegal, unreliable) forecast of continued momentum. Base
Case must always be exactly 0% -- see test_scenarios_base_case_is_never_the_stocks_own_drift.
"""

import math

import pandas as pd
import pytest

from server import config, risk_analytics
from server.cache import cache

# ---------------------------------------------------------------------------
# compute_ratios -- seeded sec:facts, no network
# ---------------------------------------------------------------------------

# Absolute USD, as real SEC company facts arrive (risk_analytics._mm() converts to millions).
# Chosen to match tests/test_modeling_ratios.py's FIGURES (in millions) so both suites can be
# read side by side: revenue 1000, cogs 600, ebitda 250, operatingIncome 200, equity 900, etc.
FIGURES = {
    "revAnnual": 1_000_000_000.0, "cogs": 600_000_000.0, "ebitda": 250_000_000.0,
    "operatingIncome": 200_000_000.0, "interestExpense": 20_000_000.0,
    "pretaxIncome": 180_000_000.0, "taxExpense": 45_000_000.0,
    "netIncomeAnnual": 135_000_000.0, "assets": 2_000_000_000.0,
    "currentAssets": 500_000_000.0, "inventory": 150_000_000.0,
    "receivables": 200_000_000.0, "payables": 120_000_000.0,
    "currentLiabilities": 400_000_000.0, "totalDebt": 600_000_000.0,
    "cash": 100_000_000.0, "equity": 900_000_000.0,
    "asOf": "2025-12-31", "sources": {"revAnnual": {"end": "2025-12-31"}},
}

# Hand-worked from FIGURES (in the units compute_ratios actually returns: percent, "x", or
# days -- not raw fractions). ROIC's tax rate is 45/180 = 0.25, NOPAT = 200*(1-0.25) = 150,
# invested capital = 600 + 900 - 100 = 1400.
EXPECTED = {
    "Gross Margin": (1000 - 600) / 1000 * 100,
    "EBITDA Margin": 250 / 1000 * 100,
    "Net Margin": 135 / 1000 * 100,
    "Return on Equity": 135 / 900 * 100,
    "Return on Assets": 135 / 2000 * 100,
    "Return on Invested Capital": (200 * 0.75) / 1400 * 100,
    "Current Ratio": 500 / 400,
    "Quick Ratio": (500 - 150) / 400,
    "Debt / EBITDA": 600 / 250,
    "Debt / Equity": 600 / 900,
    "Interest Coverage": 200 / 20,
    "Days Sales Outstanding": 200 / 1000 * 365,
    "Days Inventory Outstanding": 150 / 600 * 365,
    "Days Payables Outstanding": 120 / 600 * 365,
    "Cash Conversion Cycle": (150 / 600 * 365) + (200 / 1000 * 365) - (120 / 600 * 365),
}


@pytest.fixture
def seeded_facts():
    cache.set("sec:facts", {"NGC": dict(FIGURES)})
    yield
    cache.set("sec:facts", {})


@pytest.mark.parametrize("label,expected", sorted(EXPECTED.items()))
def test_each_ratio_computes_what_it_should(seeded_facts, label, expected):
    ratios, period = risk_analytics.compute_ratios("NGC")
    got = next((r for r in ratios if r["label"] == label), None)
    assert got is not None, f"{label} missing from {[r['label'] for r in ratios]}"
    # abs=0.06 rather than 0.02: production rounds to 1-2dp, and 91.25 -> 91.2 under Python's
    # round-half-to-even lands 0.05 off an unrounded expected value -- a real rounding edge,
    # not an arithmetic error.
    assert got["value"] == pytest.approx(expected, abs=0.06)
    assert period == "2025-12-31"


def test_a_bank_shaped_filing_omits_ratios_it_cannot_support(seeded_facts):
    """No cost of revenue, no classified balance sheet. A 0.0 gross margin would read as
    'no margin' rather than 'not disclosed'."""
    bank = {k: v for k, v in FIGURES.items()
            if k not in ("cogs", "currentAssets", "currentLiabilities", "inventory",
                         "receivables", "payables")}
    cache.set("sec:facts", {"BANK": bank})
    ratios, _period = risk_analytics.compute_ratios("BANK")
    labels = {r["label"] for r in ratios}

    for absent in ("Gross Margin", "Current Ratio", "Quick Ratio", "Days Sales Outstanding",
                   "Days Inventory Outstanding", "Days Payables Outstanding",
                   "Cash Conversion Cycle"):
        assert absent not in labels, f"{absent} cannot be computed here and must not appear"
    for present in ("EBITDA Margin", "Return on Equity", "Debt / EBITDA", "Interest Coverage"):
        assert present in labels


def test_a_debt_free_company_has_no_interest_coverage_metric(seeded_facts):
    """A company with no debt reports no interest expense -- that is ordinary, and must
    drop the metric rather than divide by zero or show a fabricated 0.0."""
    debt_free = {k: v for k, v in FIGURES.items() if k not in ("interestExpense", "totalDebt")}
    cache.set("sec:facts", {"NGC": debt_free})
    ratios, _period = risk_analytics.compute_ratios("NGC")
    labels = {r["label"] for r in ratios}
    assert "Interest Coverage" not in labels
    assert "Debt / EBITDA" not in labels
    assert "Debt / Equity" not in labels


def test_gross_margin_derives_from_cost_of_revenue_when_no_gross_profit_is_filed(seeded_facts):
    """Same case Walmart hits in the real filing corpus: cost of revenue is tagged, gross
    profit is not, and the margin is still derivable rather than a gap of our own making."""
    ratios, _period = risk_analytics.compute_ratios("NGC")
    gm = next(r for r in ratios if r["label"] == "Gross Margin")
    assert gm["value"] == pytest.approx(40.0, abs=0.02)


def test_a_filed_gross_profit_is_preferred_over_deriving_one(seeded_facts):
    figures = dict(FIGURES, grossProfit=380_000_000.0)  # deliberately not revenue - cogs
    cache.set("sec:facts", {"NGC": figures})
    ratios, _period = risk_analytics.compute_ratios("NGC")
    gm = next(r for r in ratios if r["label"] == "Gross Margin")
    assert gm["value"] == pytest.approx(38.0, abs=0.02)


def test_no_sec_data_returns_empty_not_an_error(monkeypatch):
    cache.set("sec:facts", {})
    monkeypatch.setattr(risk_analytics.sec_client, "memoized", lambda *a, **k: {})
    ratios, period = risk_analytics.compute_ratios("ZZZZ")
    assert ratios == []
    assert period is None


# ---------------------------------------------------------------------------
# compute_quant_risk / compute_scenarios -- fabricated price history, no network
# ---------------------------------------------------------------------------

def _closes_from_returns(start: float, returns: list[float]) -> list[float]:
    closes = [start]
    for r in returns:
        closes.append(closes[-1] * (1 + r))
    return closes


def _frame(closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame({"Close": closes})


# 20 alternating +2%/-2% daily returns (10 of each) -- every return is exactly +/-0.02, so
# mean, variance, and every percentile of the distribution are exact by construction, with
# no dependence on the specific price path.
ALTERNATING_RETURNS = [0.02 if i % 2 == 0 else -0.02 for i in range(20)]
ALTERNATING_CLOSES = _closes_from_returns(100.0, ALTERNATING_RETURNS)


def test_historical_volatility_matches_the_known_return_distribution(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    vol = next(r for r in quant if r["label"] == "Historical Volatility (ann.)")
    expected = 0.02 * math.sqrt(252) * 100
    assert vol["value"] == pytest.approx(expected, abs=0.1)


def test_downside_deviation_only_counts_negative_returns(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    dd = next(r for r in quant if r["label"] == "Downside Deviation (ann.)")
    expected = math.sqrt(10 * (0.02 ** 2) / 20) * math.sqrt(252) * 100
    assert dd["value"] == pytest.approx(expected, abs=0.1)


def test_var_95_is_the_worst_5pct_of_daily_returns(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    var = next(r for r in quant if r["label"] == "Value at Risk (95%, 1-day)")
    assert var["value"] == pytest.approx(-2.0, abs=0.02)


def test_sharpe_is_negative_when_mean_return_is_zero(monkeypatch):
    """Mean daily return is exactly 0 by construction, so Sharpe = (0 - risk-free) / vol,
    which must be negative for any positive risk-free rate."""
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    sharpe = next(r for r in quant if r["label"] == "Sharpe Ratio")
    rf_daily = config.ANALYSIS_RISK_FREE_RATE_ANNUAL / 252
    expected = ((0.0 - rf_daily) / 0.02) * math.sqrt(252)
    assert sharpe["value"] == pytest.approx(expected, abs=0.05)
    assert sharpe["value"] < 0


def test_beta_is_read_from_the_fundamentals_cache_not_recomputed(monkeypatch):
    """Must match whatever /api/universe already shows -- a second, independently computed
    beta could disagree with the panel the user is looking at."""
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    cache.set("fundamentals", {"TEST": {"beta": 1.23}})
    quant = risk_analytics.compute_quant_risk("TEST")
    beta = next(r for r in quant if r["label"] == "Beta (vs. market)")
    assert beta["value"] == pytest.approx(1.23)
    cache.set("fundamentals", {})


# A clean monotonic decline: peak is always the first price, so max drawdown is exactly
# (last - first) / first with no path-dependent compounding to work around.
DECLINE_CLOSES = [100.0 - i for i in range(22)]  # 100 down to 79


def test_max_drawdown_on_a_monotonic_decline(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(DECLINE_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    dd = next(r for r in quant if r["label"] == "Max Drawdown")
    expected = (DECLINE_CLOSES[-1] - DECLINE_CLOSES[0]) / DECLINE_CLOSES[0] * 100
    assert dd["value"] == pytest.approx(expected, abs=0.02)


# A clean compounding gain: momentum over the whole series is (1.01**25 - 1).
GROWTH_CLOSES = [100.0 * (1.01 ** i) for i in range(26)]


def test_momentum_on_steady_compounding_growth(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(GROWTH_CLOSES))
    quant = risk_analytics.compute_quant_risk("TEST")
    momentum = next(r for r in quant if r["label"] == "Price Momentum (~3mo)")
    expected = ((1.01 ** 25) - 1) * 100
    assert momentum["value"] == pytest.approx(expected, abs=0.05)


@pytest.mark.parametrize("closes", [[100.0] * 10, []])
def test_too_little_history_returns_empty_not_a_crash(monkeypatch, closes):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(closes))
    assert risk_analytics.compute_quant_risk("TEST") == []
    assert risk_analytics.compute_scenarios("TEST", 10_000, 12) == []


def test_no_history_at_all_returns_empty(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: pd.DataFrame())
    assert risk_analytics.compute_quant_risk("TEST") == []
    assert risk_analytics.compute_scenarios("TEST", 10_000, 12) == []


# ---------------------------------------------------------------------------
# compute_scenarios -- pins the actual bug found and fixed this session
# ---------------------------------------------------------------------------

def test_scenarios_base_case_is_never_the_stocks_own_drift(monkeypatch):
    """Before the fix, Base Case was the stock's own trailing mean return extrapolated
    forward -- a strong recent rally read back as a guaranteed future gain (AAPL showed
    Bear +0.9% / Bull +126% on real data, which is both statistically unreliable and an
    implicit forecast this feature is legally required not to make). Base Case must
    always be exactly 0% regardless of the input series' own drift.
    """
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    scenarios = risk_analytics.compute_scenarios("TEST", 10_000, 12)
    base = next(s for s in scenarios if s["case"] == "base")
    assert base["estReturnPct"] == 0.0
    assert base["estValue"] == 10_000.0
    assert base["gainLoss"] == 0.0


def test_scenarios_bear_and_bull_bracket_base_symmetrically_in_log_space(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    scenarios = risk_analytics.compute_scenarios("TEST", 10_000, 12)
    bear = next(s for s in scenarios if s["case"] == "bear")
    bull = next(s for s in scenarios if s["case"] == "bull")
    assert bear["estReturnPct"] < 0 < bull["estReturnPct"]
    assert bear["gainLoss"] < 0 < bull["gainLoss"]
    # Symmetric in LOG space, not simple-return space -- the bull case's log magnitude
    # equals the bear case's, even though exp() makes the simple-return upside larger.
    assert math.log1p(bull["estReturnPct"] / 100) == pytest.approx(
        -math.log1p(bear["estReturnPct"] / 100), abs=0.01)


def test_scenarios_scale_linearly_with_capital(monkeypatch):
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    at_10k = risk_analytics.compute_scenarios("TEST", 10_000, 12)
    at_20k = risk_analytics.compute_scenarios("TEST", 20_000, 12)
    for a, b in zip(sorted(at_10k, key=lambda s: s["case"]),
                     sorted(at_20k, key=lambda s: s["case"])):
        assert b["estValue"] == pytest.approx(a["estValue"] * 2, rel=0.001)


def test_a_longer_horizon_widens_the_bear_bull_spread(monkeypatch):
    """Volatility scales with sqrt(time), so a 3-year band must be wider than a 3-month one
    for the same stock."""
    monkeypatch.setattr(risk_analytics.yf_client, "fetch_history",
                         lambda *a, **k: _frame(ALTERNATING_CLOSES))
    short = risk_analytics.compute_scenarios("TEST", 10_000, 3)
    long = risk_analytics.compute_scenarios("TEST", 10_000, 36)
    bull_short = next(s for s in short if s["case"] == "bull")["estReturnPct"]
    bull_long = next(s for s in long if s["case"] == "bull")["estReturnPct"]
    assert bull_long > bull_short


# ---------------------------------------------------------------------------
# compute_peer_valuation -- real SIC-ranked peers (server/peers.py), not a fixed P/E band
# ---------------------------------------------------------------------------

def test_peer_valuation_uses_median_pe_of_same_sector_peers():
    """No sec:filings seeded, so SIC lookup is empty for every ticker and ranking falls back
    to its documented last resort: same GICS sector. AAPL's sector is Tech in config.UNIVERSE,
    and only tickers with a seeded market cap are even considered as candidates -- so seeding
    fundamentals for exactly these four real Tech names makes the peer set fully controlled.
    """
    cache.set("fundamentals", {
        "AAPL": {"mc": 3000.0, "pe": 20.0},
        "NVDA": {"mc": 3200.0, "pe": 10.0},
        "MSFT": {"mc": 3100.0, "pe": 20.0},
        "AVGO": {"mc": 900.0, "pe": 30.0},
        "ORCL": {"mc": 400.0, "pe": 40.0},
    })
    result = risk_analytics.compute_peer_valuation("AAPL")
    cache.set("fundamentals", {})

    assert result is not None
    assert result["peerCount"] == 4  # NVDA, MSFT, AVGO, ORCL -- AAPL excludes itself
    assert result["peerMedianPe"] == pytest.approx((20.0 + 30.0) / 2, abs=0.1)


def test_peer_valuation_is_none_below_the_minimum_peer_count():
    cache.set("fundamentals", {
        "AAPL": {"mc": 3000.0, "pe": 20.0},
        "MSFT": {"mc": 3100.0, "pe": 20.0},
    })
    result = risk_analytics.compute_peer_valuation("AAPL")
    cache.set("fundamentals", {})
    assert result is None  # only 1 candidate with a usable P/E, below ANALYSIS_VALUATION_MIN_PEERS


def test_peer_valuation_is_none_for_a_ticker_outside_the_universe():
    assert risk_analytics.compute_peer_valuation("ZZZZNOTREAL") is None


# ---------------------------------------------------------------------------
# compute_scores -- pure function, no mocking needed
# ---------------------------------------------------------------------------

STRONG_RATIOS = [
    {"label": "Net Margin", "value": 25.0, "unit": "%", "group": "profitability"},
    {"label": "Return on Equity", "value": 20.0, "unit": "%", "group": "profitability"},
    {"label": "Current Ratio", "value": 2.0, "unit": "x", "group": "liquidity"},
    {"label": "Debt / EBITDA", "value": 1.0, "unit": "x", "group": "leverage"},
    {"label": "Interest Coverage", "value": 8.0, "unit": "x", "group": "leverage"},
]
STRONG_QUANT = [
    {"label": "Historical Volatility (ann.)", "value": 15.0, "unit": "%"},
    {"label": "Beta (vs. market)", "value": 1.0, "unit": "x"},
    {"label": "Max Drawdown", "value": -10.0, "unit": "%"},
    {"label": "Price Momentum (~3mo)", "value": 5.0, "unit": "%"},
]


def test_strong_fundamentals_score_well():
    scores = risk_analytics.compute_scores(STRONG_QUANT, STRONG_RATIOS, {"pe": 15.0})
    by_key = {s["key"]: s for s in scores}
    assert by_key["financial_strength"]["value"] >= 6
    assert by_key["financial_strength"]["category"] in ("moderate_positive", "strong_positive")
    assert by_key["risk"]["value"] >= 6  # higher = lower risk
    assert by_key["momentum"]["value"] >= 5


def test_no_data_scores_as_none_and_neutral_never_a_fabricated_number():
    scores = risk_analytics.compute_scores([], [], {})
    assert {s["key"] for s in scores} == {"financial_strength", "valuation", "risk", "momentum"}
    for s in scores:
        assert s["value"] is None
        assert s["category"] == "neutral"


def test_valuation_score_reads_pe_when_ratios_are_unavailable():
    scores = risk_analytics.compute_scores([], [], {"pe": 40.0})
    val = next(s for s in scores if s["key"] == "valuation")
    assert val["value"] is not None
    assert val["category"] in ("moderate_negative", "strong_negative")  # expensive P/E
    assert "fixed band" in val["rationale"]  # no peer_valuation passed -> the degraded path


def test_valuation_score_prefers_peer_median_when_available():
    peer_valuation = {"peerMedianPe": 25.0, "peerCount": 4, "sameIndustryCount": 0}
    scores = risk_analytics.compute_scores([], [], {"pe": 20.0}, peer_valuation)
    val = next(s for s in scores if s["key"] == "valuation")
    # ratio = 20/25 = 0.8 (cheaper than peers) -> 5 + (1 - 0.8) * 10 = 7.0
    assert val["value"] == pytest.approx(7.0, abs=0.05)
    assert val["category"] in ("moderate_positive", "strong_positive")
    assert "peer median" in val["rationale"]


def test_valuation_score_reads_more_expensive_than_peers_correctly():
    peer_valuation = {"peerMedianPe": 20.0, "peerCount": 5, "sameIndustryCount": 5}
    scores = risk_analytics.compute_scores([], [], {"pe": 30.0}, peer_valuation)
    val = next(s for s in scores if s["key"] == "valuation")
    # ratio = 30/20 = 1.5 -> 5 + (1 - 1.5) * 10 = 0.0 (clamped floor)
    assert val["value"] == pytest.approx(0.0, abs=0.05)
    assert val["category"] == "strong_negative"
    assert "pricier" in val["rationale"]


@pytest.mark.parametrize("score", [-5.0, 0.0, 3.0, 5.0, 7.0, 9.5, 15.0])
def test_bucket_for_never_returns_outside_its_five_categories(score):
    assert risk_analytics.bucket_for(score) in (
        "strong_positive", "moderate_positive", "neutral",
        "moderate_negative", "strong_negative")
