"""Precedent transactions.

This model type is different in kind from every other one here, and the tests are shaped by that.
Comps, ratios and the SEC-fed parts of a DCF draw their figures from filings, so an invented number
has nowhere to hide. **Transaction multiples have no such backstop**: a deal's enterprise value lives
in a press release or a merger proxy, not in a tagged XBRL fact, so the figures arrive from the user
-- and a model asked for "recent deals in the sector" can produce a confident, entirely fictional
list that looks exactly like research.

So the load-bearing tests here are not about arithmetic. They are:

  * every transaction must carry a **source**, and the refusal says why;
  * the source is **printed on the sheet**, beside the multiple it produced;
  * the sheet **states that the deals are as supplied**, so a reader never mistakes them for
    something the terminal sourced.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

DEALS = [
    {"acquirer": "Acquirer One", "target": "Target One", "date": "2021-03",
     "source": "merger proxy DEFM14A", "ev": 3000.0, "revenue": 1000.0, "ebitda": 300.0,
     "ebit": 200.0, "offer_price": 110.0, "unaffected_price": 100.0},
    {"acquirer": "Acquirer Two", "target": "Target Two", "date": "2022-07",
     "source": "company press release", "ev": 8000.0, "revenue": 2000.0, "ebitda": 800.0,
     "ebit": 600.0, "offer_price": 150.0, "unaffected_price": 120.0},
    # A private target: no share prices, and no EBIT disclosed.
    {"acquirer": "Acquirer Three", "target": "Target Three", "date": "2023-01",
     "source": "STB filing", "ev": 1000.0, "revenue": 500.0, "ebitda": 100.0},
]
TARGET_METRICS = {"revenue": 4000.0, "ebitda": 1200.0, "ebit": 900.0, "net_debt": 2500.0,
                  "shares": 230.0, "unaffected_price": 58.0}


def spec(**over):
    s = {"model_type": "precedents", "target": "Harbour Freight Rail", "units": "USD millions",
         "transactions": [dict(d) for d in DEALS], "target_metrics": dict(TARGET_METRICS)}
    s.update(over)
    return s


def build(**over):
    data, summary = modeling.build(spec(**over))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


def row_of(ws, label):
    return next(c.row for c in ws["A"] if c.value == label)


# --- the fabrication guards -------------------------------------------------------------

def test_a_transaction_without_a_source_is_refused():
    """The point of the whole field. The terminal cannot source deal multiples, so an unsourced
    deal is either the user's or invented -- and the model must not be able to fill the table."""
    deals = [dict(d) for d in DEALS]
    del deals[1]["source"]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(transactions=deals))
    problems = " ".join(exc.value.problems)
    assert "a source for" in problems
    assert "must not be invented" in problems, "the refusal should say why, not just what"


def test_an_empty_source_is_not_a_source():
    deals = [dict(d) for d in DEALS]
    deals[0]["source"] = "   "
    _m, problems = schema.validate(spec(transactions=deals))
    assert any("a source for" in p for p in problems)


def test_the_source_is_printed_beside_the_figures_it_produced():
    """In a footnote it is decoration; in the row it is evidence."""
    ws, _d, _s = build()
    header = [ws.cell(5, c).value for c in range(1, 15)]
    assert header[-1] == "Source"
    sources = [ws.cell(6 + i, 14).value for i in range(len(DEALS))]
    assert sources == [d["source"] for d in DEALS]


def test_the_sheet_says_the_deals_are_as_supplied():
    """A reader who cannot tell sourced figures from remembered ones has no way to weigh them."""
    ws, _d, _s = build()
    text = " ".join(v for v in labels(ws) if v)
    assert "AS SUPPLIED" in text
    assert "cannot source deal multiples" in text


def test_the_model_note_carries_the_same_warning():
    """The note travels with the model type, so it reaches the copilot as well as the reader."""
    assert "AS SUPPLIED" in schema.MODEL_TYPES["precedents"].note


# --- the multiples ----------------------------------------------------------------------

def test_each_multiple_computes_what_it_should():
    _ws, data, _s = build()
    ev = evaluator(data)
    # Deal one: 3000 EV on 1000 revenue, 300 EBITDA, 200 EBIT; 110 offered over 100 unaffected.
    assert ev.value("J6") == pytest.approx(3.0)
    assert ev.value("K6") == pytest.approx(10.0)
    assert ev.value("L6") == pytest.approx(15.0)
    assert ev.value("M6") == pytest.approx(0.10)
    # Deal two.
    assert ev.value("J7") == pytest.approx(4.0)
    assert ev.value("M7") == pytest.approx(0.25)


def test_a_deal_that_discloses_less_shows_nm_and_keeps_the_rest():
    """A private target has no share prices and often no EBIT. Those cells cannot be computed; the
    revenue and EBITDA multiples still can."""
    ws, data, _s = build()
    assert ws["L8"].value == "n/m"          # EV/EBIT, no EBIT disclosed
    assert ws["M8"].value == "n/m"          # premium, no share prices
    assert evaluator(data).value("J8") == pytest.approx(2.0)
    assert evaluator(data).value("K8") == pytest.approx(10.0)


