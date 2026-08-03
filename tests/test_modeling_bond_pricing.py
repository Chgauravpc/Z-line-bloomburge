"""Bond pricing: PV of a generated coupon schedule at a given yield, plus a reduced-form
(hazard-rate) default probability read on an optional credit spread.

Every figure is checked against arithmetic worked independently here, the same discipline
test_modeling_ratios.py, test_modeling_real_estate.py and test_modeling_fx_hedge.py use.
"""

import io
import math

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

BASE = {"face_value": 1000, "coupon_rate": 0.05, "coupons_per_year": 2,
        "years_to_maturity": 3, "discount_rate": 0.06}


def spec(assumptions=None, **over):
    s = {"model_type": "bond_pricing", "company": "Acme Corp Note", "units": "USD",
         "assumptions": dict(BASE) if assumptions is None else assumptions}
    s.update(over)
    return s


def build(**kw):
    data, summary = modeling.build(spec(**kw))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def _price(face_value, coupon_rate, coupons_per_year, years_to_maturity, discount_rate) -> float:
    n = round(coupons_per_year * years_to_maturity)
    coupon = face_value * coupon_rate / coupons_per_year
    rate = discount_rate / coupons_per_year
    pv = sum(coupon / (1 + rate) ** t for t in range(1, n + 1))
    pv += face_value / (1 + rate) ** n
    return pv


def test_the_price_matches_an_independently_computed_present_value():
    _, data, _ = build()
    ev = evaluator(data)
    expected = _price(**BASE)
    assert ev.at("Bond price (PV of all cash flows)") == pytest.approx(expected)
    assert ev.at("Price as % of face value") == pytest.approx(expected / BASE["face_value"])


def test_a_bond_priced_at_its_coupon_rate_trades_at_par():
    """The textbook check: when the yield equals the coupon rate, price = face value exactly,
    to within floating-point rounding across six discounted periods."""
    _, data, _ = build(assumptions={**BASE, "discount_rate": BASE["coupon_rate"]})
    ev = evaluator(data)
    assert ev.at("Bond price (PV of all cash flows)") == pytest.approx(1000, rel=1e-9)


def test_a_higher_yield_than_the_coupon_prices_the_bond_below_par():
    _, data, _ = build(assumptions={**BASE, "discount_rate": 0.08})
    ev = evaluator(data)
    assert ev.at("Bond price (PV of all cash flows)") < 1000


def test_the_final_period_repays_principal_and_no_other_period_does():
    ws, _data, _ = build()
    n = round(BASE["coupons_per_year"] * BASE["years_to_maturity"])
    row = next(c.row for c in ws["A"] if c.value == "Principal repayment")
    values = [ws.cell(row, 2 + i).value for i in range(n)]
    assert values[:-1] == ["=0"] * (n - 1)
    assert values[-1] == f"=$B${next(c.row for c in ws['A'] if c.value == 'Face value')}"


def test_no_credit_spread_means_no_credit_risk_block():
    ws, _data, _ = build()
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "CREDIT RISK" not in labels


def test_a_complete_credit_spread_pair_produces_the_hazard_rate_model():
    _, data, _ = build(assumptions={**BASE, "credit_spread": 0.02, "recovery_rate": 0.4})
    ev = evaluator(data)
    hazard = 0.02 / (1 - 0.4)
    assert ev.at("Implied hazard rate (credit spread / (1 - recovery))") == pytest.approx(hazard)
    assert ev.at("Implied 1-year default probability") == pytest.approx(1 - math.exp(-hazard))
    survival = math.exp(-hazard * BASE["years_to_maturity"])
    assert ev.at("Cumulative survival probability to maturity") == pytest.approx(survival)
    assert ev.at("Cumulative default probability to maturity") == pytest.approx(1 - survival)


def test_a_credit_spread_with_no_recovery_rate_is_refused():
    model, problems = schema.validate(spec(assumptions={**BASE, "credit_spread": 0.02}))
    assert model is not None
    assert any("recovery_rate" in p for p in problems), problems


def test_a_recovery_rate_with_no_credit_spread_is_refused():
    _model, problems = schema.validate(spec(assumptions={**BASE, "recovery_rate": 0.4}))
    assert any("credit_spread" in p for p in problems), problems


def test_a_recovery_rate_outside_zero_to_one_is_refused():
    _model, problems = schema.validate(
        spec(assumptions={**BASE, "credit_spread": 0.02, "recovery_rate": 1.2}))
    assert any("recovery_rate" in p for p in problems), problems


def test_a_fractional_period_count_is_refused():
    """years_to_maturity x coupons_per_year must be a whole number of coupon periods."""
    _model, problems = schema.validate(
        spec(assumptions={**BASE, "years_to_maturity": 2.5, "coupons_per_year": 1}))
    assert any("whole number of coupon periods" in p for p in problems), problems


def test_missing_required_assumptions_are_named_individually():
    _model, problems = schema.validate(spec(assumptions={"face_value": 1000}))
    joined = " ".join(problems)
    for key in ("coupon_rate", "coupons_per_year", "years_to_maturity", "discount_rate"):
        assert key in joined, (key, problems)


def test_a_scenario_toggles_the_yield_and_the_price_with_it():
    s = spec()
    s["scenarios"] = {"rates_up": {"discount_rate": 0.09}}
    model, problems = schema.validate(s)
    assert not problems, problems
    data, _ = modeling.build(s)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert any(isinstance(c.value, str) and c.value.startswith("=CHOOSE(")
               for ws in wb for row in ws.iter_rows() for c in row)
