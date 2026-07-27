"""The merger model, whose output is accretion or dilution.

The arithmetic is checked by evaluating the emitted formulas against figures worked by hand, but the
test that actually proves the model is the **breakeven round-trip**: feed the synergies the sheet says
are needed for EPS neutrality back in as an input, and pro-forma EPS must land exactly on the
acquirer's standalone EPS. That closes the loop through the whole model -- consideration mix, new
shares, interest, foregone interest, tax -- and an error anywhere in it would break the identity.

Also pinned: the three ways of paying are not interchangeable. Cash costs foregone interest, debt
costs interest, stock costs shares, and a deal accretive on one mix can be dilutive on another.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

ACQUIRER = {"name": "BigCo", "net_income": 800.0, "pretax_income": 1000.0,
            "shares": 400.0, "price": 60.0}
TARGET = {"name": "SmallCo", "net_income": 160.0, "pretax_income": 200.0,
          "shares": 100.0, "price": 30.0}
ASSUMPTIONS = {"offer_price": 40.0, "cash_pct": 0.4, "stock_pct": 0.5, "debt_pct": 0.1,
               "cost_of_debt": 0.06, "interest_on_cash": 0.03, "tax_rate": 0.20,
               "synergies": 50.0, "transaction_fee_pct": 0.01}

# Worked by hand once, reused below.
PRICE = ASSUMPTIONS["offer_price"] * TARGET["shares"]        # 4000
FEES = PRICE * ASSUMPTIONS["transaction_fee_pct"]            # 40
CASH = PRICE * ASSUMPTIONS["cash_pct"]                       # 1600
STOCK = PRICE * ASSUMPTIONS["stock_pct"]                     # 2000
NEW_DEBT = PRICE * ASSUMPTIONS["debt_pct"]                   # 400
NEW_SHARES = STOCK / ACQUIRER["price"]                       # 33.33
PF_SHARES = ACQUIRER["shares"] + NEW_SHARES                  # 433.33

# Pro-forma earnings start from both sides' REPORTED net income, so each keeps its own effective
# tax rate, and only the DEAL ADJUSTMENTS are taxed. The previous construction added the two
# PRE-TAX incomes and applied one assumed rate to the total, which re-taxed the acquirer's own
# earnings -- an acquirer on a 28.6% effective rate against a 21% assumption showed 13.05%
# accretion where the truth was 3.45%. Fees sit BELOW the tax line: they are expensed under ASC
# 805 but are largely non-deductible facilitative costs, so the old full tax shield flattered them.
COMBINED_NI = ACQUIRER["net_income"] + TARGET["net_income"]            # 960
ADJUSTMENTS = (ASSUMPTIONS["synergies"]
               - NEW_DEBT * ASSUMPTIONS["cost_of_debt"]
               - CASH * ASSUMPTIONS["interest_on_cash"])               # -22
ADJ_TAX = -ADJUSTMENTS * ASSUMPTIONS["tax_rate"]                       # +4.4
PF_NI = COMBINED_NI + ADJUSTMENTS + ADJ_TAX - FEES                     # 902.4
SA_EPS = ACQUIRER["net_income"] / ACQUIRER["shares"]                   # 2.00
PF_EPS = PF_NI / PF_SHARES                                             # 2.0825
PF_EPS_PRE_SYN = (PF_NI - ASSUMPTIONS["synergies"]
                  * (1 - ASSUMPTIONS["tax_rate"])) / PF_SHARES         # 1.9902

L_PRICE = "Purchase price for the equity (offer x target shares)"
L_PREM = "Premium to the target's share price"
L_CHECK = "Check: consideration less purchase price (must be 0)"
L_NEWSH = "New shares issued (stock consideration / acquirer price)"
L_PFSH = "Pro-forma shares outstanding"
L_COMBINED = "Combined net income (as reported, both sides)"
L_ADJ = "Total deal adjustments, pre-tax"
L_PFNI = "Pro-forma net income"
L_SA_EPS = "Acquirer standalone EPS"
L_PF_EPS = "Pro-forma EPS, with synergies"
L_PF_EPS_PRE = "Pro-forma EPS, before synergies"
L_ACC_PCT = "Accretion / (dilution) %"
L_ACC_PCT_PRE = "Accretion / (dilution) %, before synergies"
L_BREAKEVEN = "Synergies required to break even"


def spec(**over):
    s = {"model_type": "merger", "company": "BigCo / SmallCo", "units": "USD millions",
         "acquirer": dict(ACQUIRER), "target": dict(TARGET), "assumptions": dict(ASSUMPTIONS)}
    s["assumptions"].update(over.pop("assumptions", {}))
    s.update(over)
    return s


def build(**over):
    data, summary = modeling.build(spec(**over))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


# --- the arithmetic ---------------------------------------------------------------------

@pytest.mark.parametrize("label,expected", [
    (L_PRICE, PRICE),
    (L_PREM, ASSUMPTIONS["offer_price"] / TARGET["price"] - 1),
    ("Transaction fees", FEES),
    ("  Cash", CASH),
    ("  Stock", STOCK),
    ("  New debt", NEW_DEBT),
    (L_NEWSH, NEW_SHARES),
    (L_PFSH, PF_SHARES),
    (L_COMBINED, COMBINED_NI),
    (L_ADJ, ADJUSTMENTS),
    (L_PFNI, PF_NI),
    (L_SA_EPS, SA_EPS),
    (L_PF_EPS, PF_EPS),
    (L_PF_EPS_PRE, PF_EPS_PRE_SYN),
    (L_ACC_PCT_PRE, PF_EPS_PRE_SYN / SA_EPS - 1),
    ("Accretion / (dilution) per share", PF_EPS - SA_EPS),
    (L_ACC_PCT, PF_EPS / SA_EPS - 1),
])
def test_each_figure_computes_what_it_should(label, expected):
    _ws, data, _s = build()
    assert evaluator(data).at(label) == pytest.approx(expected)


def test_the_consideration_adds_up_to_the_purchase_price():
    _ws, data, _s = build()
    assert evaluator(data).at(L_CHECK) == pytest.approx(0.0, abs=1e-9)


def test_every_derived_figure_is_a_formula():
    ws, _d, _s = build()
    for label in (L_PRICE, L_NEWSH, L_PFSH, L_ADJ, L_PFNI, L_SA_EPS, L_PF_EPS, L_ACC_PCT,
                  L_BREAKEVEN):
        row = next(c.row for c in ws["A"] if c.value == label)
        v = ws.cell(row, 2).value
        assert isinstance(v, str) and v.startswith("="), f"{label} = {v!r}"


def test_the_supplied_figures_are_the_only_literals():
    ws, _d, _s = build()
    allowed = set(ACQUIRER.values()) | set(TARGET.values()) | set(ASSUMPTIONS.values())
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


# --- the breakeven round-trip -----------------------------------------------------------

def test_the_breakeven_synergies_actually_break_even():
    """The strongest check available here. Take the synergies the sheet says are needed for EPS
    neutrality, feed them back in as the input, and pro-forma EPS must land exactly on standalone
    EPS. That closes the loop through the consideration mix, the new shares, both interest lines and
    tax -- an error anywhere in the chain breaks the identity."""
    _ws, data, _s = build()
    needed = evaluator(data).at(L_BREAKEVEN)

    _ws2, data2, _s2 = build(assumptions={"synergies": needed})
    ev = evaluator(data2)
    assert ev.at(L_PF_EPS) == pytest.approx(ev.at(L_SA_EPS), rel=1e-9)
    assert ev.at(L_ACC_PCT) == pytest.approx(0.0, abs=1e-9)


def test_breakeven_is_below_the_assumed_synergies_when_the_deal_is_accretive():
    """Read plainly: this deal works on LESS than the synergies assumed, and the sheet should say
    by how much. (It used to require none at all, before fees stopped receiving a tax shield they
    are not entitled to -- the deal is genuinely a little tighter than the model used to claim.)"""
    _ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at(L_ACC_PCT) > 0
    assert ev.at(L_BREAKEVEN) < ASSUMPTIONS["synergies"]


def test_breakeven_is_positive_when_the_deal_needs_help():
    """An expensive offer funded with cheap-looking stock: dilutive until synergies arrive."""
    _ws, data, _s = build(assumptions={"offer_price": 90.0, "synergies": 0.0})
    ev = evaluator(data)
    assert ev.at(L_ACC_PCT) < 0, "the setup should be dilutive"
    assert ev.at(L_BREAKEVEN) > 0


def test_the_breakeven_round_trip_holds_for_the_dilutive_case_too():
    _ws, data, _s = build(assumptions={"offer_price": 90.0, "synergies": 0.0})
    needed = evaluator(data).at(L_BREAKEVEN)
    _ws2, data2, _s2 = build(assumptions={"offer_price": 90.0, "synergies": needed})
    ev = evaluator(data2)
    assert ev.at(L_PF_EPS) == pytest.approx(ev.at(L_SA_EPS), rel=1e-9)


# --- the mix is not interchangeable -----------------------------------------------------

def test_an_all_cash_deal_issues_no_shares():
    _ws, data, _s = build(assumptions={"cash_pct": 1.0, "stock_pct": 0.0, "debt_pct": 0.0})
    ev = evaluator(data)
    assert ev.at(L_NEWSH) == pytest.approx(0.0)
    assert ev.at(L_PFSH) == pytest.approx(ACQUIRER["shares"])


def test_an_all_cash_deal_still_costs_the_foregone_interest():
    """Leaving this out makes every cash deal look better than it is: the acquirer gives up the
    return it was earning on the balance it spent."""
    _ws, data, _s = build(assumptions={"cash_pct": 1.0, "stock_pct": 0.0, "debt_pct": 0.0,
                                       "synergies": 0.0, "transaction_fee_pct": 0.0})
    ev = evaluator(data)
    # The adjustments row is the DEAL's own income and expense, not the two companies combined.
    assert ev.at(L_ADJ) == pytest.approx(-PRICE * ASSUMPTIONS["interest_on_cash"])
    assert ev.at(L_COMBINED) == pytest.approx(COMBINED_NI)


def test_an_all_stock_deal_costs_shares_and_no_interest():
    _ws, data, _s = build(assumptions={"cash_pct": 0.0, "stock_pct": 1.0, "debt_pct": 0.0,
                                       "synergies": 0.0, "transaction_fee_pct": 0.0})
    ev = evaluator(data)
    assert ev.at(L_NEWSH) == pytest.approx(PRICE / ACQUIRER["price"])
    # No cash spent, no debt raised and no synergies, so the deal adjusts earnings by nothing.
    assert ev.at(L_ADJ) == pytest.approx(0.0)
    assert ev.at(L_PFNI) == pytest.approx(COMBINED_NI)


def test_the_same_deal_can_be_accretive_on_one_mix_and_dilutive_on_another():
    """The reason the mix is the spine of the model rather than a detail."""
    _ws, cash_funded, _s = build(assumptions={"cash_pct": 1.0, "stock_pct": 0.0, "debt_pct": 0.0,
                                              "synergies": 0.0})
    _ws2, stock_funded, _s2 = build(assumptions={"cash_pct": 0.0, "stock_pct": 1.0,
                                                 "debt_pct": 0.0, "synergies": 0.0})
    cash_acc = evaluator(cash_funded).at(L_ACC_PCT)
    stock_acc = evaluator(stock_funded).at(L_ACC_PCT)
    assert cash_acc != pytest.approx(stock_acc), "the funding mix has to change the answer"


def test_a_cheaper_acquirer_share_price_dilutes_more_for_the_same_cheque():
    """Stock is issued at the acquirer's own price, which is why stock deals favour the
    higher-rated buyer."""
    _ws, expensive, _s = build()
    _ws2, cheap, _s2 = build(acquirer=dict(ACQUIRER, price=30.0))
    assert evaluator(cheap).at(L_PFSH) > evaluator(expensive).at(L_PFSH)
    assert evaluator(cheap).at(L_ACC_PCT) < evaluator(expensive).at(L_ACC_PCT)


def test_synergies_move_the_answer_the_right_way():
    _ws, without, _s = build(assumptions={"synergies": 0.0})
    _ws2, with_syn, _s2 = build(assumptions={"synergies": 200.0})
    assert evaluator(with_syn).at(L_ACC_PCT) > evaluator(without).at(L_ACC_PCT)


# --- optional inputs --------------------------------------------------------------------

def test_no_synergies_and_no_fees_still_builds():
    s = spec()
    del s["assumptions"]["synergies"]
    del s["assumptions"]["transaction_fee_pct"]
    data, _summary = modeling.build(s)
    ev = evaluator(data)
    assert ev.at(L_ADJ) == pytest.approx(
        -NEW_DEBT * ASSUMPTIONS["cost_of_debt"] - CASH * ASSUMPTIONS["interest_on_cash"])


def test_the_premium_line_is_omitted_without_a_target_price():
    ws, _d, _s = build(target={k: v for k, v in TARGET.items() if k != "price"})
    assert L_PREM not in labels(ws)


# --- validation -------------------------------------------------------------------------

def test_a_mix_that_does_not_sum_to_one_is_refused():
    """A mix summing to 0.9 funds nine tenths of the price and still produces a confident EPS."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(assumptions={"cash_pct": 0.4, "stock_pct": 0.4, "debt_pct": 0.1}))
    problems = " ".join(exc.value.problems)
    assert "sums to 1" in problems
    assert "underfunded" in problems, "the refusal should say what goes wrong, not just that it does"


