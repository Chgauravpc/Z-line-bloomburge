"""The tranched debt schedule and its cash sweep.

Two properties carry this model, and both are asserted on the emitted formulas rather than taken
on trust:

  * **Interest is charged on the OPENING balance.** Charging it on the closing balance is circular
    -- interest consumes cash, cash drives the sweep, the sweep sets the closing balance -- and
    Excel would need iterative calculation to settle it. Opening-balance interest makes period n
    depend only on n-1, so the workbook is a chain and every figure in it can be reproduced. A
    regression here would not look like a bug; it would look like a model that quietly needed
    Excel's iteration to agree with itself.
  * **The sweep is capped twice**: by the cash actually available, and by the balance outstanding.
    Dropping either cap lets the schedule repay money it does not have, or more than it owes, and
    the resulting deleveraging looks entirely plausible on the page.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator


def spec(**over):
    s = {
        "model_type": "debt_schedule",
        "company": "Harbour Freight Rail",
        "units": "USD millions",
        "periods": ["FY2025", "FY2026", "FY2027"],
        "sections": {"cash_available": [
            {"label": "Cash from operations less sustaining capex", "values": [200.0, 240.0, 300.0]},
        ]},
        "tranches": [
            {"label": "Revolver", "opening": 100.0, "rate": 0.065, "amortisation": 0.0,
             "priority": 1},
            {"label": "Term Loan B", "opening": 500.0, "rate": 0.075, "amortisation": 0.01,
             "priority": 2},
            {"label": "Senior Notes", "opening": 300.0, "rate": 0.09, "amortisation": 0.0,
             "priority": 3, "sweepable": False},
        ],
        "assumptions": {"minimum_cash": 25.0, "sweep_pct": 1.0},
    }
    s.update(over)
    return s


def build(**over):
    data, summary = modeling.build(spec(**over))
    return openpyxl.load_workbook(io.BytesIO(data)).active, summary, data


def row_of(ws, label):
    for c in ws["A"]:
        if c.value == label:
            return c.row
    raise AssertionError(f"no row labelled {label!r}")


def rows_of(ws, label):
    """Every row with this label -- the per-tranche rows repeat, one block per facility."""
    return [c.row for c in ws["A"] if c.value == label]


OPENING = "  Opening balance"
INTEREST = "  Interest on the opening balance"
MANDATORY = "  Mandatory amortisation"
SWEEP = "  Cash sweep"
CLOSING = "  Closing balance"
POOL = ("Cash available to sweep (after interest, amortisation and minimum cash)")
CHECK = "Check: sweep never exceeds the cash available (must be 0 or less)"


# --- the anti-circularity property --------------------------------------------------------

def test_interest_is_charged_on_the_opening_balance_not_the_closing_one():
    ws, _s, _d = build()
    for opening, interest, closing in zip(rows_of(ws, OPENING), rows_of(ws, INTEREST),
                                          rows_of(ws, CLOSING)):
        for c in ("B", "C", "D"):
            f = ws[f"{c}{interest}"].value
            assert f"{c}{opening}" in f, f"interest must reference the opening balance: {f}"
            assert f"{c}{closing}" not in f, (
                f"interest referencing the closing balance is circular: {f}")


def test_each_period_opens_where_the_last_one_closed():
    ws, _s, _d = build()
    for opening, closing in zip(rows_of(ws, OPENING), rows_of(ws, CLOSING)):
        assert isinstance(ws[f"B{opening}"].value, (int, float)), "period one is the supplied balance"
        assert ws[f"C{opening}"].value == f"=B{closing}"
        assert ws[f"D{opening}"].value == f"=C{closing}"


def test_the_workbook_has_no_circular_reference():
    """The evaluator raises on a cycle, so simply resolving every cell proves the model is a
    chain. A schedule that needed Excel's iteration could not be verified here at all."""
    _ws, _s, data = build()
    ev = evaluator(data)
    for row in ev.ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                ev.value(cell.coordinate)   # raises AssertionError on a cycle


