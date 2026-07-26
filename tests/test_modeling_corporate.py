"""The corporate-finance trio: debt capacity, a 13-week cash flow, and budget variance.

Each has one property that carries it, and each is the thing that would be silently wrong if the
model were built carelessly:

  * **Debt capacity takes the tighter covenant**, not the friendlier one. Room on leverage means
    nothing if coverage is already at its limit.
  * **A 13-week cash flow is about the low point**, not the total. A company can end the quarter
    comfortably and still miss payroll in week nine.
  * **A variance on a cost line flips.** Spending less than budget is favourable; a signed variance
    with no sense of direction calls overspending a positive result on every expense row.
"""

import io

import openpyxl
import pytest

from server import config, modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator


def build(spec):
    data, _summary = modeling.build(spec)
    return openpyxl.load_workbook(io.BytesIO(data)).active, data


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


# =========================================================================================
# Debt capacity and covenant headroom
# =========================================================================================

CREDIT = {"ebitda": 1000.0, "ebit": 700.0, "existing_debt": 2500.0, "existing_interest": 150.0,
          "cash": 200.0, "marginal_rate": 0.07, "max_leverage": 4.0, "min_coverage": 3.0}

# Worked by hand: net debt 2,300, so leverage allows 4 x 1,000 - 2,300 = 1,700 more.
# Coverage allows interest up to 700 / 3 = 233.3, i.e. 83.3 more, which at 7% is 1,190.5 of debt.
# Coverage is tighter, so that is the answer.
LEV_CAPACITY = 4.0 * 1000.0 - (2500.0 - 200.0)
COV_CAPACITY = (700.0 / 3.0 - 150.0) / 0.07


def credit_spec(**over):
    s = {"model_type": "credit_capacity", "company": "Northern Grid Co", "units": "USD millions",
         "assumptions": dict(CREDIT)}
    s["assumptions"].update(over)
    return s


def test_capacity_is_the_tighter_of_the_two_covenants():
    """The load-bearing behaviour. Reporting the leverage answer alone would overstate capacity by
    about 500 here -- wrong in the direction that gets a company into breach."""
    _ws, data = build(credit_spec())
    ev = evaluator(data)
    assert ev.at("  incremental debt available") == pytest.approx(LEV_CAPACITY)
    assert ev.at("Incremental debt capacity (the tighter test)") == pytest.approx(
        min(LEV_CAPACITY, COV_CAPACITY))
    assert COV_CAPACITY < LEV_CAPACITY, "the fixture should make coverage the binding test"


def test_the_binding_covenant_is_named():
    """Which lever to pull -- grow EBITDA or refinance cheaper -- matters more than the number."""
    _ws, data = build(credit_spec())
    assert evaluator(data).at("Binding covenant") == "interest coverage"


def test_the_binding_covenant_switches_when_leverage_is_the_constraint():
    _ws, data = build(credit_spec(existing_debt=4000.0, existing_interest=60.0))
    ev = evaluator(data)
    assert ev.at("Binding covenant") == "leverage"


def test_todays_ratios_are_computed_from_the_supplied_figures():
    _ws, data = build(credit_spec())
    ev = evaluator(data)
    assert ev.at("Net debt (existing debt less cash)") == pytest.approx(2300.0)
    assert ev.at("Net debt / EBITDA") == pytest.approx(2.3)
    assert ev.at("EBIT / interest") == pytest.approx(700.0 / 150.0)


def test_headroom_is_shown_on_both_covenants():
    _ws, data = build(credit_spec())
    ev = evaluator(data)
    assert ev.at("Headroom on the leverage covenant (turns)") == pytest.approx(4.0 - 2.3)
    assert ev.at("Headroom on the coverage covenant (turns)") == pytest.approx(
        700.0 / 150.0 - 3.0)


def test_a_point_in_time_model_needs_no_periods():
    """Debt capacity asks what could be borrowed today. Making the caller invent a period label for
    a model with no columns would be noise."""
    _m, problems = schema.validate(credit_spec())
    assert problems == []


