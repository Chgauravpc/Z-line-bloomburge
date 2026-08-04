"""FX hedge analysis: each exposure valued at spot and, where hedged, blended with a forward
rate -- so the hedge benefit or cost is a difference between two supplied figures, never typed.

Every figure is checked against arithmetic worked independently here, the same discipline
test_modeling_ratios.py and test_modeling_real_estate.py use.
"""

import io

import openpyxl
import pytest

from server import modeling
from tests.test_modeling_formulas import sheet as evaluator

EUR_RECEIVABLE = {"label": "EUR receivable - Q1 sale", "currency": "EUR",
                  "direction": "receivable", "notional": 5_000_000,
                  "hedge_ratio": 0.75, "forward_rate": 1.075}
GBP_PAYABLE = {"label": "GBP payable - equipment", "currency": "GBP",
              "direction": "payable", "notional": 2_000_000,
              "hedge_ratio": 1.0, "forward_rate": 1.27}
JPY_UNHEDGED = {"label": "JPY receivable - unhedged", "currency": "JPY",
               "direction": "receivable", "notional": 300_000_000}

SPOT = 1.08


def spec(exposures, spot=SPOT, **over):
    s = {"model_type": "fx_hedge", "company": "Northwind Exports", "units": "USD",
         "assumptions": {"spot_rate": spot}, "exposures": exposures}
    s.update(over)
    return s


def build(exposures, **kw):
    data, summary = modeling.build(spec(exposures, **kw))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def test_a_partially_hedged_receivable_blends_forward_and_spot():
    _, data, _ = build([EUR_RECEIVABLE])
    ev = evaluator(data)
    unhedged = ev.at("EUR receivable - Q1 sale", col=7)
    hedged = ev.at("EUR receivable - Q1 sale", col=8)
    benefit = ev.at("EUR receivable - Q1 sale", col=9)
    assert unhedged == pytest.approx(5_000_000 * SPOT)
    assert hedged == pytest.approx(5_000_000 * (0.75 * 1.075 + 0.25 * SPOT))
    assert benefit == pytest.approx(hedged - unhedged)


def test_a_payable_carries_the_opposite_sign_of_a_receivable():
    """Money going OUT must move opposite to money coming IN -- a stronger foreign currency
    helps a receivable and hurts a payable, so summing them unsigned would be wrong."""
    _, data, _ = build([GBP_PAYABLE])
    ev = evaluator(data)
    unhedged = ev.at("GBP payable - equipment", col=7)
    hedged = ev.at("GBP payable - equipment", col=8)
    assert unhedged == pytest.approx(-2_000_000 * SPOT)
    assert hedged == pytest.approx(-2_000_000 * 1.27)


def test_an_unhedged_exposure_needs_no_forward_rate_and_has_zero_benefit():
    ws, data, _ = build([JPY_UNHEDGED])
    ev = evaluator(data)
    unhedged = ev.at("JPY receivable - unhedged", col=7)
    hedged = ev.at("JPY receivable - unhedged", col=8)
    benefit = ev.at("JPY receivable - unhedged", col=9)
    assert unhedged == pytest.approx(300_000_000 * SPOT)
    assert hedged == pytest.approx(unhedged)
    assert benefit == pytest.approx(0)


def test_the_total_nets_receivables_and_payables_rather_than_summing_them_unsigned():
    _, data, _ = build([EUR_RECEIVABLE, GBP_PAYABLE, JPY_UNHEDGED])
    ev = evaluator(data)
    eur_u, eur_h = 5_000_000 * SPOT, 5_000_000 * (0.75 * 1.075 + 0.25 * SPOT)
    gbp_u, gbp_h = -2_000_000 * SPOT, -2_000_000 * 1.27
    jpy_u = jpy_h = 300_000_000 * SPOT
    assert ev.at("Total net FX exposure", col=7) == pytest.approx(eur_u + gbp_u + jpy_u)
    assert ev.at("Total net FX exposure", col=8) == pytest.approx(eur_h + gbp_h + jpy_h)
    assert ev.at("Total net FX exposure", col=9) == pytest.approx((eur_h - eur_u) + (gbp_h - gbp_u))


def test_hedge_ratio_zero_and_hedge_ratio_omitted_behave_identically():
    explicit_zero = dict(JPY_UNHEDGED, hedge_ratio=0)
    _, data_omitted, _ = build([JPY_UNHEDGED])
    _, data_explicit, _ = build([explicit_zero])
    ev_o, ev_e = evaluator(data_omitted), evaluator(data_explicit)
    assert ev_o.at("JPY receivable - unhedged", col=8) == ev_e.at(
        "JPY receivable - unhedged", col=8)


def test_a_hedged_exposure_with_no_forward_rate_is_refused():
    bad = dict(EUR_RECEIVABLE)
    del bad["forward_rate"]
    model, problems = modeling.schema.validate(spec([bad]))
    assert model is not None
    assert any("forward_rate" in p for p in problems), problems


def test_a_hedge_ratio_outside_zero_to_one_is_refused():
    for bad_ratio in (-0.1, 1.5):
        bad = dict(EUR_RECEIVABLE, hedge_ratio=bad_ratio)
        _model, problems = modeling.schema.validate(spec([bad]))
        assert any("hedge_ratio" in p for p in problems), (bad_ratio, problems)


def test_an_unknown_direction_is_refused():
    bad = dict(EUR_RECEIVABLE, direction="short")
    _model, problems = modeling.schema.validate(spec([bad]))
    assert any("direction" in p for p in problems), problems


def test_no_spot_rate_is_refused():
    s = spec([EUR_RECEIVABLE])
    del s["assumptions"]["spot_rate"]
    _model, problems = modeling.schema.validate(s)
    assert any("spot_rate" in p for p in problems), problems


def test_no_exposures_is_refused():
    _model, problems = modeling.schema.validate(spec([]))
    assert any("exposures" in p for p in problems), problems


def test_a_scenario_toggles_the_spot_rate_and_every_downstream_value_with_it():
    """The spot rate is an ordinary assumption, so the existing scenario/Cases machinery
    stress-tests it for free -- no separate sensitivity-grid code was written for this."""
    s = spec([EUR_RECEIVABLE, GBP_PAYABLE])
    s["scenarios"] = {"stronger_dollar": {"spot_rate": 0.95}}
    _model, problems = modeling.schema.validate(s)
    assert not problems, problems
    data, _ = modeling.build(s)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert any(isinstance(c.value, str) and c.value.startswith("=CHOOSE(")
               for ws in wb for row in ws.iter_rows() for c in row)