# --- the sweep --------------------------------------------------------------------------

def test_the_sweep_is_capped_by_both_the_cash_pool_and_the_balance_outstanding():
    ws, _s, _d = build()
    revolver_sweep = rows_of(ws, SWEEP)[0]
    f = ws[f"B{revolver_sweep}"].value
    assert f.startswith("=MIN("), f"the sweep must be capped, not just applied: {f}"
    opening, mandatory = rows_of(ws, OPENING)[0], rows_of(ws, MANDATORY)[0]
    assert f"B{opening}-B{mandatory}" in f, "capped by what is left after amortisation"


def test_a_tranche_marked_unsweepable_repays_nothing_early():
    """Senior notes typically cannot be prepaid; the sweep must skip them, not just rank them
    last, or the model shows a repayment the indenture forbids."""
    ws, _s, _d = build()
    notes_sweep = rows_of(ws, SWEEP)[2]
    assert ws[f"B{notes_sweep}"].value == "=0"


def test_the_pool_flows_through_the_tranches_in_priority_order():
    ws, _s, _d = build()
    pool = row_of(ws, POOL)
    after_revolver = row_of(ws, "  Remaining after Revolver")
    after_tlb = row_of(ws, "  Remaining after Term Loan B")
    sweeps = rows_of(ws, SWEEP)
    assert ws[f"B{after_revolver}"].value == f"=B{pool}-B{sweeps[0]}"
    assert ws[f"B{after_tlb}"].value == f"=B{after_revolver}-B{sweeps[1]}"
    # And the second tranche draws on what the first left, not on the original pool.
    assert f"B{after_revolver}" in ws[f"B{sweeps[1]}"].value


def test_tranches_are_ordered_by_priority_not_by_the_order_supplied():
    ws, _s, _d = build(tranches=[
        {"label": "Last in line", "opening": 50.0, "rate": 0.1, "priority": 3},
        {"label": "First in line", "opening": 50.0, "rate": 0.1, "priority": 1},
        {"label": "Second in line", "opening": 50.0, "rate": 0.1, "priority": 2},
    ])
    labels = [c.value for c in ws["A"] if c.value in ("First in line", "Second in line",
                                                      "Last in line")]
    assert labels == ["First in line", "Second in line", "Last in line"]


# --- evaluated arithmetic ---------------------------------------------------------------

def _at(ev, label, c="B"):
    return ev.value(f"{c}{ev.row_for(label)}")


def test_the_first_period_computes_what_it_should():
    """Worked independently: interest 100*6.5% + 500*7.5% + 300*9% = 71.0; mandatory 500*1% = 5.

    The sweep pool is 25 (opening cash, funded at close) + 200 - 71 - 5 - 25 (the minimum to
    retain) = 124. The opening balance and the minimum cancel, so the pool is simply the free cash
    flow. It used to read 99, because the minimum was deducted without the opening balance ever
    being credited -- charging the business for its minimum cash a second time, every period."""
    _ws, _s, data = build()
    ev = evaluator(data)
    assert _at(ev, "Total interest") == pytest.approx(6.5 + 37.5 + 27.0)
    assert _at(ev, "Total mandatory amortisation") == pytest.approx(5.0)
    assert _at(ev, POOL) == pytest.approx(25.0 + 200.0 - 71.0 - 5.0 - 25.0)
    # The revolver (100, first in priority) is repaid in full and 24 of the 124 flows to the TLB.
    assert _at(ev, "Total closing debt") == pytest.approx(100 - 100 + 500 - 5 - 24 + 300)


def test_the_sweep_never_spends_more_than_the_pool():
    _ws, _s, data = build()
    ev = evaluator(data)
    for c in ("B", "C", "D"):
        assert _at(ev, CHECK, c) == pytest.approx(0.0, abs=1e-9)


