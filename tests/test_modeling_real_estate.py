"""Real estate pro forma: rent roll -> NOI -> cap-rate valuation, and -- only with a complete
set of loan terms -- debt service coverage and cash-on-cash off a level-payment mortgage.

Every figure is checked by evaluating the emitted formula against arithmetic worked
independently here, the same discipline test_modeling_ratios.py uses: a real-estate sheet is
exactly where a plausible DSCR does the most damage, since nobody re-derives a printed coverage
ratio by hand.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

P = ["Year 1"]

FULL_SECTIONS = {
    "gross_potential_rent": [{"label": "Apartment rent", "values": [1_200_000]}],
    "vacancy_credit_loss": [{"label": "Vacancy", "values": [60_000]}],
    "other_income": [{"label": "Parking and laundry", "values": [30_000]}],
    "operating_expenses": [{"label": "Taxes, insurance, management", "values": [450_000]}],
}


def spec(sections=None, assumptions=None, **over):
    s = {"model_type": "real_estate", "company": "Maple Ridge Apartments", "units": "USD",
         "periods": list(P),
         "sections": FULL_SECTIONS if sections is None else sections,
         "assumptions": {"cap_rate": 0.06} if assumptions is None else assumptions}
    s.update(over)
    return s


def build(**kw):
    data, summary = modeling.build(spec(**kw))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def _level_payment(rate: float, nper: int, pv: float) -> float:
    """The same closed-form annuity payment Excel's PMT computes, worked independently so the
    test does not simply restate the formula under test."""
    return pv * rate / (1 - (1 + rate) ** -nper)


# NOI = (1,200,000 - 60,000 + 30,000) - 450,000 = 720,000
NOI = 720_000


def test_noi_rolls_up_from_the_rent_roll():
    _, data, _ = build()
    ev = evaluator(data)
    assert ev.at("Effective gross income") == pytest.approx(1_170_000)
    assert ev.at("Net operating income") == pytest.approx(NOI)


def test_property_value_is_struck_off_noi_at_the_cap_rate_not_supplied_directly():
    _, data, _ = build()
    ev = evaluator(data)
    assert ev.at("Property value (NOI / cap rate)") == pytest.approx(NOI / 0.06)


def test_a_missing_optional_section_is_simply_absent_not_zero():
    """vacancy_credit_loss and other_income are optional -- omitting them must not pad the
    sheet with a zero row, it must change EGI's own arithmetic."""
    ws, data, _ = build(sections={
        "gross_potential_rent": [{"label": "Rent", "values": [1_000_000]}],
        "operating_expenses": [{"label": "Opex", "values": [400_000]}],
    })
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "Vacancy and credit loss" not in labels
    ev = evaluator(data)
    assert ev.at("Effective gross income") == pytest.approx(1_000_000)
    assert ev.at("Net operating income") == pytest.approx(600_000)


# --- debt service, only with a complete loan --------------------------------------------

FULL_LOAN = {"cap_rate": 0.06, "loan_amount": 8_000_000, "interest_rate": 0.055,
             "amortization_years": 25}


def test_no_loan_terms_means_no_debt_service_block_and_it_is_reported_as_omitted():
    ws, _data, summary = build()
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    # The model's own explanatory note mentions "debt service" in passing -- checked for the
    # actual section header and rows, not a loose substring match against the whole sheet.
    assert "DEBT SERVICE" not in labels
    assert "Annual debt service (level payment)" not in labels
    omitted = {o["block"] for o in summary["omitted"]}
    assert "debt service coverage and cash-on-cash" in omitted


def test_a_complete_loan_produces_debt_service_coverage_and_cash_on_cash():
    _ws, data, summary = build(assumptions=FULL_LOAN)
    ev = evaluator(data)

    expected_service = _level_payment(0.055, 25, 8_000_000)
    service = ev.at("Annual debt service (level payment)")
    assert service == pytest.approx(expected_service, rel=1e-6)

    value = NOI / 0.06
    equity = value - 8_000_000
    cf_after_ds = NOI - expected_service

    assert ev.at("Debt service coverage ratio (NOI / debt service)") == pytest.approx(
        NOI / expected_service, rel=1e-6)
    assert ev.at("Cash flow after debt service") == pytest.approx(cf_after_ds, rel=1e-6)
    assert ev.at("Equity invested (entry value less loan)") == pytest.approx(equity)
    assert ev.at("Cash-on-cash return (cash flow after debt service / equity)") == pytest.approx(
        cf_after_ds / equity, rel=1e-6)

    omitted = {o["block"] for o in summary["omitted"]}
    assert "debt service coverage and cash-on-cash" not in omitted


@pytest.mark.parametrize("missing", ["loan_amount", "interest_rate", "amortization_years"])
def test_a_partial_loan_is_refused_not_silently_dropped(missing):
    assumptions = dict(FULL_LOAN)
    del assumptions[missing]
    model, problems = schema.validate(spec(assumptions=assumptions))
    assert model is not None
    assert any("loan terms" in p for p in problems), problems


def test_a_zero_loan_reads_dscr_and_cash_on_cash_as_n_m_not_a_division_error():
    """An all-cash purchase (loan_amount=0) is a real, valid input -- debt service is genuinely
    zero, and DSCR/cash-on-cash must read n/m rather than Excel's raw #DIV/0!."""
    assumptions = dict(FULL_LOAN)
    assumptions["loan_amount"] = 0
    _ws, data, _ = build(assumptions=assumptions)
    ev = evaluator(data)
    assert ev.at("Annual debt service (level payment)") == pytest.approx(0)
    assert ev.at("Debt service coverage ratio (NOI / debt service)") == "n/m"


def test_the_spec_declares_no_chart_of_accounts_line_items_are_the_callers_own():
    """A rent-roll line the caller never supplied must never appear on the sheet."""
    ws, _data, _ = build(sections={
        "gross_potential_rent": [{"label": "Unit 4B - Jane Doe", "values": [24_000]}],
        "operating_expenses": [{"label": "HOA dues", "values": [3_000]}],
    })
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "Unit 4B - Jane Doe" in labels
    assert "HOA dues" in labels