def test_a_mix_summing_to_one_by_a_different_split_is_accepted():
    _m, problems = schema.validate(spec(assumptions={"cash_pct": 0.25, "stock_pct": 0.25,
                                                     "debt_pct": 0.5}))
    assert problems == []


def test_a_negative_share_of_the_mix_is_refused():
    _m, problems = schema.validate(spec(assumptions={"cash_pct": 1.2, "stock_pct": -0.2,
                                                     "debt_pct": 0.0}))
    assert any("cannot be negative" in p for p in problems)


def test_a_missing_party_is_asked_for():
    s = spec()
    del s["target"]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("target" in p for p in exc.value.problems)


def test_a_party_without_earnings_is_refused():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(target={k: v for k, v in TARGET.items() if k != "net_income"}))
    assert any("net_income" in p and "no EPS to compare" in p for p in exc.value.problems)


def test_the_acquirer_needs_a_share_price_to_issue_stock_at():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(acquirer={k: v for k, v in ACQUIRER.items() if k != "price"}))
    assert any("acquirer's share price" in p for p in exc.value.problems)


# --- purchase price allocation ------------------------------------------------------------
#
# Optional as a block, and the reason to have it is not the goodwill line: it is that acquired
# intangibles AMORTISE, and that charge is real against pro-forma earnings. A merger model without
# it reports every intangible-heavy deal as more accretive than it is.