def test_paying_debt_down_reduces_next_period_interest():
    """The point of a sweep. If interest did not fall, the schedule is not deleveraging."""
    _ws, _s, data = build()
    ev = evaluator(data)
    interest = [_at(ev, "Total interest", c) for c in ("B", "C", "D")]
    closing = [_at(ev, "Total closing debt", c) for c in ("B", "C", "D")]
    assert interest[0] > interest[1] > interest[2]
    assert closing[0] > closing[1] > closing[2]


def test_a_shortfall_sweeps_nothing_rather_than_going_negative():
    """Cash below the minimum plus interest is a missed sweep, not a negative repayment that
    quietly increases the balance."""
    _ws, _s, data = build(sections={"cash_available": [
        {"label": "Cash from operations less sustaining capex", "values": [10.0, 10.0, 10.0]}]})
    ev = evaluator(data)
    assert _at(ev, POOL) == pytest.approx(0.0)
    for c in ("B", "C", "D"):
        assert _at(ev, POOL, c) >= 0.0


def test_amortisation_is_a_share_of_the_original_principal_and_stops_at_zero():
    """A term loan amortises off its face amount. Off the current balance it would slow down as it
    repaid, and it must not push a facility the sweep already cleared into a negative balance."""
    _ws, _s, data = build(
        tranches=[{"label": "Term Loan", "opening": 100.0, "rate": 0.05, "amortisation": 0.5,
                   "priority": 1}],
        sections={"cash_available": [
            {"label": "Cash from operations", "values": [0.0, 0.0, 0.0]}]},
        assumptions={"minimum_cash": 0.0, "sweep_pct": 0.0})
    ev = evaluator(data)
    closing = [_at(ev, CLOSING, c) for c in ("B", "C", "D")]
    # 50% of the original 100 each period: 50, then 0, then nothing left to repay.
    assert closing == pytest.approx([50.0, 0.0, 0.0])


# --- the only literals ------------------------------------------------------------------

def test_the_supplied_terms_are_the_only_literals():
    ws, _s, _d = build()
    allowed = {100.0, 500.0, 300.0,            # opening balances
               0.065, 0.075, 0.09,             # rates
               0.0, 0.01,                      # amortisation shares
               200.0, 240.0, 300.0,            # cash available
               25.0, 1.0}                      # minimum cash, sweep share
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


def test_the_rate_is_an_input_cell_the_reader_can_change():
    """A rate baked into `=B12*0.075` cannot be changed by whoever reviews the model."""
    ws, _s, _d = build()
    rate_row = rows_of(ws, "  Interest rate")[0]
    assert ws[f"B{rate_row}"].value == 0.065
    interest = ws[f"B{rows_of(ws, INTEREST)[0]}"].value
    assert f"$B${rate_row}" in interest, f"interest must reference the rate cell: {interest}"
    assert "0.065" not in interest


# --- validation -------------------------------------------------------------------------

def test_a_schedule_without_tranches_asks_for_them():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(tranches=[]))
    assert any("tranches" in p for p in exc.value.problems)


def test_a_tranche_missing_a_rate_asks_for_it():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(tranches=[{"label": "Term Loan", "opening": 100.0}]))
    assert any("'rate'" in p for p in exc.value.problems)


def test_a_rate_sent_as_a_percentage_is_refused():
    """7.5 rather than 0.075 is a hundredfold error that produces a plausible-looking model."""
    _m, problems = schema.validate(spec(tranches=[
        {"label": "Term Loan", "opening": 100.0, "rate": 7.5, "priority": 1}]))
    assert any("looks like a percentage" in p for p in problems)


def test_a_sweep_share_sent_as_a_percentage_is_refused():
    _m, problems = schema.validate(spec(assumptions={"minimum_cash": 25.0, "sweep_pct": 75}))
    assert any("sweep_pct" in p and "percentage" in p for p in problems)


def test_two_tranches_with_one_name_are_refused():
    _m, problems = schema.validate(spec(tranches=[
        {"label": "Term Loan", "opening": 100.0, "rate": 0.05, "priority": 1},
        {"label": "Term Loan", "opening": 200.0, "rate": 0.07, "priority": 2}]))
    assert any("appears twice" in p for p in problems)


