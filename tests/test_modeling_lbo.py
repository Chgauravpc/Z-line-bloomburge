"""The leveraged buyout.

An LBO is the model most likely to be believed without being checked -- a plausible IRR is very
persuasive -- so the returns here are computed by evaluating the emitted formulas and comparing
against arithmetic worked independently in this file.

Three properties beyond the arithmetic:

  * **Sponsor equity is a plug**, not an input. If a caller could type it, the sources-and-uses
    would not have to balance, which is the first thing the block is supposed to prove.
  * **The value-creation bridge reconciles.** A bridge that does not add up invites the reader to
    trust an attribution that is quietly missing a piece -- the transaction fees, in the version
    that first came out of this model.
  * **The model is acyclic.** Interest is charged on opening balances, so the workbook is a chain
    of formulas rather than something needing Excel's iterative solve.
"""

import io

import openpyxl
import pytest

from server import modeling
from tests.test_modeling_formulas import sheet as evaluator

# One deal, worked by hand below, used by every arithmetic test.
ENTRY_REVENUE = 1000.0
MARGIN = 0.25
ENTRY_MULTIPLE = 10.0
FEE_PCT = 0.02
GROWTH = 0.07
HOLD = 5
TRANCHES = [
    {"label": "Revolver", "opening": 50.0, "rate": 0.07, "amortisation": 0.0, "priority": 1},
    {"label": "Term Loan B", "opening": 1400.0, "rate": 0.085, "amortisation": 0.01,
     "priority": 2},
    {"label": "Senior Notes", "opening": 600.0, "rate": 0.105, "amortisation": 0.0,
     "priority": 3, "sweepable": False},
]
DEBT_RAISED = sum(t["opening"] for t in TRANCHES)


def spec(**over):
    s = {
        "model_type": "lbo",
        "company": "Harbour Freight Rail",
        "units": "USD millions",
        "periods": ["Entry FY2026"],
        "forecast_periods": [f"FY{2027 + i}" for i in range(HOLD)],
        "sections": {"revenue": [
            {"label": "Intermodal haulage", "values": [800.0]},
            {"label": "Terminal services", "values": [200.0]},
        ]},
        "tranches": [dict(t) for t in TRANCHES],
        "assumptions": {
            "entry_multiple": ENTRY_MULTIPLE, "exit_multiple": ENTRY_MULTIPLE,
            "ebitda_margin": MARGIN, "revenue_growth": GROWTH, "da_pct_revenue": 0.04,
            "capex_pct_revenue": 0.035, "nwc_pct_revenue": 0.01, "tax_rate": 0.25,
            "transaction_fee_pct": FEE_PCT, "minimum_cash": 25.0, "sweep_pct": 1.0,
        },
    }
    s.update(over)
    return s


def build(**over):
    data, summary = modeling.build(spec(**over))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


PRICE = ENTRY_REVENUE * MARGIN * ENTRY_MULTIPLE          # 2500
FEES = PRICE * FEE_PCT                                    # 50
USES = PRICE + FEES                                       # 2550
EQUITY = USES - DEBT_RAISED                               # 500
EXIT_EBITDA = ENTRY_REVENUE * (1 + GROWTH) ** HOLD * MARGIN

SU = "Sources and uses"
EQ = "Sponsor equity (the plug: total uses less debt raised)"
EXIT_EQ = "Equity value at exit"
MOIC = "MOIC (multiple on invested capital)"
IRR = "IRR over the equity cash flow"
VC_TOTAL = "Total value created"
VC_CHECK = "Check: value created less (exit equity - sponsor equity) (must be 0)"


# --- sources and uses -------------------------------------------------------------------

def test_the_purchase_price_is_the_entry_multiple_on_entry_ebitda():
    _ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at("Entry EBITDA (entry revenue x margin)") == pytest.approx(250.0)
    assert ev.at("Purchase price / entry enterprise value") == pytest.approx(PRICE)
    assert ev.at("Total uses") == pytest.approx(USES)


