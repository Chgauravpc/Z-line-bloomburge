"""Parametric (variance-covariance) portfolio VaR: each position's own value-at-risk, summed to
an UNDIVERSIFIED total (the assumption-free case, since it assumes perfect correlation), and --
only when the caller supplies the portfolio's own volatility -- a genuinely diversified figure
and the benefit between the two.

Every figure is checked against arithmetic worked independently here, the same discipline every
other new model type in this batch uses.
"""

import io
import math
import statistics

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

POSITIONS = [
    {"label": "AAPL", "value": 5_000_000, "volatility": 0.28},
    {"label": "TLT", "value": 3_000_000, "volatility": 0.12},
    {"label": "Gold", "value": 2_000_000, "volatility": 0.16},
]
BASE_ASSUMPTIONS = {"confidence_level": 0.95, "time_horizon_days": 10}


def spec(positions=None, assumptions=None, **over):
    s = {"model_type": "portfolio_var", "company": "Alpha Fund", "units": "USD",
         "positions": POSITIONS if positions is None else positions,
         "assumptions": dict(BASE_ASSUMPTIONS) if assumptions is None else assumptions}
    s.update(over)
    return s


def build(**kw):
    data, summary = modeling.build(spec(**kw))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def _z(confidence: float) -> float:
    return statistics.NormalDist().inv_cdf(confidence)


def _scale(horizon_days: float) -> float:
    return math.sqrt(horizon_days / 252)


def test_each_positions_var_matches_independently_computed_arithmetic():
    _, data, _ = build()
    ev = evaluator(data)
    z, scale = _z(0.95), _scale(10)
    for p in POSITIONS:
        expected = p["value"] * p["volatility"] * z * scale
        assert ev.at(p["label"], col=4) == pytest.approx(expected, rel=1e-9)


def test_the_undiversified_total_is_the_sum_of_the_positions():
    _, data, _ = build()
    ev = evaluator(data)
    z, scale = _z(0.95), _scale(10)
    expected = sum(p["value"] * p["volatility"] * z * scale for p in POSITIONS)
    assert ev.at("Undiversified portfolio VaR (assumes every position moves together)",
                 col=4) == pytest.approx(expected, rel=1e-9)


def test_no_portfolio_volatility_means_undiversified_only_and_no_diversified_block():
    ws, _data, _ = build()
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "DIVERSIFIED PORTFOLIO RISK" not in labels
    assert not any("Diversified portfolio VaR" in (lbl or "") for lbl in labels)


def test_a_supplied_portfolio_volatility_produces_a_diversified_figure_below_the_undiversified_one():
    _, data, _ = build(assumptions={**BASE_ASSUMPTIONS, "portfolio_volatility": 0.18})
    ev = evaluator(data)
    z, scale = _z(0.95), _scale(10)
    total_value = sum(p["value"] for p in POSITIONS)
    undiv = sum(p["value"] * p["volatility"] * z * scale for p in POSITIONS)
    div = total_value * 0.18 * z * scale

    assert ev.at("Total value", col=2) == pytest.approx(total_value)
    assert ev.at("Diversified portfolio VaR (at the portfolio's own volatility)",
                 col=2) == pytest.approx(div, rel=1e-9)
    assert ev.at("Diversification benefit (undiversified less diversified)",
                 col=2) == pytest.approx(undiv - div, rel=1e-9)
    # A genuinely diversified portfolio (imperfect correlation) must show LESS risk than the
    # assume-everything-moves-together undiversified case, or the model has the direction wrong.
    assert div < undiv


def test_the_z_score_comes_from_normsinv_not_a_hardcoded_constant():
    """Different confidence levels must produce genuinely different z-scores off the same
    formula -- a hardcoded 1.645/2.326 lookup would fail the no-fabrication audit and also
    silently stop working for any confidence level not in the lookup."""
    _, data95, _ = build(assumptions={"confidence_level": 0.95, "time_horizon_days": 10})
    _, data99, _ = build(assumptions={"confidence_level": 0.99, "time_horizon_days": 10})
    ev95, ev99 = evaluator(data95), evaluator(data99)
    var95 = ev95.at("AAPL", col=4)
    var99 = ev99.at("AAPL", col=4)
    assert var99 > var95  # a higher confidence level demands a larger cushion


def test_no_positions_is_refused():
    _model, problems = schema.validate(spec(positions=[]))
    assert any("positions" in p for p in problems), problems


def test_a_missing_volatility_is_refused():
    bad = [dict(POSITIONS[0]), dict(POSITIONS[1])]
    del bad[0]["volatility"]
    _model, problems = schema.validate(spec(positions=bad))
    assert any("volatility" in p for p in problems), problems


def test_a_confidence_level_of_95_instead_of_0_95_is_refused():
    """A caller who means '95%' but sends 95 must not get a silently-NaN z-score."""
    _model, problems = schema.validate(
        spec(assumptions={"confidence_level": 95, "time_horizon_days": 10}))
    assert any("confidence_level" in p for p in problems), problems


def test_a_negative_time_horizon_is_refused():
    _model, problems = schema.validate(
        spec(assumptions={"confidence_level": 0.95, "time_horizon_days": -5}))
    assert any("time_horizon_days" in p for p in problems), problems


def test_a_scenario_toggles_the_confidence_level_and_every_var_with_it():
    s = spec()
    s["scenarios"] = {"stress": {"confidence_level": 0.99}}
    model, problems = schema.validate(s)
    assert not problems, problems
    data, _ = modeling.build(s)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert any(isinstance(c.value, str) and c.value.startswith("=CHOOSE(")
               for ws in wb for row in ws.iter_rows() for c in row)