def test_a_negative_opening_balance_is_refused():
    _m, problems = schema.validate(spec(tranches=[
        {"label": "Term Loan", "opening": -100.0, "rate": 0.05, "priority": 1}]))
    assert any("cannot be negative" in p for p in problems)


# --- cash is a balance, not a residual -------------------------------------------------------
#
# It was not being carried: every period charged the business for its minimum cash again, and
# whatever it retained evaporated before the next column. With a partial sweep that leaks the
# unswept free cash flow of every year but the last -- easily 15-25% of exit equity in an LBO,
# and the value-creation bridge still tied because both sides used the same wrong number.

L_OPEN, L_CLOSE = "Cash balance, opening", "Cash balance, closing"


def test_the_opening_balance_is_the_minimum_cash_funded_at_close():
    ev = evaluator(build()[2])
    assert _at(ev, L_OPEN, "B") == pytest.approx(25.0)


def test_each_period_opens_on_the_prior_close():
    ev = evaluator(build(assumptions={"minimum_cash": 25.0, "sweep_pct": 0.5})[2])
    for prev, nxt in (("B", "C"), ("C", "D")):
        assert _at(ev, L_OPEN, nxt) == pytest.approx(_at(ev, L_CLOSE, prev))


def test_a_full_sweep_settles_at_the_minimum_balance():
    """Everything above the floor goes to the lenders, so the balance never grows."""
    ev = evaluator(build()[2])
    for c in ("B", "C", "D"):
        assert _at(ev, L_CLOSE, c) == pytest.approx(25.0)


def test_a_partial_sweep_accumulates_cash_period_on_period():
    """The case the old construction lost entirely."""
    ev = evaluator(build(assumptions={"minimum_cash": 25.0, "sweep_pct": 0.5})[2])
    balances = [_at(ev, L_CLOSE, c) for c in ("B", "C", "D")]
    assert balances == sorted(balances), f"cash must build, got {balances}"
    assert balances[-1] > balances[0] + 100, "and by a material amount, not a rounding drift"


def test_the_minimum_cash_is_charged_once_not_every_period():
    """The specific arithmetic error. With the opening balance credited, the pool is simply the
    period's free cash flow -- the opening minimum and the required minimum cancel."""
    ev = evaluator(build()[2])
    free_cash = 200.0 - 71.0 - 5.0
    assert _at(ev, POOL, "B") == pytest.approx(free_cash)


def test_cash_and_debt_together_account_for_the_period(): 
    """A closing identity rather than a spot check: opening cash plus what the business generated,
    less interest and everything repaid, is the closing balance."""
    ev = evaluator(build(assumptions={"minimum_cash": 25.0, "sweep_pct": 0.5})[2])
    for c in ("B", "C", "D"):
        generated = _at(ev, "Cash from operations less sustaining capex", c)
        expected = (_at(ev, L_OPEN, c) + generated - _at(ev, "Total interest", c)
                    - _at(ev, "Total debt repaid (amortisation and sweep)", c))
        assert _at(ev, L_CLOSE, c) == pytest.approx(expected)


# --- a revolver is a facility, not a term loan ------------------------------------------------
#
# Without a commitment the schedule could only ever repay: a facility entered at zero stayed zero
# forever, and one entered drawn amortised away and never redrew. Mandatory amortisation was paid
# out of cash that might not exist, and a year of negative cash generation simply ran a negative
# balance with nothing flagging it. Revolver availability is the first thing a credit committee
# looks for, and none of it was representable.

BURN = {
    "model_type": "debt_schedule", "company": "Cyclical Co", "units": "USD millions",
    "periods": ["FY2025", "FY2026", "FY2027", "FY2028"],
    "sections": {"cash_available": [
        {"label": "Cash from operations", "values": [-60.0, -40.0, 120.0, 200.0]}]},
    "tranches": [
        {"label": "Revolver", "opening": 0.0, "rate": 0.07, "commitment": 250.0,
         "commitment_fee": 0.005, "priority": 1},
        {"label": "Term Loan B", "opening": 400.0, "rate": 0.08, "amortisation": 0.01,
         "priority": 2}],
    "assumptions": {"minimum_cash": 20.0, "sweep_pct": 1.0},
}