def test_capacity_figures_are_formulas():
    ws, _d = build(credit_spec())
    for label in ("Net debt / EBITDA", "Incremental debt capacity (the tighter test)",
                  "Binding covenant"):
        r = next(c.row for c in ws["A"] if c.value == label)
        assert str(ws.cell(r, 2).value).startswith("=")


# =========================================================================================
# 13-week cash flow
# =========================================================================================

WEEKS = [f"W{i + 1}" for i in range(13)]
# Six weeks spending 120 against 100 of receipts, then seven at 90: cash falls 20 a week to 30,
# then climbs 10 a week back to 100.
CASH_SPEC = {
    "model_type": "cash_13week", "company": "Northern Grid Co", "units": "USD millions",
    "periods": WEEKS,
    "sections": {"receipts": [{"label": "Customer collections", "values": [100.0] * 13}],
                 "disbursements": [{"label": "Payroll and suppliers",
                                    "values": [120.0] * 6 + [90.0] * 7}]},
    "assumptions": {"opening_cash": 150.0, "minimum_cash": 50.0, "revolver_capacity": 100.0},
}
EXPECTED_CLOSING = [130, 110, 90, 70, 50, 30, 40, 50, 60, 70, 80, 90, 100]


def cash_spec(**over):
    import copy
    s = copy.deepcopy(CASH_SPEC)
    s["assumptions"].update(over.pop("assumptions", {}))
    s.update(over)
    return s


def test_thirteen_weeks_fit():
    """The period cap was 12 and hardcoded in the schema while config declared its own. A 13-week
    model is a standard treasury product, so the cap now comes from config and accommodates it."""
    ws, _d = build(cash_spec())
    assert config.MODELING_MAX_PERIODS >= 13
    header = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 2).value == "W1")
    assert [ws.cell(header, 2 + i).value for i in range(13)] == WEEKS


def test_cash_rolls_forward_week_by_week():
    """The underlying roll, with no facility in the model -- which is what EXPECTED_CLOSING
    describes. Once a revolver exists the company borrows rather than dipping, so week seven
    opens at the minimum instead of at 30 and the series legitimately diverges."""
    s = cash_spec()
    del s["assumptions"]["revolver_capacity"]
    _ws, data = build(s)
    ev = evaluator(data)
    close = ev.row_for("Closing cash")
    got = [ev.value(f"{chr(66 + i)}{close}") for i in range(13)]
    assert got == pytest.approx(EXPECTED_CLOSING)


def test_the_facility_changes_the_roll_because_the_company_borrows():
    """Week six is short by 20. Without a facility cash falls to 30 and week seven opens there;
    with one it draws, holds 50, and week seven opens at 50."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    before = ev.row_for("Cash before any revolver movement")
    got = [ev.value(f"{chr(66 + i)}{before}") for i in range(13)]
    assert got[:6] == pytest.approx(EXPECTED_CLOSING[:6]), "identical until the draw"
    assert got[6] == pytest.approx(60.0), "week seven opens at the 50 the facility held"


def test_each_week_opens_where_the_last_one_closed():
    ws, data = build(cash_spec())
    ev = evaluator(data)
    opening = ev.row_for("Cash at the start of the week")
    close = ev.row_for("Closing cash")
    assert ws.cell(opening, 3).value == f"=B{close}"
    assert ev.value(f"C{opening}") == pytest.approx(EXPECTED_CLOSING[0])


def test_the_peak_draw_is_the_headline_once_a_facility_exists():
    """The company ends the quarter on 100 and still needs to borrow in week six.

    With a revolver the low point stops being the story -- the company does not run out, it
    draws -- so the peak DRAW is the figure that matters. It is what a treasurer takes to a
    lender, and it equals the shortfall the facility-less version reported."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    assert ev.at("Peak revolver drawn") == pytest.approx(20.0)
    assert ev.at("Largest weekly shortfall against the minimum") == pytest.approx(20.0)
    # Cash is held AT the floor by the facility rather than falling through it.
    assert ev.at("Lowest closing cash in the period") == pytest.approx(50.0)


def test_the_facility_keeps_cash_at_the_minimum_rather_than_below_it():
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    close = ev.row_for("Closing cash")
    for i in range(13):
        assert ev.value(f"{chr(66 + i)}{close}") >= 50.0 - 1e-9


