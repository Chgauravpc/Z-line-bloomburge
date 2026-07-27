"""The cost-of-capital build.

WACC is the most contested input in a DCF and the one most often simply asserted. Deriving it on
the sheet means a reader can disagree with the risk-free rate, the beta or the weights instead of
just distrusting the answer.

Two properties beyond the arithmetic:

  * **Both paths share one cell.** Whether WACC was supplied or derived, the discount factors, the
    Gordon terminal value and the sensitivity grid all reference the same place. If the grid kept
    pointing at a now-unused assumption cell, it would perturb a rate the model no longer uses --
    and still look entirely plausible.
  * **All six components or none.** A partial set would discount at a rate assembled from some
    inputs and some defaults, which is worse than asking.
"""

import io
import json

import openpyxl
import pytest

from server import modeling
from server.cache import cache
from server.modeling import schema
from server.routers import model_copilot as mc
from tests.test_modeling_formulas import sheet as evaluator

RF, ERP, BETA, COD = 0.042, 0.055, 1.1, 0.06
EQUITY, DEBT, TAX = 8000.0, 2000.0, 0.25

# Worked by hand: CAPM 4.2% + 1.1 x 5.5% = 10.25%; after-tax debt 6% x 0.75 = 4.5%;
# weights 80/20; WACC = 0.8 x 10.25% + 0.2 x 4.5% = 9.10%.
COST_OF_EQUITY = RF + BETA * ERP
AFTER_TAX_COD = COD * (1 - TAX)
WACC = 0.8 * COST_OF_EQUITY + 0.2 * AFTER_TAX_COD

COE_LABEL = "Cost of equity (CAPM: risk-free + beta x equity risk premium)"
COD_LABEL = "After-tax cost of debt (cost of debt x (1 - tax rate))"
WACC_LABEL = "WACC (weighted average cost of capital)"
WEIGHT_CHECK = "Check: weights sum to 1 (must be 0)"


def spec(**over):
    s = {
        "model_type": "dcf",
        "company": "Northern Grid Co",
        "units": "USD millions",
        "periods": ["FY2025"],
        "forecast_periods": ["FY2026", "FY2027", "FY2028"],
        "sections": {"revenue": [{"label": "Turbine capacity payments", "values": [1000.0]}]},
        "assumptions": {
            "ebit_margin": 0.20, "tax_rate": TAX, "revenue_growth": 0.05,
            "da_pct_revenue": 0.04, "capex_pct_revenue": 0.03, "nwc_pct_revenue": 0.01,
            "terminal_growth": 0.02, "net_debt": 500.0, "shares_outstanding": 100.0,
            "risk_free_rate": RF, "equity_risk_premium": ERP, "beta": BETA,
            "cost_of_debt": COD, "market_equity": EQUITY, "market_debt": DEBT,
        },
    }
    s["assumptions"].update(over.pop("assumptions", {}))
    s.update(over)
    return s


def direct_spec(wacc=0.09):
    """The override path: a WACC typed in, with no components."""
    s = spec()
    for k in schema.WACC_COMPONENTS:
        del s["assumptions"][k]
    s["assumptions"]["wacc"] = wacc
    return s


def build(s):
    data, _summary = modeling.build(s)
    return openpyxl.load_workbook(io.BytesIO(data)).active, data


# --- the derivation ---------------------------------------------------------------------

def test_capm_and_wacc_compute_what_they_should():
    _ws, data = build(spec())
    ev = evaluator(data)
    assert ev.at(COE_LABEL) == pytest.approx(COST_OF_EQUITY)
    assert ev.at(COD_LABEL) == pytest.approx(AFTER_TAX_COD)
    assert ev.at("  equity weight") == pytest.approx(0.8)
    assert ev.at("  debt weight") == pytest.approx(0.2)
    assert ev.at(WACC_LABEL) == pytest.approx(WACC)


def test_the_weights_are_shown_to_be_a_partition():
    """Two numbers that happen to look right are not a partition; the check proves it."""
    _ws, data = build(spec())
    assert evaluator(data).at(WEIGHT_CHECK) == pytest.approx(0.0, abs=1e-12)


def test_every_step_is_a_formula_so_it_can_be_argued_with():
    ws, _d = build(spec())
    for label in (COE_LABEL, COD_LABEL, "  equity weight", "  debt weight", WACC_LABEL):
        row = next(c.row for c in ws["A"] if c.value == label)
        v = ws.cell(row, 2).value
        assert isinstance(v, str) and v.startswith("="), f"{label} = {v!r}"


def test_the_cost_of_debt_is_taxed_because_interest_is_deductible():
    """A pre-tax cost of debt in the weighting overstates WACC and undervalues the company."""
    _ws, data = build(spec())
    ev = evaluator(data)
    assert ev.at(COD_LABEL) < COD
    assert ev.at(COD_LABEL) == pytest.approx(COD * (1 - TAX))


def test_a_higher_beta_raises_the_discount_rate_and_lowers_the_value():
    _ws, data = build(spec())
    base = evaluator(data)
    _ws2, data2 = build(spec(assumptions={"beta": BETA * 2}))
    riskier = evaluator(data2)
    assert riskier.at(WACC_LABEL) > base.at(WACC_LABEL)
    assert riskier.at("Implied value per share") < base.at("Implied value per share")


def test_more_debt_in_the_structure_lowers_wacc_at_these_inputs():
    """Cheap after-tax debt weighted more heavily pulls WACC down -- the mechanical result, and
    worth pinning so a sign error in the weighting cannot hide."""
    _ws, data = build(spec())
    base = evaluator(data).at(WACC_LABEL)
    _ws2, data2 = build(spec(assumptions={"market_equity": 5000.0, "market_debt": 5000.0}))
    assert evaluator(data2).at(WACC_LABEL) < base