BOOK_EQUITY = 1_500.0
WRITEUP, INTANGIBLES, LIFE = 300.0, 600.0, 10.0

EXCESS = PRICE - BOOK_EQUITY                                        # 2500
DTL = -(WRITEUP + INTANGIBLES) * ASSUMPTIONS["tax_rate"]            # -180
GOODWILL = EXCESS - WRITEUP - INTANGIBLES - DTL                     # 1780
AMORT = INTANGIBLES / LIFE                                          # 60


def ppa_spec(**over):
    tgt = dict(TARGET, book_equity=BOOK_EQUITY)
    asm = {"asset_writeup": WRITEUP, "intangibles": INTANGIBLES, "intangible_life": LIFE}
    asm.update(over.pop("assumptions", {}))
    return spec(target=tgt, assumptions=asm, **over)


def ppa_sheet(**over):
    data, _ = modeling.build(ppa_spec(**over))
    return evaluator(data)


@pytest.mark.parametrize("label,expected", [
    ("Excess of purchase price over book value", EXCESS),
    ("  Write-up of tangible assets to fair value", WRITEUP),
    ("  Identified intangible assets", INTANGIBLES),
    ("  Less: deferred tax on the step-up", DTL),
    ("Goodwill created", GOODWILL),
    ("Annual amortisation of the new intangibles", AMORT),
])
def test_the_allocation_computes_what_it_should(label, expected):
    assert ppa_sheet().at(label) == pytest.approx(expected)