def burn_sheet(**over):
    import copy
    s = copy.deepcopy(BURN)
    for k, v in over.items():
        s[k] = v
    return evaluator(modeling.build(s)[0])


def series(ev, label, cols="BCDE"):
    r = ev.row_for(label)
    return [ev.value(f"{c}{r}") for c in cols]


def test_the_revolver_draws_to_fund_a_cash_burn():
    """The whole point. A facility opened at zero used to stay at zero however short the
    company was."""
    drawn = series(burn_sheet(), "Total revolver drawn")
    assert drawn[0] > 0 and drawn[1] > 0, "it must fund the two loss years"
    assert drawn[2] == pytest.approx(0.0) and drawn[3] == pytest.approx(0.0)


def test_cash_never_goes_below_the_minimum_while_the_facility_has_room():
    ev = burn_sheet()
    for v in series(ev, "Cash balance, closing"):
        assert v == pytest.approx(20.0)


def test_the_revolver_is_repaid_once_the_business_generates_cash():
    """It has to come back DOWN too, or it is just a differently-shaped term loan."""
    undrawn = series(burn_sheet(), "  Undrawn and available")
    assert undrawn[1] < undrawn[0], "drawn further in the second loss year"
    assert undrawn[3] == pytest.approx(250.0), "fully repaid by the end"


def test_the_undrawn_commitment_fee_is_charged_on_what_is_undrawn():
    """Typically 37.5-50bps on the unfunded portion, and it was not representable at all."""
    fees = series(burn_sheet(), "Total commitment fees")
    assert fees[0] == pytest.approx(250.0 * 0.005), "a fully undrawn 250 facility at 50bps"
    assert fees[1] < fees[0], "less undrawn once it has been drawn on"


def test_a_facility_too_small_for_the_burn_flags_a_liquidity_gap():
    """The single most important thing a debt schedule can say -- the period the company runs
    out of money. It used to appear only as a quietly negative cash balance."""
    small = [dict(BURN["tranches"][0], commitment=50.0), BURN["tranches"][1]]
    ev = burn_sheet(tranches=small)
    gap = series(ev, "Check: liquidity gap the revolver could not cover (must be 0)")
    assert gap[0] > 0, "the shortfall exceeds the commitment in the first year"
    assert series(ev, "Total revolver drawn")[0] == pytest.approx(50.0), "capped at the facility"


def test_a_healthy_schedule_reports_no_gap():
    gap = series(burn_sheet(), "Check: liquidity gap the revolver could not cover (must be 0)")
    assert all(v == pytest.approx(0.0) for v in gap)


def test_a_revolver_has_no_scheduled_amortisation():
    """It is repaid by the sweep and redrawn as needed; amortising it would be a term loan."""
    ev = burn_sheet()
    assert series(ev, "Total mandatory amortisation")[0] == pytest.approx(400.0 * 0.01)


def test_a_commitment_below_the_opening_balance_is_refused():
    bad = [dict(BURN["tranches"][0], opening=300.0, commitment=250.0), BURN["tranches"][1]]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(dict(BURN, tranches=bad))
    assert any("opening balance" in p for p in exc.value.problems)


# --- what the sweep actually did, versus what it could have done -------------------------

def _excluded_spec():
    """The live case: a revolver plus a term loan the caller excluded from the sweep. Once the
    revolver is repaid there is nothing left to sweep INTO, so a '100% cash sweep' schedule
    stops repaying anything and the excess piles up in cash."""
    return {
        "model_type": "debt_schedule", "company": "Copperline Industries",
        "units": "USD millions", "periods": ["FY2026", "FY2027", "FY2028"],
        "sections": {"cash_available": [
            {"label": "Cash available", "values": [180.0, 210.0, 240.0]}]},
        "assumptions": {"minimum_cash": 25, "sweep_pct": 1.0},
        "tranches": [
            {"label": "Revolver", "opening": 120, "rate": 0.07, "priority": 1},
            {"label": "Term Loan B", "opening": 600, "rate": 0.09, "amortisation": 0.01,
             "priority": 2, "sweepable": False},
        ],
    }


