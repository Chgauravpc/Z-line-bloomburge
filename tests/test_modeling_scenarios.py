"""Base / upside / downside cases over the assumption block.

The mechanism is one cell and a `CHOOSE`, and the reason that is enough is the invariant the
whole engine already keeps: nothing downstream holds a number, every formula reaches its driver
through the assumption CELL. So making that cell a choice propagates through the bridge, the
sweep, the returns and the sensitivity grid without any of them knowing cases exist.

These tests check the propagation, not the arithmetic of any one case -- the arithmetic is
already covered per model type. What can go wrong here is a case that toggles the label and not
the model, or one that quietly fails to reach a downstream block.
"""

import copy
import io

import pytest
from openpyxl import load_workbook

from server import modeling
from server.modeling import schema

from tests.model_specs import SPECS
from tests.test_modeling_formulas import (
    DCF_ASSUMPTIONS,
    Evaluator,
    independent_dcf,
    sheet,
)

UP = {"revenue_growth": 0.10, "ebit_margin": 0.24}
DOWN = {"revenue_growth": 0.02, "wacc": 0.11}


def _dcf(**over):
    spec = {
        "model_type": "dcf",
        "company": "Northern Grid Co",
        "periods": ["FY2023", "FY2024"],
        "forecast_periods": ["FY2025", "FY2026", "FY2027"],
        "sections": {"revenue": [{"label": "Turbine capacity payments",
                                  "values": [400.0, 460.0]}]},
        "assumptions": dict(DCF_ASSUMPTIONS),
        "scenarios": {"upside": dict(UP), "downside": dict(DOWN)},
    }
    spec.update(over)
    data, summary = modeling.build(spec)
    return data, summary


def _case(data, n: int):
    """The workbook with the case selector set to `n`, ready to evaluate."""
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    row = next(c.row for c in ws["A"] if str(c.value or "").startswith("CASE ("))
    ws.cell(row, 2).value = n
    return Evaluator(wb, ws)


# --- the mechanism ------------------------------------------------------------------------

def test_a_spec_without_scenarios_is_unchanged():
    """No case row, no CHOOSE, no extra columns -- the block a reader has always seen."""
    data, summary = _dcf(scenarios=None)
    ws = load_workbook(io.BytesIO(data)).active
    labels = [c.value for c in ws["A"] if c.value]
    assert not any(str(x).startswith("CASE (") for x in labels)
    assert not any(isinstance(c.value, str) and "CHOOSE(" in c.value
                   for row in ws.iter_rows() for c in row)
    assert summary["scenarios"] == {}


def test_only_the_assumptions_a_case_varies_become_a_choice():
    """An assumption no case touches stays an ordinary editable input. Wrapping all of them
    would make the block unreadable and imply variation that is not there."""
    data, _ = _dcf()
    ws = load_workbook(io.BytesIO(data)).active
    varied, fixed = {}, {}
    for c in ws["A"]:
        if not c.value or c.row < 7:
            continue
        v = ws.cell(c.row, 2).value
        if isinstance(v, str) and v.startswith("=CHOOSE("):
            varied[c.value] = c.row
        elif isinstance(v, (int, float)):
            fixed[c.value] = c.row
    assert set(varied) == {"Revenue growth", "EBIT margin", "WACC (discount rate)"}
    assert "Terminal growth rate" in fixed and "Net debt" in fixed


def test_each_case_column_holds_the_value_that_case_uses():
    data, _ = _dcf()
    ws = load_workbook(io.BytesIO(data)).active
    heads = {ws.cell(7, c).value: c for c in range(2, 8) if ws.cell(7, c).value}
    assert list(heads) == ["Active", "Base", "Upside", "Downside"]
    row = next(c.row for c in ws["A"] if c.value == "Revenue growth")
    assert ws.cell(row, heads["Base"]).value == pytest.approx(DCF_ASSUMPTIONS["revenue_growth"])
    assert ws.cell(row, heads["Upside"]).value == pytest.approx(UP["revenue_growth"])
    assert ws.cell(row, heads["Downside"]).value == pytest.approx(DOWN["revenue_growth"])
    # A case that does not vary a driver repeats the base value rather than blanking it: the
    # column has to be a complete, editable set of inputs on its own.
    wacc = next(c.row for c in ws["A"] if c.value == "WACC (discount rate)")
    assert ws.cell(wacc, heads["Upside"]).value == pytest.approx(DCF_ASSUMPTIONS["wacc"])
    assert ws.cell(wacc, heads["Downside"]).value == pytest.approx(DOWN["wacc"])


