"""What a reader sees on the face of the sheet.

Every case here came from a real workbook a user opened and called unsatisfactory -- none was
found by review. A file can be arithmetically perfect and still be a poor deliverable, and these
are the three ways this one was.
"""

import io

import pytest
from openpyxl import load_workbook

from server import modeling

from tests.model_specs import SPECS

CREDIT = {"model_type": "credit_capacity",
          "assumptions": {"ebitda": 1000.0, "ebit": 700.0, "existing_debt": 2500.0,
                          "existing_interest": 150.0, "cash": 200.0, "marginal_rate": 0.07,
                          "max_leverage": 4.0, "min_coverage": 3.0}}


def sheet(spec):
    return load_workbook(io.BytesIO(modeling.build(spec)[0])).active


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


def test_missing_units_are_flagged_on_the_sheet_not_silently_dropped():
    """A finance file whose magnitudes are unlabelled is not usable: 1,000 could be thousands,
    millions or dollars. Omitting the line read as though someone had not filled it in; saying
    so makes it a question the reader knows to ask."""
    ws = sheet(dict(CREDIT))
    assert "NOT STATED" in ws.cell(2, 1).value


def test_supplied_units_are_shown_plainly():
    ws = sheet(dict(CREDIT, units="USD millions"))
    assert ws.cell(2, 1).value == "Units: USD millions"


@pytest.mark.parametrize("key", sorted(SPECS))
def test_every_model_type_states_its_units_one_way_or_the_other(key):
    spec = dict(SPECS[key], model_type=key)
    spec.pop("units", None)
    spec.setdefault("company", "Deliverable Co")
    ws = sheet(spec)
    header = " ".join(str(ws.cell(r, 1).value or "") for r in (1, 2, 3))
    assert "Units:" in header, f"{key} says nothing about its units anywhere near the title"


def test_a_point_in_time_model_does_not_cite_historical_columns():
    """Credit capacity has no periods at all. A footnote about 'the historical columns' reads as
    a copy-paste on the one line of the file that says what has and has not been checked."""
    ws = sheet(dict(CREDIT, units="USD millions"))
    footer = " ".join(str(c.value or "") for c in ws["A"] if isinstance(c.value, str))
    assert "historical columns" not in footer
    assert "assumptions above are as supplied" in footer


def test_a_model_with_periods_still_cites_its_historical_columns():
    spec = dict(SPECS["income_statement"], model_type="income_statement", company="Co")
    footer = " ".join(str(c.value or "") for c in sheet(spec)["A"] if isinstance(c.value, str))
    assert "historical columns" in footer


def test_a_cell_that_returns_a_word_is_not_formatted_as_money():
    """A currency format on a text result is the kind of detail that makes a reader wonder what
    else was not looked at."""
    ws = sheet(dict(CREDIT, units="USD millions"))
    row = next(c.row for c in ws["A"] if c.value == "Binding covenant")
    cell = ws.cell(row, 2)
    assert str(cell.value).startswith("=IF(")
    assert '"leverage"' in str(cell.value)
    assert cell.number_format == "General"


@pytest.mark.parametrize("key", sorted(SPECS))
def test_no_text_returning_cell_carries_a_number_format(key):
    """Swept across every model type, so a new template cannot reintroduce it."""
    spec = dict(SPECS[key], model_type=key)
    spec.setdefault("company", "Deliverable Co")
    data, _ = modeling.build(spec)
    for ws in load_workbook(io.BytesIO(data)):
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not (isinstance(v, str) and v.startswith("=IF(")):
                    continue
                # A guard returning "n/m" still computes a number on the other branch, so only
                # a formula whose BOTH arms are text is a pure text cell.
                arms_are_text = v.count('"') >= 4 and '"n/m"' not in v
                if arms_are_text:
                    assert cell.number_format in ("General", "@"), (
                        f"{key} {ws.title}!{cell.coordinate} returns a word but is formatted "
                        f"{cell.number_format!r}")