def test_the_allocation_sums_back_to_the_purchase_price():
    """The tie-out that proves the split is a split. Book equity plus the step-ups, less the
    deferred tax they create, plus goodwill, must be exactly what was paid."""
    assert ppa_sheet().at("Check: allocation less purchase price (must be 0)") == \
        pytest.approx(0.0, abs=1e-9)


def test_the_deferred_tax_increases_goodwill_rather_than_being_ignored():
    """Fair-value step-ups are not deductible, so they carry a DTL -- and that DTL is part of what
    the price bought. Omitting it understates goodwill by the tax on every write-up."""
    s = ppa_sheet()
    without_dtl = EXCESS - WRITEUP - INTANGIBLES
    assert s.at("Goodwill created") == pytest.approx(
        without_dtl + (WRITEUP + INTANGIBLES) * ASSUMPTIONS["tax_rate"])
    assert s.at("Goodwill created") > without_dtl


def test_the_amortisation_is_charged_against_pro_forma_earnings():
    """The link that makes the allocation more than a memo."""
    s = ppa_sheet()
    assert s.at("  Less: amortisation of acquired intangibles") == pytest.approx(-AMORT)
    assert s.at(L_ADJ) == pytest.approx(ADJUSTMENTS - AMORT)


def test_omitting_the_allocation_overstates_accretion():
    """The whole argument for the block, stated as a test. Same deal, same everything else -- the
    only difference is whether the intangible amortisation is charged."""
    with_ppa = ppa_sheet().at(L_ACC_PCT)
    without = evaluator(modeling.build(spec())[0]).at(L_ACC_PCT)
    assert without > with_ppa
    assert without - with_ppa == pytest.approx(
        AMORT * (1 - ASSUMPTIONS["tax_rate"]) / PF_SHARES / SA_EPS)


