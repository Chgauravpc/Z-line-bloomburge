"""Ratio analysis.

Every ratio is checked by EVALUATING the emitted formula against arithmetic worked independently
here, because a ratio sheet is exactly where a plausible-looking wrong number does the most damage:
nobody re-derives a printed ROIC.

Two behaviours matter as much as the arithmetic:

  * A ratio whose drivers the filing does not provide is **absent**, not zero. A bank reports no
    cost of revenue and no classified balance sheet, so its margins and liquidity ratios cannot be
    computed -- and a sheet showing 0.0 for them would be read as "no margin" rather than "not
    disclosed".
  * Divisions are guarded. A company with no debt reports no interest expense, so a zero
    denominator is ordinary, and `#DIV/0!` down a column reads as a broken model.
"""

import io
import json

import openpyxl
import pytest

from server import modeling
from server.cache import cache
from server.modeling import schema, store
from server.routers import model_copilot as mc
from tests.test_modeling_formulas import sheet as evaluator

# One coherent set of figures, used by every arithmetic test below so the expected values can be
# worked by hand once.
FIGURES = {
    "revenue": 1000.0, "cogs": 600.0, "ebitda": 250.0, "operatingIncome": 200.0,
    "interestExpense": 20.0, "pretaxIncome": 180.0, "taxExpense": 45.0, "netIncome": 135.0,
    "assets": 2000.0, "currentAssets": 500.0, "inventory": 150.0, "receivables": 200.0,
    "payables": 120.0, "currentLiabilities": 400.0, "totalDebt": 600.0, "cash": 100.0,
    "equity": 900.0,
}


def spec(drivers=None, periods=("FY2025",), **over):
    d = {k: [v] * len(periods) for k, v in (FIGURES if drivers is None else drivers).items()}
    s = {"model_type": "ratios", "company": "Northern Grid Co", "units": "USD millions",
         "periods": list(periods), "drivers": d}
    s.update(over)
    return s


def build(**kw):
    data, _summary = modeling.build(spec(**kw))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


# --- the arithmetic ---------------------------------------------------------------------

EXPECTED = {
    "Gross margin": (1000 - 600) / 1000,
    "EBITDA margin": 250 / 1000,
    "Net margin": 135 / 1000,
    "Return on equity (ROE, period-end equity)": 135 / 900,
    "Return on assets (ROA, period-end assets)": 135 / 2000,
    "Effective tax rate": 45 / 180,
    "NOPAT (EBIT x (1 - effective tax rate))": 200 * (1 - 45 / 180),
    "Invested capital (debt + equity - cash)": 600 + 900 - 100,
    "Return on invested capital (ROIC, period-end capital)": (200 * (1 - 45 / 180)) / (600 + 900 - 100),
    "Current ratio": 500 / 400,
    "Quick ratio (excluding inventory)": (500 - 150) / 400,
    "Gross debt / EBITDA": 600 / 250,
    "Debt / equity": 600 / 900,
    "Interest coverage (EBIT / interest)": 200 / 20,
    "Days sales outstanding (DSO)": 200 / 1000 * 365,
    "Days inventory outstanding (DIO)": 150 / 600 * 365,
    "Days payable outstanding (DPO)": 120 / 600 * 365,
    "Cash conversion cycle (DSO + DIO - DPO)": 200 / 1000 * 365 + 150 / 600 * 365 - 120 / 600 * 365,
    "Net working capital": 500 - 400,
}


@pytest.mark.parametrize("label,expected", sorted(EXPECTED.items()))
def test_each_ratio_computes_what_it_should(label, expected):
    _ws, data = build()
    assert evaluator(data).at(label) == pytest.approx(expected)


def test_every_ratio_is_a_formula_not_a_computed_value():
    ws, _d = build()
    for label in EXPECTED:
        r = next(c.row for c in ws["A"] if c.value == label)
        v = ws.cell(r, 2).value
        assert isinstance(v, str) and v.startswith("="), f"{label} = {v!r}"


def test_the_supplied_figures_are_the_only_literals():
    ws, _d = build()
    supplied = set(FIGURES.values())
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in supplied, f"unexplained literal {c.value} at {c.coordinate}"


def test_roic_shows_its_working_rather_than_burying_it():
    """An ROIC with no visible tax rate or invested capital cannot be argued with."""
    ws, _d = build()
    got = labels(ws)
    assert "Effective tax rate" in got
    assert "NOPAT (EBIT x (1 - effective tax rate))" in got
    assert "Invested capital (debt + equity - cash)" in got


def test_a_ratio_can_depend_on_an_earlier_ratio():
    """ROIC needs NOPAT, and the cash conversion cycle needs DSO, DIO and DPO -- all computed on
    the same sheet, so availability is planned per group before anything is written."""
    ws, _d = build()
    ccc_row = next(c.row for c in ws["A"]
                   if c.value == "Cash conversion cycle (DSO + DIO - DPO)")
    dso_row = next(c.row for c in ws["A"] if c.value == "Days sales outstanding (DSO)")
    assert f"B{dso_row}" in ws.cell(ccc_row, 2).value