def test_the_statistics_exclude_the_deals_that_could_not_be_computed():
    """The median premium is over the two deals that have one, not three with a zero."""
    ws, data, _s = build()
    ev = evaluator(data)
    median = row_of(ws, "Median")
    assert ev.value(f"M{median}") == pytest.approx(0.175)     # median of 0.10 and 0.25
    assert ev.value(f"J{median}") == pytest.approx(3.0)       # median of 3, 4, 2


def test_all_four_statistics_are_present():
    ws, _d, _s = build()
    for label, fn in (("Median", "MEDIAN"), ("Mean", "AVERAGE"), ("Min", "MIN"), ("Max", "MAX")):
        assert ws.cell(row_of(ws, label), 11).value.startswith(f"={fn}(")


def test_every_multiple_is_a_formula_over_the_row_it_sits_in():
    ws, _d, _s = build()
    for r in (6, 7):
        for c in (10, 11, 12, 13):
            v = ws.cell(r, c).value
            assert isinstance(v, str) and v.startswith("="), f"{c}{r} = {v!r}"
            assert str(r) in v, "a multiple must reference its own row"


# --- the implied valuation --------------------------------------------------------------

def test_the_median_multiple_is_applied_to_the_targets_own_metric():
    _ws, data, _s = build()
    ev = evaluator(data)
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    implied = ev.value(f"B{row_of(ws, 'EV/EBITDA: implied enterprise value')}")
    assert implied == pytest.approx(10.0 * TARGET_METRICS["ebitda"])


def test_net_debt_comes_off_to_reach_equity_then_per_share():
    _ws, data, _s = build()
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    ev = evaluator(data)
    ev_row = row_of(ws, "EV/EBITDA: implied enterprise value")
    per_share = ev.value(f"B{ev_row + 2}")
    expected = (10.0 * TARGET_METRICS["ebitda"] - TARGET_METRICS["net_debt"]) \
        / TARGET_METRICS["shares"]
    assert per_share == pytest.approx(expected)


def test_the_premium_route_is_a_separate_answer_not_an_average():
    """It values the shares off where they actually trade, which is a different claim from a
    multiple on earnings -- so it is reported alongside, never blended in."""
    _ws, data, _s = build()
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    ev = evaluator(data)
    label = ("Premium route: implied value / share "
             "(target price x (1 + median premium))")
    premium_value = ev.value(f"B{row_of(ws, label)}")
    assert premium_value == pytest.approx(58.0 * 1.175)
    multiple_route = ev.value(f"B{row_of(ws, 'EV/EBITDA: implied enterprise value') + 2}")
    assert premium_value != pytest.approx(multiple_route), (
        "the two routes answer different questions and should not coincide here")


def test_the_implied_block_is_omitted_when_no_target_metrics_are_given():
    ws, _d, _s = build(target_metrics={})
    assert not any(str(v).startswith("IMPLIED VALUE") for v in labels(ws))


def test_a_target_metric_the_user_lacks_simply_has_no_route():
    """No EBIT for the target means no EV/EBIT implied value -- not one computed off something
    else."""
    ws, _d, _s = build(target_metrics={k: v for k, v in TARGET_METRICS.items() if k != "ebit"})
    assert not any(str(v).startswith("EV/EBIT: implied") for v in labels(ws))
    assert any(str(v).startswith("EV/EBITDA: implied") for v in labels(ws))


# --- literals and validation ------------------------------------------------------------

def test_the_supplied_deal_figures_are_the_only_literals():
    ws, _d, _s = build()
    allowed = {v for d in DEALS for v in d.values() if isinstance(v, (int, float))}
    allowed |= {v for v in TARGET_METRICS.values() if isinstance(v, (int, float))}
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


def test_a_deal_without_an_enterprise_value_is_refused():
    deals = [dict(d) for d in DEALS]
    del deals[0]["ev"]
    _m, problems = schema.validate(spec(transactions=deals))
    assert any("enterprise value" in p for p in problems)


def test_the_parties_are_required():
    deals = [dict(d) for d in DEALS]
    deals[0]["acquirer"] = ""
    _m, problems = schema.validate(spec(transactions=deals))
    assert any("acquirer" in p for p in problems)


def test_too_few_transactions_is_refused():
    _m, problems = schema.validate(spec(transactions=[dict(DEALS[0])]))
    assert any("between 3 and 15 transactions" in p for p in problems)


def test_too_many_transactions_is_refused():
    many = [dict(DEALS[0], target=f"T{i}") for i in range(16)]
    _m, problems = schema.validate(spec(transactions=many))
    assert any("between 3 and 15 transactions" in p for p in problems)


def test_a_negative_figure_is_refused():
    deals = [dict(d) for d in DEALS]
    deals[0]["ev"] = -3000.0
    _m, problems = schema.validate(spec(transactions=deals))
    assert any("cannot be negative" in p for p in problems)


def test_no_transactions_at_all_asks_for_them():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(transactions=[]))
    assert any("transactions" in p for p in exc.value.problems)
