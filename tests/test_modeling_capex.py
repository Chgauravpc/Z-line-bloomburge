"""The capex and depreciation schedule, and its links into the three statements.

Two properties carry this block:

  * **The depreciation method is a CELL, not a branch taken in the builder.** An Excel formula
    cannot take its function name from a cell, so the only honest way to offer a choice is to
    compute both arms and `CHOOSE` between them. Deciding it in Python and emitting one function
    produces a workbook that looks identical and ships a selector that does nothing -- the reader
    changes the cell, the model does not move, and nothing on the page says why.
  * **Every input is the caller's.** No default life, no assumed salvage. Those two numbers set
    the depreciation charge, which sets EBIT, which sets tax, and a plausible guess for either is
    exactly the failure this engine exists to prevent.
"""

import io

import openpyxl
import pytest

from server import modeling
from tests.test_modeling_formulas import sheet as evaluator


def capex_spec(*, method="straight_line", da_section="cost_of_revenue", da_value=90.0, **over):
    s = {
        "model_type": "three_statement",
        "company": "Harbour Rail",
        "units": "USD millions",
        "periods": ["FY2025", "FY2026"],
        "sections": {
            "revenue": [{"label": "Haulage", "values": [1000.0, 1100.0]}],
            "cost_of_revenue": [{"label": "Crew", "values": [400.0, 420.0]}],
            "operating": [{"label": "Cash from customers", "values": [120.0, 130.0]}],
            "investing": [{"label": "Purchase of rolling stock", "values": [-50.0, -60.0],
                           "role": "capex"}],
            "assets": [{"label": "Treasury float", "values": [95.0, 165.0], "role": "cash"},
                       {"label": "Rolling stock", "values": [765.0, 734.0], "role": "ppe"}],
            "liabilities": [{"label": "Bonds", "values": [200.0, 200.0]}],
            "equity": [{"label": "Surplus", "values": [660.0, 699.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.05, "cost_growth": 0.03,
                        "opening_cash": 25.0},
        "capex": {"opening_ppe": 800.0, "additions": [50.0, 60.0], "life": 10.0,
                  "salvage": 0.0, "method": method},
    }
    s["sections"].setdefault(da_section, []).append(
        {"label": "Depreciation", "values": [da_value, da_value], "role": "da"})
    s.update(over)
    return s


def test_capex_adds_a_schedule_sheet_and_no_capex_does_not():
    data, _ = modeling.build(capex_spec())
    assert "Capex Schedule" in openpyxl.load_workbook(io.BytesIO(data)).sheetnames

    s = capex_spec()
    s.pop("capex")
    bare, _ = modeling.build(s)
    assert "Capex Schedule" not in openpyxl.load_workbook(io.BytesIO(bare)).sheetnames


def test_ppe_rolls_forward_as_formulas():
    """Opening + additions - depreciation, and the next period opens where this one closed."""
    data, _ = modeling.build(capex_spec())
    cx = evaluator(data, "Capex Schedule")
    assert cx.at("Opening PP&E", 2) == 800
    assert cx.at("Closing PP&E", 2) == pytest.approx(800 + 50 - 85)
    assert cx.at("Opening PP&E", 3) == pytest.approx(cx.at("Closing PP&E", 2))
    assert cx.at("Closing PP&E", 3) == pytest.approx(765 + 60 - 91)


def test_the_method_selector_actually_moves_the_model():
    """The assertion that a `CHOOSE` was emitted would pass on a selector wired to nothing."""
    sl = evaluator(modeling.build(capex_spec(method="straight_line"))[0], "Capex Schedule")
    db = evaluator(modeling.build(capex_spec(method="declining_balance"))[0], "Capex Schedule")
    assert sl.at("Depreciation", 2) == pytest.approx(85.0)      # SLN(850, 0, 10)
    assert db.at("Depreciation", 2) == pytest.approx(170.0)     # DDB(850, 0, 10, 1)
    assert db.at("Closing PP&E", 3) != pytest.approx(sl.at("Closing PP&E", 3))


def test_the_method_is_a_cell_and_not_baked_into_the_formula():
    data, _ = modeling.build(capex_spec())
    ws = openpyxl.load_workbook(io.BytesIO(data))["Capex Schedule"]
    for cell in ws["A"]:
        if cell.value == "Depreciation":
            formula = ws.cell(cell.row, 2).value
            break
    assert formula.startswith("=CHOOSE(")
    # Both arms present: a builder that picked one would emit only that one.
    assert "SLN(" in formula and "DDB(" in formula


def _cell(wb, sheet, label, c=2):
    for cell in wb[sheet]["A"]:
        if cell.value == label:
            return wb[sheet].cell(cell.row, c).value
    raise AssertionError(f"no row labelled {label!r} on {sheet}")


def test_depreciation_and_capex_link_into_the_statements():
    """The P&L and cash-flow rows are driven in EVERY column: the schedule computed them, and a
    historical column showing the caller's own figure beside a schedule that disagrees is the
    two-sources-for-one-number problem the link exists to remove."""
    wb = openpyxl.load_workbook(io.BytesIO(modeling.build(capex_spec())[0]))
    assert "'Capex Schedule'!" in _cell(wb, "Income Statement", "Depreciation")
    assert "'Capex Schedule'!" in _cell(wb, "Cash Flow", "Purchase of rolling stock")


def test_the_balance_sheet_takes_ppe_from_the_schedule_when_it_forecasts():
    """Balance-sheet links are forecast-only by design -- `builder._write_item` consults the
    linker only past the historical columns, so a supplied actual is never overwritten."""
    s = capex_spec(forecast_periods=["FY2027"])
    s["capex"]["additions"] = [50.0, 60.0, 70.0]
    wb = openpyxl.load_workbook(io.BytesIO(modeling.build(s)[0]))
    assert _cell(wb, "Balance Sheet", "Rolling stock", 2) == 765.0        # supplied actual
    assert "'Capex Schedule'!" in _cell(wb, "Balance Sheet", "Rolling stock", 4)


def test_the_da_link_inherits_the_sections_sign_convention():
    """`MODELING.md` §3l: D&A given as 50 and as -50 must both add back +50.

    A generated schedule has to inherit that, and the hazard is sharper than for a supplied row:
    the add-back reads the row's orientation, so a charge arriving with the wrong sign puts
    EBITDA out by twice the depreciation while every figure on the page still looks reasonable.
    """
    positive = modeling.build(capex_spec(da_value=90.0))[0]
    # The WHOLE section has to flip, not just the D&A row -- a section mixing signs is refused,
    # and rightly, since the engine cannot tell which convention was meant.
    flipped = capex_spec(da_value=-90.0)
    flipped["sections"]["cost_of_revenue"][0]["values"] = [-400.0, -420.0]
    negative = modeling.build(flipped)[0]
    for data in (positive, negative):
        ist = evaluator(data, "Income Statement")
        # EBITDA must sit ABOVE EBIT by exactly the depreciation the schedule computed.
        gap = ist.at("EBITDA", 2) - ist.at("Operating income (EBIT)", 2)
        assert gap == pytest.approx(85.0), "the add-back did not inherit the section's sign"


def test_a_capex_block_still_balances_and_has_no_cycle():
    data, _ = modeling.build(capex_spec())
    bs = evaluator(data, "Balance Sheet")
    assert bs.at("Check: assets - liabilities - equity (must be 0)", 2) == pytest.approx(0)
    for name in ("Income Statement", "Cash Flow", "Capex Schedule", "Balance Sheet"):
        ev = evaluator(data, name)
        for row in ev.ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    ev.value(cell.coordinate)   # raises on a circular reference


@pytest.mark.parametrize("missing", ["opening_ppe", "life", "salvage", "additions"])
def test_no_input_is_defaulted(missing):
    """Salvage especially. Zero is the common answer and still has to be someone's answer."""
    s = capex_spec()
    s["capex"].pop(missing)
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any(missing in p for p in exc.value.problems)


def test_additions_must_cover_every_column():
    s = capex_spec()
    s["capex"]["additions"] = [50.0]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("additions" in p and "period" in p for p in exc.value.problems)


def test_an_unknown_method_is_refused_rather_than_falling_back():
    s = capex_spec()
    s["capex"]["method"] = "sum_of_the_years_digits"
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("method" in p for p in exc.value.problems)


def test_the_sheet_states_what_it_depreciates():
    """The convention is a real limitation, so it goes on the face of the sheet.

    Additions are depreciated over the same life from the period they arrive, on the gross base
    rather than the written-down one. Per-asset vintages would need a life per addition, which
    this block does not collect -- and a reader comparing this to their own model needs to know
    that without reading the source.
    """
    data, _ = modeling.build(capex_spec())
    ws = openpyxl.load_workbook(io.BytesIO(data))["Capex Schedule"]
    text = " ".join(str(c.value) for c in ws["A"] if isinstance(c.value, str))
    assert "GROSS asset base" in text


def test_an_unread_capex_schedule_is_reported():
    """The schedule builds whether or not anything reads it.

    A caller who supplies capex but forgets role='da' gets a correct capex sheet whose
    depreciation reaches nothing -- a workbook that looks complete and is not. Each link is
    reported separately, because tagging one and forgetting another is the likely mistake.
    """
    s = capex_spec()
    for rows in s["sections"].values():
        for row in rows:
            if row.get("role") in ("da", "capex", "ppe"):
                row.pop("role")
    _data, summary = modeling.build(s)
    blocks = {o["block"] for o in summary["omitted"]}
    assert "capex schedule link to role='da'" in blocks
    assert "capex schedule link to role='capex'" in blocks
    assert "capex schedule link to role='ppe'" in blocks


def test_a_fully_tagged_capex_model_reports_no_link_omissions():
    _data, summary = modeling.build(capex_spec())
    assert not [o for o in summary["omitted"] if o["block"].startswith("capex schedule link")]