def test_no_book_equity_means_no_allocation_block_at_all():
    """Nothing to allocate against, so no goodwill is claimed rather than a wrong one shown."""
    ws, _data, _s = build()
    assert "Goodwill created" not in labels(ws)
    assert "  Less: amortisation of acquired intangibles" not in labels(ws)


def test_book_equity_without_write_ups_still_allocates():
    """A deal can be all goodwill. The step-up rows read zero and goodwill is the whole excess."""
    s = ppa_sheet(assumptions={"asset_writeup": None, "intangibles": None,
                               "intangible_life": None})
    assert s.at("Goodwill created") == pytest.approx(EXCESS)
    assert s.at("Check: allocation less purchase price (must be 0)") == pytest.approx(0.0, abs=1e-9)


def test_intangibles_without_a_life_recognise_no_amortisation():
    """An indefinite-lived intangible is not amortised, and inventing a life to fill the row would
    be a charge nobody chose. The goodwill still allocates."""
    data, _ = modeling.build(ppa_spec(assumptions={"intangible_life": None}))
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    assert "Annual amortisation of the new intangibles" not in labels(ws)
    assert "Less: amortisation of acquired intangibles" not in labels(ws)
    assert evaluator(data).at("Goodwill created") == pytest.approx(GOODWILL)


def test_the_breakeven_still_round_trips_with_the_allocation_in_place():
    """The strongest test in this file, re-run through the longer chain: feed back the synergies
    the sheet says are needed and pro-forma EPS must land on standalone EPS exactly. Amortisation
    now sits inside that loop, so an error in it would break the identity."""
    needed = ppa_sheet().at(L_BREAKEVEN)
    s = ppa_sheet(assumptions={"synergies": needed})
    assert s.at(L_PF_EPS) == pytest.approx(s.at(L_SA_EPS), abs=1e-9)


# --- pro-forma combined balance sheet -------------------------------------------------------

ACQ_ASSETS, ACQ_LIAB = 12_000.0, 7_000.0
TGT_ASSETS, TGT_LIAB = 3_500.0, 2_000.0            # equity 1500, ties to BOOK_EQUITY
FEES_NET = -FEES * (1 - ASSUMPTIONS["tax_rate"])   # -32

PF_ASSETS = ACQ_ASSETS + TGT_ASSETS + WRITEUP + INTANGIBLES + GOODWILL + FEES_NET - CASH
PF_LIAB = ACQ_LIAB + TGT_LIAB + NEW_DEBT + (WRITEUP + INTANGIBLES) * ASSUMPTIONS["tax_rate"]
PF_EQUITY = (ACQ_ASSETS - ACQ_LIAB) + STOCK + FEES_NET