# --- one rate, shared by everything that discounts --------------------------------------

def test_the_discount_factor_references_the_derived_cell():
    ws, _d = build(spec())
    wacc_row = next(c.row for c in ws["A"] if c.value == WACC_LABEL)
    df_row = next(c.row for c in ws["A"] if c.value == "Discount factor")
    assert f"$B${wacc_row}" in ws.cell(df_row, 3).value


def test_the_sensitivity_grid_perturbs_the_derived_cell_not_a_stale_assumption():
    """The subtle failure this guards: the grid kept pointing at the `wacc` assumption cell, which
    is empty on the derived path. It would have perturbed a rate the model does not use, and the
    output would still have looked like a sensitivity table."""
    ws, _d = build(spec())
    wacc_row = next(c.row for c in ws["A"] if c.value == WACC_LABEL)
    perturbations = [c.value for c in ws["A"]
                     if isinstance(c.value, str) and c.value.startswith("=$B$")]
    assert perturbations, "the grid should perturb the rate in its row labels"
    assert all(f"$B${wacc_row}" in p for p in perturbations)


def test_the_terminal_value_discounts_at_the_same_rate():
    ws, _d = build(spec())
    wacc_row = next(c.row for c in ws["A"] if c.value == WACC_LABEL)
    tv_row = next(c.row for c in ws["A"] if c.value == "Terminal value (Gordon growth)")
    assert f"$B${wacc_row}" in ws.cell(tv_row, 2).value


# --- the override path ------------------------------------------------------------------

def test_a_supplied_wacc_skips_the_build_entirely():
    ws, data = build(direct_spec())
    assert not any(c.value == "COST OF CAPITAL" for c in ws["A"])
    assert not any(c.value == WACC_LABEL for c in ws["A"])
    # And still values the company.
    assert evaluator(data).at("Implied value per share") > 0


def test_a_supplied_wacc_is_what_gets_discounted_at():
    ws, _d = build(direct_spec(wacc=0.09))
    assumption_row = next(c.row for c in ws["A"]
                          if c.value == "WACC (discount rate)")
    df_row = next(c.row for c in ws["A"] if c.value == "Discount factor")
    assert f"$B${assumption_row}" in ws.cell(df_row, 3).value


def test_the_two_paths_agree_when_they_describe_the_same_rate():
    """A derived 9.1% and a typed 9.1% must value the company identically, or one path is wrong."""
    _ws, derived = build(spec())
    _ws2, typed = build(direct_spec(wacc=WACC))
    assert evaluator(derived).at("Implied value per share") == pytest.approx(
        evaluator(typed).at("Implied value per share"), rel=1e-9)


# --- validation -------------------------------------------------------------------------

def test_neither_a_wacc_nor_its_components_is_refused():
    s = spec()
    for k in schema.WACC_COMPONENTS:
        del s["assumptions"][k]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("a discount rate" in p for p in exc.value.problems)


def test_a_partial_component_set_names_what_is_missing():
    """Half a build would discount at a rate assembled from some inputs and some guesses."""
    s = spec()
    del s["assumptions"]["beta"]
    del s["assumptions"]["market_debt"]
    _m, problems = schema.validate(s)
    assert any("beta" in p and "market_debt" in p for p in problems)
    assert any("some inputs and some guesses" in p for p in problems)


def test_a_supplied_wacc_needs_no_components():
    _m, problems = schema.validate(direct_spec())
    assert problems == []


# --- the reference tool -----------------------------------------------------------------

@pytest.fixture
def seeded():
    cache.set("fundamentals", {"NGC": {"mc": 8.0, "beta": 1.1}})
    cache.set("sec:facts", {"NGC": {"totalDebt": 2.0e9, "interestExpense": 1.2e8}})
    cache.set("yield:10Y", 4.2)
    yield
    cache.set("fundamentals", {})
    cache.set("sec:facts", {})
    cache.set("yield:10Y", None)


def test_the_tool_reports_the_terminal_figures_with_their_sources(seeded):
    out = json.loads(mc._get_cost_of_capital("ngc"))
    assert out["beta"] == 1.1
    assert out["riskFreeRate"] == pytest.approx(0.042), "a 4.2% yield must arrive as a decimal"
    assert out["marketEquity"] == pytest.approx(8000.0), "billions -> millions"
    assert out["marketDebt"] == pytest.approx(2000.0)
    assert "10-year Treasury" in out["riskFreeSource"]
    assert "yfinance" in out["betaSource"]


def test_the_tool_implies_a_cost_of_debt_from_the_filing(seeded):
    """120m of interest on 2,000m of debt is 6%, and the note says it is an average not a marginal
    rate -- a distinction that matters and that a bare 6% would hide."""
    out = json.loads(mc._get_cost_of_capital("NGC"))
    assert out["impliedCostOfDebt"] == pytest.approx(0.06)
    assert "not a marginal one" in out["impliedCostOfDebtSource"]


def test_the_tool_does_not_invent_an_equity_risk_premium(seeded):
    """A house view is not something the terminal can know, and guessing one is exactly the failure
    the whole engine is built to prevent."""
    out = json.loads(mc._get_cost_of_capital("NGC"))
    assert "equityRiskPremium" not in out
    assert "ask the user for it" in out["note"]


def test_the_tool_reports_nulls_rather_than_guesses_when_nothing_is_cached():
    cache.set("fundamentals", {})
    cache.set("sec:facts", {})
    cache.set("yield:10Y", None)
    out = json.loads(mc._get_cost_of_capital("ZZZZ"))
    assert out["beta"] is None and out["riskFreeRate"] is None
    assert out["impliedCostOfDebt"] is None