def test_sponsor_equity_is_the_plug_not_an_input():
    """Total uses less the debt raised. A typed equity cheque would let sources and uses disagree."""
    ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at(EQ) == pytest.approx(EQUITY)
    row = next(c.row for c in ws["A"] if c.value == EQ)
    assert str(ws.cell(row, 2).value).startswith("="), "equity must be computed, not supplied"


def test_sources_and_uses_balance():
    _ws, data, _s = build()
    assert evaluator(data).at("Check: sources less uses (must be 0)") == pytest.approx(0.0)


def test_more_debt_means_a_smaller_equity_cheque():
    """The plug has to actually respond, or it is decoration."""
    _ws, data, _s = build()
    base = evaluator(data).at(EQ)
    heavier = [dict(t, opening=t["opening"] * 1.2) for t in TRANCHES]
    _ws2, data2, _s2 = build(tranches=heavier)
    assert evaluator(data2).at(EQ) < base


# --- the projection ---------------------------------------------------------------------

def test_revenue_compounds_off_the_callers_own_entry_lines():
    _ws, data, _s = build()
    ev = evaluator(data)
    rev = ev.row_for("Revenue")
    assert ev.value(f"C{rev}") == pytest.approx(ENTRY_REVENUE * 1.07)
    assert ev.value(f"D{rev}") == pytest.approx(ENTRY_REVENUE * 1.07 ** 2)


def test_the_caller_line_items_survive_into_the_model():
    ws, _d, _s = build()
    got = labels(ws)
    assert "Intermodal haulage" in got and "Terminal services" in got


def test_interest_is_charged_on_opening_debt_so_the_model_stays_acyclic():
    _ws, data, _s = build()
    ev = evaluator(data)
    # Resolving every formula proves there is no cycle: the evaluator raises on one.
    for row in ev.ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                ev.value(cell.coordinate)


def test_a_loss_year_pays_no_cash_tax_rather_than_earning_a_refund():
    """Leverage heavy enough to push pre-tax income negative must not produce a negative tax line
    the sponsor could never actually collect."""
    crushing = [dict(t, opening=t["opening"] * 3) for t in TRANCHES]
    _ws, data, _s = build(tranches=crushing)
    ev = evaluator(data)
    tax = ev.row_for("Less: cash taxes")
    pretax = ev.row_for("Pre-tax income")
    assert ev.value(f"C{pretax}") < 0, "the setup should force a loss year"
    assert ev.value(f"C{tax}") == pytest.approx(0.0)


def test_cash_available_for_debt_service_is_stated_before_interest():
    """The sweep waterfall deducts interest itself; deducting it in CFADS too would charge it
    twice and understate every repayment."""
    _ws, data, _s = build()
    ev = evaluator(data)
    c = "C"
    ebitda = ev.value(f"{c}{ev.row_for('EBITDA')}")
    tax = ev.value(f"{c}{ev.row_for('Less: cash taxes')}")
    capex = ev.value(f"{c}{ev.row_for('Less: capital expenditure')}")
    nwc = ev.value(f"{c}{ev.row_for('Less: increase in net working capital')}")
    cfads = ev.value(f"{c}{ev.row_for('Cash available for debt service')}")
    assert cfads == pytest.approx(ebitda + tax + capex + nwc)


# --- exit and returns -------------------------------------------------------------------

def test_the_exit_uses_the_final_year_ebitda_and_the_exit_multiple():
    _ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at("Exit-year EBITDA") == pytest.approx(EXIT_EBITDA)
    assert ev.at("Exit enterprise value (exit multiple x exit EBITDA)") == pytest.approx(
        EXIT_EBITDA * ENTRY_MULTIPLE)