def test_the_revolver_is_repaid_as_cash_recovers():
    """A facility that only ever draws is not a facility either."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    bal = ev.row_for("Revolver balance")
    weekly = [ev.value(f"{chr(66 + i)}{bal}") for i in range(13)]
    assert max(weekly) == pytest.approx(20.0)
    assert weekly[-1] == pytest.approx(0.0), "repaid in full by the end of the quarter"


def test_weeks_needing_the_facility_are_counted():
    """Week six is the only week whose own cash flow leaves it short of the 50 minimum. Week five
    lands exactly on 50, which is not below it."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    assert ev.at("Weeks below the minimum balance") == 1
    # Two weeks carry a balance: the week it is drawn and the week before it is fully repaid.
    assert ev.at("Weeks with the revolver drawn") == 2


def test_a_shortfall_is_floored_at_zero():
    """A comfortable week reports no shortfall, rather than a negative one that reads as spare cash
    of the wrong sign."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    short = ev.row_for("Shortfall to cover (0 if none)")
    assert ev.value(f"B{short}") == pytest.approx(0.0)


def test_the_revolver_line_shows_what_is_left_on_the_facility():
    """It used to report "still available" while the closing balance went NEGATIVE -- a company
    operating on an overdraft it had never drawn, with no debt balance and no interest."""
    _ws, data = build(cash_spec())
    ev = evaluator(data)
    rev = ev.row_for("Revolver still available")
    assert ev.value(f"G{rev}") == pytest.approx(100.0 - 20.0)   # week six draws 20
    assert ev.value(f"B{rev}") == pytest.approx(100.0)          # untouched in week one


def test_without_a_minimum_there_is_no_shortfall_tracking():
    s = cash_spec()
    del s["assumptions"]["minimum_cash"]
    del s["assumptions"]["revolver_capacity"]
    ws, data = build(s)
    assert "Shortfall to cover (0 if none)" not in labels(ws)
    assert evaluator(data).at("Lowest closing cash in the period") == pytest.approx(30.0)


def test_the_callers_own_line_items_survive():
    ws, _d = build(cash_spec())
    assert "Customer collections" in labels(ws)
    assert "Payroll and suppliers" in labels(ws)


# =========================================================================================
# Budget variance
# =========================================================================================

LINES = [
    {"label": "Revenue", "actual": 1050.0, "budget": 1000.0},
    {"label": "Payroll", "actual": 520.0, "budget": 500.0, "is_cost": True},
    {"label": "Marketing", "actual": 80.0, "budget": 100.0, "is_cost": True},
]


def var_spec(**over):
    s = {"model_type": "variance", "company": "Northern Grid Co", "units": "USD millions",
         "lines": [dict(x) for x in LINES]}
    s.update(over)
    return s


def var_rows(ws):
    head = next(c.row for c in ws["A"] if c.value == "Line item")
    return [head + 1 + i for i in range(len(LINES))]


def test_the_variance_and_its_percentage_compute():
    ws, data = build(var_spec())
    ev = evaluator(data)
    rows = var_rows(ws)
    assert ev.value(f"D{rows[0]}") == pytest.approx(50.0)
    assert ev.value(f"E{rows[0]}") == pytest.approx(0.05)
    assert ev.value(f"D{rows[2]}") == pytest.approx(-20.0)


def test_overspending_on_a_cost_line_reads_unfavourable():
    """The behaviour the is_cost flag exists for. Payroll 20 over budget is a positive variance and
    a bad outcome, and a model without the flag would call it favourable."""
    ws, data = build(var_spec())
    ev = evaluator(data)
    rows = var_rows(ws)
    assert ev.value(f"D{rows[1]}") == pytest.approx(20.0), "the variance itself is positive"
    assert ev.value(f"F{rows[1]}") == "unfavourable"


def test_underspending_on_a_cost_line_reads_favourable():
    ws, data = build(var_spec())
    ev = evaluator(data)
    rows = var_rows(ws)
    assert ev.value(f"D{rows[2]}") == pytest.approx(-20.0)
    assert ev.value(f"F{rows[2]}") == "favourable"


def test_beating_budget_on_revenue_reads_favourable():
    ws, data = build(var_spec())
    ev = evaluator(data)
    assert ev.value(f"F{var_rows(ws)[0]}") == "favourable"


def test_the_same_signed_variance_reads_differently_on_a_cost_and_a_revenue_line():
    """+20 is good on revenue and bad on a cost. If both read the same way the column is useless."""
    lines = [{"label": "Revenue", "actual": 120.0, "budget": 100.0},
             {"label": "Freight cost", "actual": 120.0, "budget": 100.0, "is_cost": True}]
    ws, data = build(var_spec(lines=lines))
    ev = evaluator(data)
    head = next(c.row for c in ws["A"] if c.value == "Line item")
    assert ev.value(f"D{head + 1}") == pytest.approx(ev.value(f"D{head + 2}"))
    assert ev.value(f"F{head + 1}") == "favourable"
    assert ev.value(f"F{head + 2}") == "unfavourable"


def test_a_zero_budget_reads_nm_rather_than_a_division_error():
    lines = [{"label": "New product line", "actual": 40.0, "budget": 0.0},
             {"label": "Revenue", "actual": 100.0, "budget": 100.0}]
    ws, data = build(var_spec(lines=lines))
    head = next(c.row for c in ws["A"] if c.value == "Line item")
    assert evaluator(data).value(f"E{head + 1}") == "n/m"


def test_the_percentage_divides_by_the_magnitude_of_the_budget():
    """Against a negatively budgeted line, dividing by the signed figure flips the sign twice and
    reports an overrun as an improvement."""
    lines = [{"label": "Other income / (expense)", "actual": -150.0, "budget": -100.0,
              "is_cost": True},
             {"label": "Revenue", "actual": 100.0, "budget": 100.0}]
    ws, data = build(var_spec(lines=lines))
    head = next(c.row for c in ws["A"] if c.value == "Line item")
    ev = evaluator(data)
    assert ev.value(f"D{head + 1}") == pytest.approx(-50.0)
    assert ev.value(f"E{head + 1}") == pytest.approx(-0.5)


def test_the_totals_subtotal_by_sign_rather_than_adding_revenue_to_costs():
    """A single "Total" summed revenue and costs together, so on a pack where costs are positive
    magnitudes it read revenue PLUS payroll PLUS rent -- not a subtotal of anything. It also
    carried no variance % and no verdict, so the one row a reader looks at first had nothing
    to say."""
    ws, data = build(var_spec())
    ev = evaluator(data)
    income = [x for x in LINES if not x.get("is_cost")]
    costs = [x for x in LINES if x.get("is_cost")]

    def at(label, column):
        row = next(c.row for c in ws["A"] if c.value == label)
        return ev.value(f"{column}{row}")

    assert at("Total income", "B") == pytest.approx(sum(x["actual"] for x in income))
    assert at("Total costs", "B") == pytest.approx(sum(x["actual"] for x in costs))
    # Net is income LESS costs -- the figure the pack is actually about.
    assert at("Net", "B") == pytest.approx(
        sum(x["actual"] for x in income) - sum(x["actual"] for x in costs))
    assert at("Net", "C") == pytest.approx(
        sum(x["budget"] for x in income) - sum(x["budget"] for x in costs))
    assert at("Net", "D") == pytest.approx(at("Net", "B") - at("Net", "C"))


def test_the_net_row_carries_a_verdict():
    """It is the row a reader looks at first."""
    ws, data = build(var_spec())
    row = next(c.row for c in ws["A"] if c.value == "Net")
    assert evaluator(data).value(f"F{row}") in ("favourable", "unfavourable")


def test_the_supplied_figures_are_the_only_literals():
    ws, _d = build(var_spec())
    allowed = {x["actual"] for x in LINES} | {x["budget"] for x in LINES}
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


def test_a_line_without_a_budget_is_asked_for():
    lines = [dict(LINES[0]), {"label": "Payroll", "actual": 500.0}]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(var_spec(lines=lines))
    assert any("'budget' for 'Payroll'" in p for p in exc.value.problems)


def test_no_lines_at_all_asks_for_them():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(var_spec(lines=[]))
    assert any("lines" in p for p in exc.value.problems)


# =========================================================================================
# the period cap, now single-sourced
# =========================================================================================

def test_the_period_cap_comes_from_config_not_a_second_hardcoded_number():
    """schema used to carry its own 12 while uploads.py read the config value, so raising one would
    silently leave the other behind."""
    too_many = [f"P{i}" for i in range(config.MODELING_MAX_PERIODS + 1)]
    _m, problems = schema.validate({
        "model_type": "income_statement", "periods": too_many,
        "sections": {"revenue": [{"label": "X", "values": [1.0] * len(too_many)}]},
        "assumptions": {"tax_rate": 0.2}})
    assert any(f"at most {config.MODELING_MAX_PERIODS} periods" in p for p in problems)


def test_the_weekly_opening_row_does_not_collide_with_the_assumption_label():
    """Both were called "Opening cash". Two rows with one name in a sheet someone has to audit is
    ambiguous to a reader and to any lookup by label."""
    ws, _d = build(cash_spec())
    names = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert names.count("Opening cash") == 1, "only the assumption should carry that label"
    assert "Cash at the start of the week" in names


# --- covenant DEFINITIONS come off the agreement, not off a convention ------------------------
#
# The model hardcoded net-debt leverage and EBIT coverage. Both are the conservative reading, but
# a credit agreement says which applies, and choosing for the user silently changes the answer --
# and, here, which covenant binds.

def _capacity(**over):
    return credit_sheet(**over).at("Incremental debt capacity (the tighter test)")


def credit_sheet(**over):
    a = dict(CREDIT)
    a.update(over)
    data, _ = modeling.build({"model_type": "credit_capacity", "company": "Northern Grid Co",
                              "units": "USD millions", "assumptions": a})
    return evaluator(data)


def test_the_coverage_definition_changes_the_answer_and_the_binding_covenant():
    """EBIT/interest is conservative, but for a capital-intensive borrower whose agreement says
    EBITDA/interest it understates capacity by roughly D&A / min_coverage / marginal_rate -- here
    more than the answer itself, and it flips which covenant binds."""
    on_ebit = credit_sheet()
    on_ebitda = credit_sheet(coverage_on_ebitda=1)
    assert on_ebit.at("Binding covenant") == "interest coverage"
    assert on_ebitda.at("Binding covenant") == "leverage"
    assert on_ebitda.at("Incremental debt capacity (the tighter test)") > \
        on_ebit.at("Incremental debt capacity (the tighter test)") * 1.4


def test_a_total_debt_covenant_does_not_net_cash():
    """Netting was unconditional. Applying it to a total-debt covenant overstates capacity by the
    entire cash balance, in the permissive direction."""
    netted = credit_sheet().at("Net debt (existing debt less cash)")
    gross = credit_sheet(leverage_on_net_debt=0).at(
        "Total debt (the covenant does not permit netting)")
    assert gross - netted == pytest.approx(CREDIT["cash"])


def test_cash_netting_can_be_capped():
    """Where an agreement permits netting at all it is usually capped."""
    capped = credit_sheet(max_cash_netting=50.0).at(
        "Net debt (cash netted, up to the covenant cap)")
    assert capped == pytest.approx(CREDIT["existing_debt"] - 50.0)


def test_the_sheet_names_the_definitions_it_used():
    """A reader has to be able to check them against the document."""
    ws = openpyxl.load_workbook(io.BytesIO(modeling.build({
        "model_type": "credit_capacity", "company": "C", "units": "USD m",
        "assumptions": dict(CREDIT, coverage_on_ebitda=1, leverage_on_net_debt=0),
    })[0])).active
    text = {c.value: ws.cell(c.row, 2).value for c in ws["A"] if isinstance(c.value, str)}
    assert text["  Leverage tested on"] == "total debt"
    assert text["  Coverage tested on"] == "EBITDA / interest"


def test_the_defaults_are_unchanged():
    """The conservative reading stays the default, so an existing caller gets the same answer."""
    assert _capacity() == pytest.approx(1190.476, abs=0.01)
