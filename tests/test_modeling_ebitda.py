"""EBITDA as a reconciliation from EBIT, and the D&A role that drives it.

The load-bearing claim is that an EBITDA row only appears when a D&A line was actually identified.
An "EBITDA" that silently equalled EBIT would be worse than no row at all: a reader who sees the
label believes depreciation was accounted for.
"""

import io

import pytest
from openpyxl import load_workbook

from server import modeling
from test_modeling_formulas import Evaluator

EBIT = "Operating income (EBIT)"
ADDBACK = "Add back: depreciation and amortisation"

# Revenue 1000 - COGS 600 = gross profit 400; opex 250 (SG&A 200 + D&A 50) -> EBIT 150.
# EBITDA is therefore 200, under either sign convention.
GROSS_PROFIT, EBIT_VALUE, EBITDA_VALUE, DA = 400.0, 150.0, 200.0, 50.0


def spec(*, tag=True, costs_negative=False, da_in="operating_expenses", **over):
    s = (lambda v: -v) if costs_negative else (lambda v: v)
    da_row = {"label": "Depreciation & amortisation", "values": [s(DA)]}
    if tag:
        da_row["role"] = "da"
    sections = {
        "revenue": [{"label": "Product", "values": [1000.0]}],
        "cost_of_revenue": [{"label": "COGS", "values": [s(600.0)]}],
        "operating_expenses": [{"label": "SG&A", "values": [s(200.0)]}],
    }
    sections[da_in].append(da_row)
    if da_in == "cost_of_revenue":
        sections["cost_of_revenue"][0]["values"] = [s(550.0)]
        sections["operating_expenses"].append({"label": "Other", "values": [s(50.0)]})
    out = {"model_type": "income_statement", "company": "Demo Co", "units": "USD millions",
           "periods": ["FY2024"], "sections": sections, "assumptions": {"tax_rate": 0.25}}
    out.update(over)
    return out


def build(s):
    data, _ = modeling.build(s)
    wb = load_workbook(io.BytesIO(data))
    return wb.active, Evaluator(wb, wb.active)


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


@pytest.mark.parametrize("costs_negative", [False, True])
def test_ebitda_reconciles_under_either_sign_convention(costs_negative):
    """Costs arrive as positives from analysts and as negatives from exported statements. The
    add-back inherits its section's orientation, so a D&A line of -50 still adds back +50 --
    without that, one of the two conventions would report EBITDA a hundred adrift."""
    _ws, ev = build(spec(costs_negative=costs_negative))
    assert ev.at("Gross profit") == pytest.approx(GROSS_PROFIT)
    assert ev.at(EBIT) == pytest.approx(EBIT_VALUE)
    assert ev.at(ADDBACK) == pytest.approx(DA), "the add-back is positive either way"
    assert ev.at("EBITDA") == pytest.approx(EBITDA_VALUE)


def test_no_da_line_means_no_ebitda_row_at_all():
    """Not an EBITDA equal to EBIT. This is the whole point of requiring the role."""
    ws, _ev = build(spec(tag=False))
    assert EBIT in labels(ws)
    assert "EBITDA" not in labels(ws)
    assert ADDBACK not in labels(ws)


def test_ebitda_exceeds_ebit_by_exactly_the_tagged_line():
    _ws, ev = build(spec())
    assert ev.at("EBITDA") - ev.at(EBIT) == pytest.approx(DA)


def test_da_may_sit_in_cost_of_revenue_instead():
    """Filers put depreciation in either block, and the tag follows the data rather than
    dictating where the user must file it."""
    _ws, ev = build(spec(da_in="cost_of_revenue"))
    assert ev.at(ADDBACK) == pytest.approx(DA)
    assert ev.at("EBITDA") - ev.at(EBIT) == pytest.approx(DA)


def test_the_ebitda_row_is_a_formula_not_a_computed_value():
    ws, _ev = build(spec())
    r = next(c.row for c in ws["A"] if c.value == "EBITDA")
    assert str(ws.cell(r, 2).value).startswith("="), "no cell may carry a computed number"


def test_tagging_da_on_a_revenue_line_is_refused():
    """role='da' drives an add-back, so it only means anything on a line that was deducted.
    On revenue it would add back D&A that was never taken out -- overstating EBITDA silently,
    and in the direction that flatters."""
    s = spec(tag=False)
    s["sections"]["revenue"][0]["role"] = "da"
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("role 'da'" in p for p in exc.value.problems)


def test_the_three_statement_model_carries_the_reconciliation_too():
    """The income statement is a composite part there, so the row must survive the linking."""
    s = spec()
    s["model_type"] = "three_statement"
    s["sections"].update({
        "assets": [{"label": "Cash", "values": [100.0], "role": "cash"}],
        "liabilities": [{"label": "Payables", "values": [30.0]}],
        "equity": [{"label": "Retained earnings", "values": [70.0],
                    "role": "retained_earnings"}],
        "operating": [{"label": "Net income", "values": [10.0]}],
        "investing": [{"label": "Capex", "values": [5.0]}],
        "financing": [{"label": "Borrowings", "values": [2.0]}],
    })
    s["assumptions"]["opening_cash"] = 50.0
    data, _ = modeling.build(s)
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Income Statement"]
    ev = Evaluator(wb, ws)
    assert "EBITDA" in [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert ev.at("EBITDA") == pytest.approx(EBITDA_VALUE)