def test_the_selector_starts_on_the_base_case():
    data, _ = _dcf()
    ws = load_workbook(io.BytesIO(data)).active
    row = next(c.row for c in ws["A"] if str(c.value or "").startswith("CASE ("))
    assert ws.cell(row, 2).value == 1
    assert ws.cell(row, 1).value == "CASE (1=Base 2=Upside 3=Downside)"


# --- propagation --------------------------------------------------------------------------

@pytest.mark.parametrize("n,over", [(1, {}), (2, UP), (3, DOWN)])
def test_every_case_reproduces_an_independently_computed_valuation(n, over):
    """The point of the whole feature: switch the cell and the model is a different model.

    Checked against the same from-scratch DCF the base case is checked against, with the case's
    overrides applied -- so this fails if a case reaches the assumption block but not the bridge,
    the terminal value or the equity bridge.
    """
    data, _ = _dcf()
    s = _case(data, n)
    a = {**DCF_ASSUMPTIONS, **over}
    ev, per_share = independent_dcf(460.0, 3, a)
    assert s.at("Enterprise value") == pytest.approx(ev, abs=1e-9)
    assert s.at("Implied value per share") == pytest.approx(per_share, abs=1e-9)


def test_the_cases_are_actually_different_valuations():
    """Guards against a CHOOSE that resolves to the same column three times -- which would pass
    every test above if the overrides happened not to bite."""
    data, _ = _dcf()
    vals = [_case(data, n).at("Implied value per share") for n in (1, 2, 3)]
    assert vals[1] > vals[0] > vals[2], vals


def test_the_sensitivity_grid_recentres_on_the_selected_case():
    """The grid steps around the ACTIVE WACC, so on the downside case its centre must be the
    downside valuation -- not a grid still anchored to the base case beside a moved model."""
    data, _ = _dcf()
    for n in (1, 3):
        s = _case(data, n)
        cells = [(c.row, c.column) for row in s.ws.iter_rows() for c in row
                 if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
        rows, cols = sorted({r for r, _ in cells}), sorted({c for _, c in cells})
        centre = s.ws.cell(rows[2], cols[2]).coordinate
        assert s.value(centre) == pytest.approx(s.at("Implied value per share"), abs=1e-9)


def test_a_case_drives_a_debt_schedule_sweep():
    """Not a DCF: cases have to work on any model with an assumption block, and the sweep is the
    hardest propagation in the engine -- a roll-forward whose every period reads the prior one."""
    spec = copy.deepcopy(SPECS["debt_schedule"])
    spec["model_type"] = "debt_schedule"
    spec["company"] = "Case Co"
    base = spec["assumptions"].get("sweep_pct")
    assert isinstance(base, (int, float)), "fixture must sweep for this test to mean anything"
    spec["scenarios"] = {"downside": {"sweep_pct": 0.0}}
    data, _ = modeling.build(spec)
    closing = [_case(data, n).at("Total closing debt", col=2) for n in (1, 2)]
    assert closing[1] > closing[0], (
        f"a case that switches the sweep off must leave more debt outstanding: {closing}")
    # And the cash it did not spend has to be somewhere.
    cash = [_case(data, n).at("Cash balance, closing", col=2) for n in (1, 2)]
    assert cash[1] > cash[0], cash


# --- the guarantee ------------------------------------------------------------------------

def test_a_scenario_workbook_still_invents_no_figure():
    """The whole-workbook audit, re-run with cases on. Every number must be one the caller
    supplied -- in the base block or in a case -- bar the case index itself, which is a selector
    like a column heading and not financial data."""
    spec_numbers = {v for d in (DCF_ASSUMPTIONS, UP, DOWN) for v in d.values()}
    spec_numbers |= {400.0, 460.0}
    spec_numbers |= {-v for v in spec_numbers}
    data, _ = _dcf()
    ws = load_workbook(io.BytesIO(data)).active
    case_row = next(c.row for c in ws["A"] if str(c.value or "").startswith("CASE ("))
    unexplained = []
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, bool) or not isinstance(c.value, (int, float)):
                continue
            if float(c.value) in spec_numbers:
                continue
            if c.row == case_row and c.column == 2:
                continue
            if ws.cell(c.row, 1).value == "Discount period (years)":
                continue
            unexplained.append(f"{c.coordinate}={c.value!r} on {ws.cell(c.row, 1).value!r}")
    assert not unexplained, unexplained