# --- honest gaps -------------------------------------------------------------------------

def test_a_bank_shaped_filing_omits_the_ratios_it_cannot_support():
    """No cost of revenue and no classified balance sheet. Showing 0.0 for a gross margin would
    read as "no margin" rather than "not disclosed"."""
    bank = {k: v for k, v in FIGURES.items()
            if k not in ("cogs", "grossProfit", "currentAssets", "currentLiabilities",
                         "inventory", "receivables", "payables")}
    ws, _d = build(drivers=bank)
    got = labels(ws)
    for absent in ("Gross margin", "Current ratio", "Quick ratio (excluding inventory)",
                   "Days sales outstanding (DSO)", "Days inventory outstanding (DIO)",
                   "Cash conversion cycle (DSO + DIO - DPO)", "Net working capital"):
        assert absent not in got, f"{absent} cannot be computed and must not appear"
    # What the filing does support is still there.
    for present in ("EBITDA margin", "Return on equity (ROE, period-end equity)", "Gross debt / EBITDA",
                    "Interest coverage (EBIT / interest)"):
        assert present in got


def test_gross_margin_is_derived_from_cost_of_revenue_when_no_gross_profit_is_filed():
    """Walmart files cost of revenue but no gross profit line. The margin is derivable, so leaving
    it blank would be a gap of our own making."""
    no_gp = {k: v for k, v in FIGURES.items() if k != "grossProfit"}
    ws, data = build(drivers=no_gp)
    assert "Gross margin" in labels(ws)
    assert evaluator(data).at("Gross margin") == pytest.approx((1000 - 600) / 1000)


def test_a_filed_gross_profit_is_preferred_over_deriving_one():
    """When the filing states gross profit, use it -- revenue minus cost of revenue can differ
    from the reported line, and the reported line is the one an auditor will check."""
    figures = dict(FIGURES, grossProfit=380.0)   # deliberately not 1000 - 600
    _ws, data = build(drivers=figures)
    assert evaluator(data).at("Gross margin") == pytest.approx(380 / 1000)


# --- guarded division --------------------------------------------------------------------

def test_a_zero_denominator_reads_nm_rather_than_a_division_error():
    """A company with no debt reports no interest expense. That is ordinary, not exceptional."""
    debt_free = dict(FIGURES, interestExpense=0.0, totalDebt=0.0)
    _ws, data = build(drivers=debt_free)
    assert evaluator(data).at("Interest coverage (EBIT / interest)") == "n/m"


def test_the_guard_tests_the_denominator_itself_not_a_scaled_version_of_it():
    """DSO is receivables/revenue*365. A guard inferred from the last division would test
    `revenue*365`, which is a different expression that happens to be zero at the same time --
    right by luck, and wrong the moment a ratio's tail is an addition."""
    ws, _d = build()
    dso = next(c.row for c in ws["A"] if c.value == "Days sales outstanding (DSO)")
    revenue = next(c.row for c in ws["A"] if c.value == "Revenue")
    assert ws.cell(dso, 2).value.startswith(f'=IF(B{revenue}=0,')


# --- multiple periods --------------------------------------------------------------------

def test_each_period_gets_its_own_formulas():
    ws, data = build(periods=("FY2024", "FY2025"))
    row = next(c.row for c in ws["A"] if c.value == "Net margin")
    assert ws.cell(row, 2).value.count("B") >= 1
    assert "C" in ws.cell(row, 3).value
    ev = evaluator(data)
    assert ev.value(f"C{row}") == pytest.approx(135 / 1000)


# --- validation --------------------------------------------------------------------------

def test_a_spec_with_no_drivers_asks_for_them():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(drivers={}))
    assert any("drivers" in p for p in exc.value.problems)


def test_a_driver_short_of_a_period_is_refused():
    """A short list would shift figures quietly into the wrong column."""
    s = spec(periods=("FY2024", "FY2025"))
    s["drivers"]["revenue"] = [1000.0]
    _m, problems = schema.validate(s)
    assert any("revenue" in p and "values for" in p for p in problems)


def test_an_unknown_driver_is_named_rather_than_ignored():
    s = spec()
    s["drivers"]["ebida"] = [100.0]        # a plausible typo
    _m, problems = schema.validate(s)
    assert any("ebida" in p for p in problems)


def test_a_non_numeric_driver_is_refused():
    s = spec()
    s["drivers"]["revenue"] = ["1,000"]
    _m, problems = schema.validate(s)
    assert any("must hold numbers" in p for p in problems)


# --- the router tool ---------------------------------------------------------------------

