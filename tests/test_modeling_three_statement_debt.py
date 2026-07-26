"""The debt schedule linked into a three-statement model.

`schema.py` promised this link from the day the debt schedule was written -- its own comment said
the block existed "before either consumer" and that it gave "three-statement interest its
circularity". The LBO consumer arrived. This one did not, and `role="debt"` sat declared,
validated and unread for months while the schema went on describing a link the code never made.

Two things carry these tests:

  * **It is not circular, and the harness is what settles that.** Interest is charged on the
    OPENING balance, so period *n* is fixed by period *n-1* before anything in *n* happens. The
    formula evaluator is a single-pass walk with no fixed point and raises on a genuine cycle, so
    evaluating every cell in all four sheets is a proof rather than an argument.
  * **The sign of a link is derived, never assumed.** The same interest charge belongs in
    'Other income / (expense)' as a negative and in a cost section as a positive, because one is
    added to EBIT and the other subtracted from it. Picking either convention would be right about
    half the time and would misstate pre-tax income by twice the interest bill in the other half.
"""

import io

import openpyxl
import pytest

from server import modeling
from tests.test_modeling_formulas import sheet as evaluator


def linked_spec(*, interest_section="other_income_expense", interest_value=-30.0, **over):
    """A model whose balance sheet agrees with the schedule it is linked to.

    The figures are not arbitrary. Opening debt 400 at 7% gives 28 of interest; mandatory
    amortisation is 5% of the original, so 20; the pool is 50 opening cash + 200 available - 28
    - 20 - 50 minimum, all swept, so 152. Debt closes at 400 - 20 - 152 = 228 and 172 is repaid.
    Cash runs 25 + 120 - 172 = -27. Equity is then whatever makes the sheet balance, so a
    non-zero check is the engine's doing and not the fixture's.
    """
    s = {
        "model_type": "three_statement",
        "company": "Harbour Rail",
        "units": "USD millions",
        "periods": ["FY2025"],
        "sections": {
            "revenue": [{"label": "Intermodal haulage", "values": [1000.0]}],
            "cost_of_revenue": [{"label": "Crew and fuel", "values": [400.0]}],
            interest_section: [{"label": "Interest on borrowings",
                                "values": [interest_value], "role": "interest"}],
            "operating": [{"label": "Cash from customers", "values": [120.0]}],
            "financing": [{"label": "Repayment of borrowings", "values": [-20.0],
                           "role": "debt_repayment"}],
            "cash_available": [{"label": "Cash available for debt service", "values": [200.0]}],
            "assets": [{"label": "Treasury float", "values": [-27.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [300.0]}],
            "liabilities": [{"label": "Senior term loan", "values": [228.0], "role": "debt"}],
            "equity": [{"label": "Accumulated surplus", "values": [45.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.05, "cost_growth": 0.03,
                        "opening_cash": 25.0, "minimum_cash": 50.0, "sweep_pct": 1.0},
        "tranches": [{"label": "Senior term loan", "opening": 400.0, "rate": 0.07,
                      "amortisation": 0.05}],
    }
    s.update(over)
    return s


def formula_at(ws, label, c=2):
    for cell in ws["A"]:
        if cell.value == label:
            val = ws.cell(cell.row, c).value
            assert isinstance(val, str) and val.startswith("="), f"{label} col {c} = {val!r}"
            return val
    raise AssertionError(f"no row labelled {label!r}")


def test_tranches_add_a_fourth_sheet_in_reading_order():
    data, _ = modeling.build(linked_spec())
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Income Statement", "Cash Flow", "Debt Schedule", "Balance Sheet"]


def test_the_block_is_opt_in():
    """A company with no debt must not be made to describe one."""
    s = linked_spec()
    s.pop("tranches")
    s["sections"].pop("cash_available")
    data, _ = modeling.build(s)
    assert "Debt Schedule" not in openpyxl.load_workbook(io.BytesIO(data)).sheetnames


def test_the_three_rows_are_links_not_second_derivations():
    """Recomputing any of them beside the schedule is a second thing to keep in step."""
    data, _ = modeling.build(linked_spec())
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert "'Debt Schedule'!" in formula_at(wb["Income Statement"], "Interest on borrowings")
    assert "'Debt Schedule'!" in formula_at(wb["Cash Flow"], "Repayment of borrowings")
    assert "'Debt Schedule'!" in formula_at(
        wb["Balance Sheet"],
        "Check: balance-sheet debt - debt schedule closing debt (must be 0)")


def test_every_check_reads_zero_including_the_new_one():
    """Debt used to be asserted against the schedule. Now it is shown."""
    data, _ = modeling.build(linked_spec())
    bs = evaluator(data, "Balance Sheet")
    for label in ("Check: assets - liabilities - equity (must be 0)",
                  "Check: balance-sheet cash - cash-flow ending cash (must be 0)",
                  "Check: balance-sheet debt - debt schedule closing debt (must be 0)"):
        assert bs.at(label) == 0, f"{label} is non-zero"
    ds = evaluator(data, "Debt Schedule")
    assert ds.at("Check: sweep never exceeds the cash available (must be 0 or less)") == 0


def test_the_debt_tie_out_can_read_non_zero():
    """A check that cannot fail proves nothing, so this proves it can."""
    s = linked_spec()
    s["sections"]["liabilities"][0]["values"] = [300.0]
    data, _ = modeling.build(s)
    bs = evaluator(data, "Balance Sheet")
    assert bs.at("Check: balance-sheet debt - debt schedule closing debt (must be 0)") != 0


def test_the_link_creates_no_circular_reference():
    """The whole feature rests on this, and the evaluator is what settles it.

    Evaluating every formula in all four sheets: the harness raises `circular reference through
    ...` on a genuine cycle, so completing is the proof that opening-balance interest keeps this
    a chain.
    """
    data, _ = modeling.build(linked_spec())
    for name in ("Income Statement", "Cash Flow", "Debt Schedule", "Balance Sheet"):
        ev = evaluator(data, name)
        for row in ev.ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    ev.value(cell.coordinate)


def test_the_interest_link_takes_its_sign_from_the_section_it_landed_in():
    """Same charge, opposite signs, identical effect on pre-tax income."""
    other = modeling.build(linked_spec())[0]
    assert evaluator(other, "Income Statement").at("Interest on borrowings") < 0

    cost = modeling.build(linked_spec(interest_section="operating_expenses",
                                      interest_value=30.0))[0]
    assert evaluator(cost, "Income Statement").at("Interest on borrowings") > 0

    assert (evaluator(other, "Income Statement").at("Pre-tax income")
            == pytest.approx(evaluator(cost, "Income Statement").at("Pre-tax income")))


def test_interest_tagged_on_revenue_is_refused():
    """There the link would RAISE income by the interest bill."""
    s = linked_spec()
    s["sections"].pop("other_income_expense")
    s["sections"]["revenue"][0]["role"] = "interest"
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("revenue" in p and "interest" in p for p in exc.value.problems)


def test_repayment_tagged_outside_financing_is_refused():
    s = linked_spec()
    s["sections"].pop("financing")
    s["sections"]["operating"][0]["role"] = "debt_repayment"
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("debt_repayment" in p for p in exc.value.problems)


def test_a_missing_cash_available_is_refused_and_teaches_the_basis():
    """The refusal has to say pre-interest, not just name the field.

    The sweep deducts interest itself. This engine's cash flow carries the caller's own operating
    rows rather than an indirect-method reconciliation, so whether they are struck before or after
    interest is not knowable from the spec -- reading them anyway would charge interest twice and
    understate every repayment, on a page where the deleveraging would look entirely reasonable.
    """
    s = linked_spec()
    s["sections"].pop("cash_available")
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    said = " ".join(exc.value.problems).lower()
    assert "cash_available" in said and "before interest" in said


def test_cash_available_must_cover_forecast_columns_too():
    """The schedule runs the length of the model; a blank column would sweep against zero."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(linked_spec(forecast_periods=["FY2026"]))
    assert any("cash_available" in p and "period" in p for p in exc.value.problems)


def test_a_debt_roled_liability_lets_the_balance_sheet_forecast_again():
    """The P0-e predicate, closed by this sub-plan.

    Forecast columns were withheld because `liabilities` is required and no liability role
    existed, so every balance sheet had at least one undriven row. `debt` is that role. With
    every row driven the totals project again -- and the check has to hold there, which is the
    point of having withheld them.
    """
    from server.modeling import schema
    driven = {
        "forecast_periods": ["FY2026"],
        "sections": {
            "assets": [{"label": "Treasury float", "values": [-27.0], "role": "cash"}],
            "liabilities": [{"label": "Senior term loan", "values": [228.0], "role": "debt"}],
            "equity": [{"label": "Surplus", "values": [45.0], "role": "retained_earnings"}],
        },
    }
    assert schema.balance_sheet_forecastable(driven)
    assert schema.undriven_balance_sheet_rows(driven) == []