def test_the_waterfall_reconciles_what_it_applied_against_what_was_available():
    """The sheet used to print 322.6 available to sweep and 6.0 of debt repaid on the same page
    and never connect them, leaving the reader to work out that the difference simply piles up
    in cash. Both figures were right; the omission was the gap between them."""
    from tests.test_modeling_formulas import Evaluator

    data, _ = modeling.build(_excluded_spec())
    wb = openpyxl.load_workbook(io.BytesIO(data))
    ev = Evaluator(wb, wb.active)
    pool = ev.at("Cash available to sweep (after interest, amortisation and minimum cash)", col=4)
    applied = ev.at("Cash sweep applied", col=4)
    unapplied = ev.at("Excess cash no sweepable tranche could take -- accumulates in cash", col=4)
    assert pool == pytest.approx(322.6, abs=0.05)
    assert applied == pytest.approx(0.0)
    assert unapplied == pytest.approx(pool)


def test_the_reconciliation_is_zero_when_the_sweep_can_take_everything():
    """It is a proof, not a warning -- an ordinary schedule shows nothing unapplied."""
    from tests.test_modeling_formulas import Evaluator

    spec = _excluded_spec()
    spec["tranches"][1]["sweepable"] = True
    data, _ = modeling.build(spec)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    ev = Evaluator(wb, wb.active)
    for c in (2, 3, 4):
        assert ev.at("Excess cash no sweepable tranche could take -- accumulates in cash",
                     col=c) == pytest.approx(0.0)


def test_an_excluded_tranche_says_so_in_its_own_heading():
    """Otherwise the only sign is a hardcoded zero four rows down."""
    data, _ = modeling.build(_excluded_spec())
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    heads = [c.value for c in ws["A"] if c.value and str(c.value).startswith("Term Loan B")]
    assert heads == ["Term Loan B  (EXCLUDED from the cash sweep)"]


def test_a_revolver_with_no_commitment_is_reported_as_an_omission():
    """A live run supplied 'a revolver of 120 with a 250 commitment', the commitment never
    reached the spec, and the workbook shipped a fixed 120 balance with nothing anywhere saying
    the facility had gone."""
    _data, summary = modeling.build(_excluded_spec())
    blocks = {o["block"]: o for o in summary["omitted"]}
    assert "revolver facility on 'Revolver'" in blocks
    assert "commitment" in blocks["revolver facility on 'Revolver'"]["needs"]
    assert "cash sweep on 'Term Loan B'" in blocks


def test_a_term_loan_is_not_mistaken_for_a_revolver():
    """The label heuristic must not put a commitment omission on every tranche in every
    schedule, which would make the report noise the reader learns to skip."""
    spec = _excluded_spec()
    spec["tranches"][0] = {"label": "Term Loan A", "opening": 120, "rate": 0.07, "priority": 1}
    _data, summary = modeling.build(spec)
    assert not any("facility" in o["block"] for o in summary["omitted"])


def test_a_commitment_that_did_arrive_reports_nothing():
    spec = _excluded_spec()
    spec["tranches"][0]["commitment"] = 250
    spec["tranches"][1]["sweepable"] = True
    _data, summary = modeling.build(spec)
    assert summary["omitted"] == []


def test_the_summary_names_the_sheets_the_workbook_actually_has():
    """Read off the finished workbook. Without it a live run described a five-sheet workbook --
    Assumptions, Cash Available, Tranches, Debt Schedule, Scenarios -- for a file with one
    sheet: it had nothing truthful to read, so it described the workbook it expected."""
    _data, summary = modeling.build(_excluded_spec())
    assert summary["sheets"] == ["Debt Schedule"]