def bs_spec(**over):
    acq = over.pop("acquirer", dict(ACQUIRER, assets=ACQ_ASSETS, liabilities=ACQ_LIAB))
    tgt = over.pop("target", dict(TARGET, book_equity=BOOK_EQUITY, assets=TGT_ASSETS,
                                  liabilities=TGT_LIAB))
    asm = {"asset_writeup": WRITEUP, "intangibles": INTANGIBLES, "intangible_life": LIFE}
    asm.update(over.pop("assumptions", {}))
    return spec(acquirer=acq, target=tgt, assumptions=asm, **over)


def bs_sheet(**over):
    return evaluator(modeling.build(bs_spec(**over))[0])


@pytest.mark.parametrize("label,expected", [
    ("Transaction fees, net of tax", FEES_NET),
    ("Pro-forma total assets", PF_ASSETS),
    ("Pro-forma total liabilities", PF_LIAB),
    ("Pro-forma equity", PF_EQUITY),
])
def test_the_pro_forma_balance_sheet_computes_what_it_should(label, expected):
    assert bs_sheet().at(label) == pytest.approx(expected)


def test_the_pro_forma_balance_sheet_balances():
    """The proof that the allocation and the funding describe the same transaction. Goodwill and
    the deferred tax are exactly what make the two halves meet, and an error in either -- or in
    the consideration mix -- shows up here as a non-zero."""
    assert bs_sheet().at("Check: assets less liabilities and equity (must be 0)") == \
        pytest.approx(0.0, abs=1e-9)


def test_the_targets_equity_is_tied_back_to_the_book_equity_allocated():
    """Two halves of one sheet must describe one company: the equity implied by the target's
    totals has to be the book equity the allocation consumed."""
    assert bs_sheet().at(
        "Check: target equity less the book equity allocated (must be 0)") == \
        pytest.approx(0.0, abs=1e-9)


def test_an_inconsistent_target_balance_sheet_shows_up_on_the_check_row():
    """It is not refused -- a user may legitimately allocate against a different figure -- but it
    is made visible rather than absorbed silently."""
    s = bs_sheet(target=dict(TARGET, book_equity=BOOK_EQUITY, assets=TGT_ASSETS + 250.0,
                             liabilities=TGT_LIAB))
    assert s.at("Check: target equity less the book equity allocated (must be 0)") == \
        pytest.approx(250.0)


def test_the_deferred_tax_lands_in_liabilities_not_as_a_contra_asset():
    """It is a liability, and putting it anywhere else would still balance while describing a
    different company."""
    s = bs_sheet()
    dtl = (WRITEUP + INTANGIBLES) * ASSUMPTIONS["tax_rate"]
    assert s.at("Pro-forma total liabilities") == pytest.approx(
        ACQ_LIAB + TGT_LIAB + NEW_DEBT + dtl)


def test_no_balance_sheet_without_both_sides_totals():
    """Absent the totals the block does not appear, rather than one that balances only because
    something was plugged."""
    ws = openpyxl.load_workbook(io.BytesIO(modeling.build(ppa_spec())[0])).active
    assert "Pro-forma total assets" not in labels(ws)


def test_no_balance_sheet_without_the_allocation():
    """Goodwill is what makes the halves meet; without it there is nothing to combine."""
    acq = dict(ACQUIRER, assets=ACQ_ASSETS, liabilities=ACQ_LIAB)
    tgt = dict(TARGET, assets=TGT_ASSETS, liabilities=TGT_LIAB)   # no book_equity
    ws = openpyxl.load_workbook(
        io.BytesIO(modeling.build(spec(acquirer=acq, target=tgt))[0])).active
    assert "Pro-forma total assets" not in labels(ws)


def test_an_all_stock_deal_still_balances():
    """No cash out and no new debt: the funding lands entirely in equity, and the identity has to
    hold there too."""
    s = bs_sheet(assumptions={"cash_pct": 0.0, "stock_pct": 1.0, "debt_pct": 0.0})
    assert s.at("Check: assets less liabilities and equity (must be 0)") == \
        pytest.approx(0.0, abs=1e-9)