@pytest.fixture
def seeded():
    cache.set("sec:facts", {"NGC": {
        "revAnnual": 1.0e9, "cogs": 6.0e8, "ebitda": 2.5e8, "operatingIncome": 2.0e8,
        "interestExpense": 2.0e7, "pretaxIncome": 1.8e8, "taxExpense": 4.5e7,
        "netIncomeAnnual": 1.35e8, "assets": 2.0e9, "currentAssets": 5.0e8,
        "inventory": 1.5e8, "receivables": 2.0e8, "payables": 1.2e8,
        "currentLiabilities": 4.0e8, "equity": 9.0e8, "totalDebt": 6.0e8, "cash": 1.0e8,
        "asOf": "2025-12-31", "sources": {"revAnnual": {"tag": "Revenues", "form": "10-K"}},
    }, "BANK": {
        "revAnnual": 5.0e9, "netIncomeAnnual": 1.0e9, "assets": 4.0e10, "equity": 3.0e9,
        "totalDebt": 8.0e9, "cash": 2.0e9, "operatingIncome": None,
        "asOf": "2025-12-31", "sources": {},
    }})
    store.workbooks.clear()
    yield
    cache.set("sec:facts", {})
    store.workbooks.clear()


def test_the_tool_assembles_from_a_ticker_alone(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_ratios(session, "ngc"))
    assert out["status"].startswith("ratio sheet built")
    assert out["asOf"] == "2025-12-31"
    assert session.download["filename"].endswith(".xlsx")
    assert store.workbooks.get(session.download["token"], owner=session.owner_id)["data"][:2] == b"PK"


def test_the_tool_converts_to_millions_so_a_ratio_is_not_scaled_by_a_million(seeded):
    session = mc.Session(None)
    mc._build_ratios(session, "NGC")
    data = store.workbooks.get(session.download["token"], owner=session.owner_id)["data"]
    # Revenue of 1.0e9 absolute becomes 1,000 in millions; the margin is unit-free either way,
    # but net working capital is not, and would read as 100,000,000 rather than 100.
    assert evaluator(data).at("Net working capital") == pytest.approx(100.0)


def test_the_tool_reports_which_drivers_the_filing_did_not_provide(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_ratios(session, "BANK"))
    missing = out["driversTheFilingDoesNotProvide"]
    assert "cogs" in missing and "currentAssets" in missing
    assert "a bank reports no cost of revenue" in out["note"]


def test_the_tool_refuses_a_ticker_with_no_filings(seeded, monkeypatch):
    monkeypatch.setattr("server.sec_client.memoized", lambda *a, **k: {})
    session = mc.Session(None)
    out = mc._build_ratios(session, "ZZZZ")
    assert "no SEC financial data" in out
    assert "do not supply your own" in out
    assert session.download is None


# --- return ratios pair a flow with an AVERAGE balance ---------------------------------------
#
# A return ratio divides a full year of income by a stock measured at one instant, so the
# denominator belongs on an average. Using the closing balance understates ROE for a company that
# grew its book value and overstates it after a buyback -- on a live probe Apple's equity moved
# 62% in a single year, which puts ROE about a quarter out.

PRIORS = {"assetsPrior": 1800.0, "equityPrior": 700.0,
          "totalDebtPrior": 500.0, "cashPrior": 80.0}


def _with_priors(**over):
    return build(drivers=dict(FIGURES, **PRIORS, **over))


def test_the_average_variant_is_used_when_a_prior_balance_exists():
    ws, data = _with_priors()
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "Return on equity (ROE, average equity)" in labels
    assert "Return on equity (ROE, period-end equity)" not in labels


def test_roe_divides_by_the_average_of_the_two_balances():
    _ws, data = _with_priors()
    ev = evaluator(data)
    expected = FIGURES["netIncome"] / ((FIGURES["equity"] + PRIORS["equityPrior"]) / 2)
    assert ev.at("Return on equity (ROE, average equity)") == pytest.approx(expected)


def test_roa_and_roic_average_too():
    _ws, data = _with_priors()
    ev = evaluator(data)
    assert ev.at("Return on assets (ROA, average assets)") == pytest.approx(
        FIGURES["netIncome"] / ((FIGURES["assets"] + PRIORS["assetsPrior"]) / 2))
    assert ev.at("Return on invested capital (ROIC, average capital)") > 0


def test_it_falls_back_to_period_end_and_says_so():
    """Absent a prior balance the ratio is still worth having -- but the label has to stop
    claiming an average it did not compute."""
    ws, _data = build()
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "Return on equity (ROE, period-end equity)" in labels
    assert "Return on equity (ROE, average equity)" not in labels


def test_leverage_is_reported_net_as_well_as_gross():
    """Net debt / EBITDA is what every credit committee, covenant and rating agency quotes;
    gross alone reads a turn or two higher than the number in the issuer's own credit deck."""
    _ws, data = build()
    ev = evaluator(data)
    gross = ev.at("Gross debt / EBITDA")
    net = ev.at("Net debt / EBITDA")
    assert net < gross
    assert net == pytest.approx(
        (FIGURES["totalDebt"] - FIGURES["cash"]) / FIGURES["ebitda"])


def test_a_negatively_tagged_interest_expense_does_not_invert_coverage():
    """Filers tag interest expense with inconsistent sign, and a negative coverage ratio is
    meaningless -- it reads as a broken model rather than as a sign convention."""
    _ws, data = build(drivers=dict(FIGURES,
                                   interestExpense=-FIGURES["interestExpense"]))
    assert evaluator(data).at("Interest coverage (EBIT / interest)") > 0
