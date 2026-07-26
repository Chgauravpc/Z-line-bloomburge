"""What the engine LEFT OUT, and why.

Validation covers what a model cannot be built without. This covers the other half: blocks that
are legitimately optional, so a spec missing their drivers builds happily and quietly lacks them.

That gap is not theoretical. Driven by the live agent, a merger asked for with write-ups and a
combined balance sheet came back without either on four runs in five, and nothing in the workbook
or the reply said so. A file that is silently LESS than what was asked for is the same failure as
a wrong figure: the reader cannot tell.
"""

import pytest

from server import modeling
from server.modeling import schema

from tests.model_specs import SPECS


def spec_without(model_key, **drop):
    """A valid spec with named fields removed, to provoke a specific omission."""
    import copy
    s = copy.deepcopy(SPECS[model_key])
    s["model_type"] = model_key
    s.setdefault("company", "Omission Co")
    for path in drop.get("paths", []):
        obj, *rest = path.split(".")
        target = s.get(obj)
        if isinstance(target, dict) and rest:
            target.pop(rest[0], None)
    return s


def blocks(spec):
    _data, summary = modeling.build(spec)
    return {o["block"]: o for o in summary.get("omitted", [])}


def test_a_complete_spec_omits_nothing():
    """The fixtures exercise every optional block, so anything reported here is a false alarm --
    and a false alarm would train the copilot to ignore the field."""
    for key in ("merger", "income_statement", "three_statement"):
        s = dict(SPECS[key], model_type=key)
        s.setdefault("company", "Omission Co")
        assert blocks(s) == {}, f"{key} reported an omission on a complete spec"


def test_every_model_type_reports_a_list_even_when_empty():
    for key in sorted(SPECS):
        s = dict(SPECS[key], model_type=key)
        s.setdefault("company", "Omission Co")
        _data, summary = modeling.build(s)
        assert isinstance(summary.get("omitted"), list)


def test_no_book_equity_reports_the_allocation_and_the_balance_sheet():
    s = spec_without("merger", paths=["target.book_equity"])
    got = blocks(s)
    assert "purchase price allocation" in got
    assert "pro-forma combined balance sheet" in got
    assert "BEFORE purchase accounting" in got["purchase price allocation"]["consequence"]


def test_missing_intangible_life_says_the_accretion_is_overstated():
    """The direction matters. 'A charge is missing' is a fact; 'the accretion is overstated' is
    what the reader needs to know about it."""
    s = spec_without("merger", paths=[])
    s["assumptions"] = {k: v for k, v in s["assumptions"].items() if k != "intangible_life"}
    got = blocks(s)
    assert "amortisation of acquired intangibles" in got
    assert "OVERSTATED" in got["amortisation of acquired intangibles"]["consequence"]


@pytest.mark.parametrize("path", ["acquirer.assets", "acquirer.liabilities",
                                  "target.assets", "target.liabilities"])
def test_the_balance_sheet_is_reported_missing_if_any_side_is_incomplete(path):
    got = blocks(spec_without("merger", paths=[path]))
    assert "pro-forma combined balance sheet" in got


def test_an_untagged_da_line_reports_the_missing_ebitda_row():
    import copy
    s = copy.deepcopy(SPECS["income_statement"])
    s["model_type"] = "income_statement"
    s.setdefault("company", "Omission Co")
    for row in s["sections"].get("operating_expenses", []):
        row.pop("role", None)
    got = blocks(s)
    assert "EBITDA reconciliation" in got
    assert "role='da'" in got["EBITDA reconciliation"]["needs"]


def test_every_omission_names_a_driver_and_a_consequence():
    """A bare 'this is missing' is not actionable. The copilot is told to pass both on, so both
    have to be there."""
    s = spec_without("merger", paths=["target.book_equity"])
    _data, summary = modeling.build(s)
    assert summary["omitted"]
    for o in summary["omitted"]:
        assert o["block"] and o["needs"] and o["consequence"]