def test_moic_and_irr_are_consistent_with_each_other():
    """Both describe the same two cash flows, so they have to agree: an IRR of r over n years on a
    single entry and exit implies MOIC = (1+r)^n."""
    _ws, data, _s = build()
    ev = evaluator(data)
    moic, irr = ev.at(MOIC), ev.at(IRR)
    assert moic == pytest.approx(ev.at(EXIT_EQ) / EQUITY)
    assert (1 + irr) ** HOLD == pytest.approx(moic, rel=1e-4)


def test_the_returns_land_where_a_deal_like_this_should():
    """Not a tautology check -- a guard against arithmetic that is self-consistent but absurd. A
    5-year hold at 7% growth on 8x leverage belongs in the low-to-mid twenties."""
    _ws, data, _s = build()
    ev = evaluator(data)
    assert 1.5 < ev.at(MOIC) < 6.0
    assert 0.10 < ev.at(IRR) < 0.50


def test_a_higher_exit_multiple_raises_the_return():
    _ws, data, _s = build()
    base = evaluator(data).at(MOIC)
    up = spec()
    up["assumptions"]["exit_multiple"] = ENTRY_MULTIPLE + 1
    data2, _ = modeling.build(up)
    assert evaluator(data2).at(MOIC) > base


# --- the value creation bridge ----------------------------------------------------------

def test_the_bridge_reconciles_to_the_equity_actually_created():
    """The first version of this model omitted transaction fees and was out by exactly 50 -- the
    fee. A bridge that does not add up is worse than no bridge."""
    _ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at(VC_CHECK) == pytest.approx(0.0, abs=1e-6)
    assert ev.at(VC_TOTAL) == pytest.approx(ev.at(EXIT_EQ) - EQUITY)


def test_no_multiple_expansion_when_entry_and_exit_multiples_match():
    _ws, data, _s = build()
    assert evaluator(data).at(
        "  from multiple expansion (on exit EBITDA)") == pytest.approx(0.0)


def test_multiple_expansion_is_attributed_when_the_exit_multiple_is_higher():
    up = spec()
    up["assumptions"]["exit_multiple"] = ENTRY_MULTIPLE + 1
    data, _ = modeling.build(up)
    ev = evaluator(data)
    assert ev.at("  from multiple expansion (on exit EBITDA)") == pytest.approx(EXIT_EBITDA)
    assert ev.at(VC_CHECK) == pytest.approx(0.0, abs=1e-6)


def test_deleveraging_shows_up_as_value_created():
    _ws, data, _s = build()
    assert evaluator(data).at("  from debt paydown and retained cash") > 0


# --- literals and validation ------------------------------------------------------------

def test_the_only_literals_are_the_supplied_figures_and_assumptions():
    ws, _d, _s = build()
    allowed = {800.0, 200.0} | {t["opening"] for t in TRANCHES} | {
        t["rate"] for t in TRANCHES} | {t["amortisation"] for t in TRANCHES} | {
        ENTRY_MULTIPLE, MARGIN, GROWTH, 0.04, 0.035, 0.01, 0.25, FEE_PCT, 25.0, 1.0, 0.0}
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


def test_an_lbo_needs_a_holding_period():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(forecast_periods=[]))
    assert any("forecast_periods" in p for p in exc.value.problems)


def test_a_single_year_hold_is_refused():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(forecast_periods=["FY2027"]))
    assert any("at least two holding periods" in p for p in exc.value.problems)


def test_an_lbo_needs_a_debt_structure():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(tranches=[]))
    assert any("tranches" in p for p in exc.value.problems)


def test_the_tranche_checks_apply_to_an_lbo_too():
    """The same percentage-versus-fraction trap the standalone schedule guards against."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(tranches=[dict(TRANCHES[0], rate=8.5)]))
    assert any("looks like a percentage" in p for p in exc.value.problems)


def test_a_missing_assumption_is_asked_for_not_assumed():
    s = spec()
    del s["assumptions"]["exit_multiple"]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("exit_multiple" in p for p in exc.value.problems)