def test_an_all_cash_deal_still_balances():
    s = bs_sheet(assumptions={"cash_pct": 1.0, "stock_pct": 0.0, "debt_pct": 0.0})
    assert s.at("Check: assets less liabilities and equity (must be 0)") == \
        pytest.approx(0.0, abs=1e-9)


# --- the accretion must measure the DEAL, not a tax-rate change -----------------------------

def test_a_differing_effective_tax_rate_does_not_create_phantom_accretion():
    """The defect this construction exists to prevent, and the worst finance error the engine had.

    Adding the two PRE-TAX incomes and applying one assumed rate re-taxes the acquirer's own
    earnings. An acquirer earning 500 on 700 pre-tax -- a 28.6% effective rate -- measured against
    a 21% deal assumption reported 13.05% accretion where the truth was 3.45%. It can flip the
    sign, and nothing on the sheet showed why.

    Here the deal is all-stock with no debt, no cash and no synergies, so there is NOTHING for the
    tax rate to act on. Whatever `tax_rate` is passed, the answer must not move.
    """
    acq = {"name": "A", "net_income": 500.0, "pretax_income": 700.0,
           "shares": 100.0, "price": 50.0}
    tgt = {"name": "T", "net_income": 100.0, "pretax_income": 130.0,
           "shares": 40.0, "price": 20.0}
    base = {"offer_price": 20.0, "cash_pct": 0.0, "stock_pct": 1.0, "debt_pct": 0.0,
            "cost_of_debt": 0.0, "interest_on_cash": 0.0}

    shares = acq["shares"] + base["offer_price"] * tgt["shares"] / acq["price"]
    truth = (acq["net_income"] + tgt["net_income"]) / shares / (
        acq["net_income"] / acq["shares"]) - 1

    seen = []
    for rate in (0.10, 0.21, 0.35):
        data, _ = modeling.build({"model_type": "merger", "company": "D", "units": "USD m",
                                  "acquirer": dict(acq), "target": dict(tgt),
                                  "assumptions": dict(base, tax_rate=rate)})
        ev = evaluator(data)
        assert ev.at(L_ACC_PCT) == pytest.approx(truth, abs=1e-9), (
            f"tax_rate {rate} moved the accretion; it must only tax the deal adjustments")
        seen.append(ev.at(L_ACC_PCT))
    assert max(seen) - min(seen) < 1e-12
    assert truth == pytest.approx(0.0344827586, abs=1e-8), "the true answer, worked by hand"


def test_the_tax_rate_still_bites_on_the_adjustments():
    """The other half: it must not be inert. Synergies are new income and are taxed."""
    low = evaluator(modeling.build(spec(assumptions={"tax_rate": 0.10}))[0]).at(L_PFNI)
    high = evaluator(modeling.build(spec(assumptions={"tax_rate": 0.40}))[0]).at(L_PFNI)
    assert low != pytest.approx(high)


def test_transaction_fees_are_not_given_a_tax_shield():
    """Expensed under ASC 805, but advisory and equity-issuance costs are largely non-deductible
    facilitative costs. The old ordering put them above the tax line and handed them a full
    shield, which flattered every deal that paid a fee."""
    with_fee = evaluator(modeling.build(spec(
        assumptions={"transaction_fee_pct": 0.01}))[0]).at(L_PFNI)
    without = evaluator(modeling.build(spec(
        assumptions={"transaction_fee_pct": 0.0}))[0]).at(L_PFNI)
    assert without - with_fee == pytest.approx(FEES), "the full fee, not the after-tax fee"


def test_both_accretion_bases_are_shown_and_differ_by_the_synergies():
    """'Dilutive by 4% before synergies, accretive by 3% with 200 of run-rate' is the entire
    conversation. A headline that silently includes synergies invites a reader to quote it as
    though the deal works unconditionally."""
    ev = evaluator(build()[1])
    pre, post = ev.at(L_PF_EPS_PRE), ev.at(L_PF_EPS)
    assert post > pre
    assert (post - pre) * PF_SHARES == pytest.approx(
        ASSUMPTIONS["synergies"] * (1 - ASSUMPTIONS["tax_rate"]))