def test_the_summary_reports_the_cases():
    _, summary = _dcf()
    assert summary["scenarios"] == {"upside": UP, "downside": DOWN}


# --- validation ---------------------------------------------------------------------------

def _problems(**over):
    spec = {
        "model_type": "dcf", "company": "X",
        "periods": ["FY2024"], "forecast_periods": ["FY2025", "FY2026"],
        "sections": {"revenue": [{"label": "Rev", "values": [100.0]}]},
        "assumptions": dict(DCF_ASSUMPTIONS),
    }
    spec.update(over)
    return schema.validate(spec)[1]


def test_a_scenario_varying_something_that_is_not_an_assumption_is_refused():
    problems = _problems(scenarios={"upside": {"revenue_grwoth": 0.1}})
    assert any("revenue_grwoth" in p and "not an assumption" in p for p in problems), problems


def test_a_scenario_cannot_be_called_base():
    problems = _problems(scenarios={"base": {"wacc": 0.1}})
    assert any("must not include a 'base' case" in p for p in problems), problems


def test_a_scenario_must_override_something_the_base_case_states():
    """Otherwise there is no base cell for the CHOOSE to sit on and the case silently vanishes."""
    a = {k: v for k, v in DCF_ASSUMPTIONS.items() if k != "exit_multiple"}
    problems = _problems(assumptions=a, scenarios={"upside": {"exit_multiple": 11.0}})
    assert any("base-case value for 'exit_multiple'" in p for p in problems), problems


@pytest.mark.parametrize("bad,expect", [
    ([{"wacc": 0.1}], "must be a dict"),
    ({"upside": 0.1}, "needs the assumptions it changes"),
    ({"upside": {}}, "needs the assumptions it changes"),
    ({"upside": {"wacc": "high"}}, "must give a number"),
])
def test_a_malformed_scenario_block_is_refused(bad, expect):
    assert any(expect in p for p in _problems(scenarios=bad)), _problems(scenarios=bad)


def test_too_many_cases_are_refused():
    cases = {f"case{i}": {"wacc": 0.08 + i / 100} for i in range(6)}
    assert any("at most" in p and "scenarios" in p for p in _problems(scenarios=cases))


def test_a_case_that_crosses_g_over_wacc_is_refused():
    """The base case is fine and the downside is not -- exactly the combination a reader would
    otherwise discover by toggling to case 2 and reading a negative value per share."""
    problems = _problems(scenarios={"downside": {"wacc": 0.015}})
    assert any("scenario 'downside'" in p and "g < WACC" in p for p in problems), problems


def test_scenarios_on_a_model_with_no_assumption_block_are_refused():
    """Rather than accepted and dropped, which would leave the reply describing cases the
    workbook does not have."""
    spec = copy.deepcopy(SPECS["comps"])
    spec["model_type"] = "comps"
    spec["scenarios"] = {"upside": {"wacc": 0.1}}
    problems = schema.validate(spec)[1]
    assert any("no assumption block" in p for p in problems), problems


@pytest.mark.parametrize("key", sorted(SPECS))
def test_every_model_type_either_takes_a_case_or_says_why_not(key):
    """No model type may accept a scenario block and ignore it. Either the case reaches the
    workbook as a CHOOSE, or validation refuses it."""
    spec = copy.deepcopy(SPECS[key])
    spec["model_type"] = key
    spec.setdefault("company", "Case Co")
    keys = schema.assumption_keys(schema.get(key))
    supplied = [k for k in keys if isinstance((spec.get("assumptions") or {}).get(k),
                                              (int, float))]
    if not supplied:
        spec["scenarios"] = {"upside": {"anything": 1.0}}
        assert schema.validate(spec)[1], f"{key} accepted a scenario it cannot build"
        return
    spec["scenarios"] = {"upside": {supplied[0]: (spec["assumptions"][supplied[0]] or 0.0) / 2}}
    model, problems = schema.validate(spec)
    assert not problems, problems
    data, _ = modeling.build(spec)
    wb = load_workbook(io.BytesIO(data))
    assert any(isinstance(c.value, str) and c.value.startswith("=CHOOSE(")
               for ws in wb for row in ws.iter_rows() for c in row), (
        f"{key} accepted a scenario but no cell chooses on it")
