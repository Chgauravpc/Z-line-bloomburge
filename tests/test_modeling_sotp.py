"""Sum of the parts.

The case for the model is that a conglomerate's segments deserve different multiples — a regulated
utility and a merchant renewables arm are not the same asset. The case for the tests is narrower:

  * **A negative segment must be carried, not dropped.** Corporate overhead with negative EBITDA is
    ordinary here and it reduces the total. Dropping it — or refusing it in validation, which pushes
    the user to omit the line — would overstate the company by exactly the cost they were disclosing.
  * **Segment figures are supplied, and the sheet says so.** The terminal's segment scraper is not
    reliable enough to source them (see the note on `schema.SOTP`), so a `source` is required per
    segment and printed, exactly as for precedent transactions.
  * **The shares of total must sum to 1**, or the table is telling the reader something false about
    what is driving the valuation.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema
from tests.test_modeling_formulas import sheet as evaluator

SEGMENTS = [
    {"name": "Regulated utility", "metric": "EBITDA", "value": 1200.0, "multiple": 11.0,
     "source": "10-K segment footnote"},
    {"name": "Merchant renewables", "metric": "EBITDA", "value": 400.0, "multiple": 14.0,
     "source": "10-K segment footnote"},
    # Overhead: negative, and the model has to keep it.
    {"name": "Corporate and other", "metric": "EBITDA", "value": -80.0, "multiple": 8.0,
     "source": "management estimate"},
]
ASSUMPTIONS = {"net_debt": 4500.0, "shares_outstanding": 210.0, "conglomerate_discount": 0.10}

TOTAL_EV = 1200 * 11 + 400 * 14 + (-80) * 8          # 18,160
AFTER_DISCOUNT = TOTAL_EV * (1 - 0.10)               # 16,344
EQUITY = AFTER_DISCOUNT - 4500.0                     # 11,844
PER_SHARE = EQUITY / 210.0                           # 56.40

L_TOTAL = "Total enterprise value"
L_AFTER = "Enterprise value after discount"
L_EQUITY = "Less: net debt -> equity value"
L_PS = "Implied value per share"


def spec(**over):
    s = {"model_type": "sotp", "company": "Northern Grid Co", "units": "USD millions",
         "segments": [dict(x) for x in SEGMENTS], "assumptions": dict(ASSUMPTIONS)}
    s["assumptions"].update(over.pop("assumptions", {}))
    s.update(over)
    return s


def build(**over):
    data, summary = modeling.build(spec(**over))
    return openpyxl.load_workbook(io.BytesIO(data)).active, data, summary


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


def seg_rows(ws):
    head = next(c.row for c in ws["A"] if c.value == "Segment")
    return [head + 1 + i for i in range(len(SEGMENTS))]


# --- the valuation ----------------------------------------------------------------------

def test_each_segment_is_valued_on_its_own_metric_and_multiple():
    ws, data, _s = build()
    ev = evaluator(data)
    for row, seg in zip(seg_rows(ws), SEGMENTS):
        assert ev.value(f"E{row}") == pytest.approx(seg["value"] * seg["multiple"])


def test_the_total_is_the_sum_of_the_parts():
    ws, data, _s = build()
    ev = evaluator(data)
    total = next(c.row for c in ws["A"] if c.value == L_TOTAL)
    assert ev.value(f"E{total}") == pytest.approx(TOTAL_EV)


def test_the_bridge_runs_discount_then_debt_then_shares():
    _ws, data, _s = build()
    ev = evaluator(data)
    assert ev.at(L_AFTER) == pytest.approx(AFTER_DISCOUNT)
    assert ev.at(L_EQUITY) == pytest.approx(EQUITY)
    assert ev.at(L_PS) == pytest.approx(PER_SHARE)


def test_every_derived_cell_is_a_formula():
    ws, _d, _s = build()
    for row in seg_rows(ws):
        for column in ("E", "F"):
            v = ws[f"{column}{row}"].value
            assert isinstance(v, str) and v.startswith("="), f"{column}{row} = {v!r}"
    for label in (L_AFTER, L_EQUITY, L_PS):
        r = next(c.row for c in ws["A"] if c.value == label)
        assert str(ws.cell(r, 2).value).startswith("=")


def test_the_supplied_figures_are_the_only_literals():
    ws, _d, _s = build()
    allowed = {s["value"] for s in SEGMENTS} | {s["multiple"] for s in SEGMENTS} \
        | set(ASSUMPTIONS.values())
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                assert c.value in allowed, f"unexplained literal {c.value} at {c.coordinate}"


# --- the negative segment ---------------------------------------------------------------

def test_a_negative_segment_reduces_the_total_rather_than_being_dropped():
    """Corporate overhead is a real cost. Omitting it would overstate the company by exactly the
    amount the user was trying to disclose."""
    ws, data, _s = build()
    ev = evaluator(data)
    rows = seg_rows(ws)
    assert ev.value(f"E{rows[2]}") == pytest.approx(-640.0)
    without = 1200 * 11 + 400 * 14
    total = next(c.row for c in ws["A"] if c.value == L_TOTAL)
    assert ev.value(f"E{total}") < without


def test_a_negative_segment_is_accepted_by_validation():
    """Refusing it would push the user into deleting the line, which is the worse outcome."""
    _m, problems = schema.validate(spec())
    assert problems == []


def test_a_negative_multiple_is_still_refused():
    """A negative metric is ordinary; a negative multiple is not a thing."""
    segs = [dict(s) for s in SEGMENTS]
    segs[0]["multiple"] = -11.0
    _m, problems = schema.validate(spec(segments=segs))
    assert any("non-negative multiple" in p for p in problems)


# --- what is driving the valuation -------------------------------------------------------

def test_the_shares_of_total_sum_to_one():
    """A sum-of-the-parts where one segment is 80% of the value is a different argument from four
    equal quarters, and the table should make that visible rather than leaving it to be worked out."""
    ws, data, _s = build()
    ev = evaluator(data)
    shares = [ev.value(f"F{r}") for r in seg_rows(ws)]
    assert sum(shares) == pytest.approx(1.0)
    assert shares[0] == pytest.approx(13200 / TOTAL_EV)
    assert shares[2] < 0, "a negative segment takes a negative share of the total"


# --- optional inputs ---------------------------------------------------------------------

def test_no_discount_means_no_discount_line_and_the_total_flows_straight_through():
    s = spec()
    del s["assumptions"]["conglomerate_discount"]
    data, _summary = modeling.build(s)
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    ev = evaluator(data)
    assert L_AFTER not in labels(ws)
    assert ev.at(L_EQUITY) == pytest.approx(TOTAL_EV - 4500.0)


def test_the_discount_actually_reduces_the_value():
    _ws, plain, _s = build(assumptions={"conglomerate_discount": 0.0})
    _ws2, discounted, _s2 = build(assumptions={"conglomerate_discount": 0.25})
    assert evaluator(discounted).at(L_PS) < evaluator(plain).at(L_PS)


def test_without_shares_there_is_no_per_share_line():
    s = spec()
    del s["assumptions"]["shares_outstanding"]
    data, _summary = modeling.build(s)
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    assert L_PS not in labels(ws)
    assert L_EQUITY in labels(ws)


def test_segments_may_use_different_metrics():
    """The whole point: a regulated business on EBITDA and a growth arm on revenue."""
    segs = [dict(SEGMENTS[0]),
            dict(SEGMENTS[1], metric="Revenue", value=900.0, multiple=3.0)]
    ws, data, _s = build(segments=segs)
    assert [ws.cell(r, 2).value for r in seg_rows(ws)[:2]] == ["EBITDA", "Revenue"]
    ev = evaluator(data)
    assert ev.value(f"E{seg_rows(ws)[1]}") == pytest.approx(2700.0)


# --- sourcing -----------------------------------------------------------------------------

def test_a_segment_without_a_source_is_refused():
    """The terminal's segment scraper is not reliable enough to source these, so an unsourced
    segment is either the user's or invented."""
    segs = [dict(s) for s in SEGMENTS]
    del segs[1]["source"]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(segments=segs))
    problems = " ".join(exc.value.problems)
    assert "a source for" in problems
    assert "must not be invented" in problems


def test_the_source_is_printed_next_to_the_segment():
    ws, _d, _s = build()
    head = next(c.row for c in ws["A"] if c.value == "Segment")
    assert ws.cell(head, 7).value == "Source"
    assert [ws.cell(r, 7).value for r in seg_rows(ws)] == [s["source"] for s in SEGMENTS]


def test_the_sheet_says_the_segment_figures_are_supplied():
    ws, _d, _s = build()
    text = " ".join(v for v in labels(ws) if v)
    assert "AS SUPPLIED" in text
    assert "cannot read segment financials" in text


def test_the_model_note_records_why_segments_are_not_sourced():
    """The measurement behind the decision belongs somewhere a future reader will find it."""
    note = schema.MODEL_TYPES["sotp"].note
    assert "AS SUPPLIED" in note
    assert "cannot reliably read segment financials" in note


# --- validation ----------------------------------------------------------------------------

def test_one_segment_is_not_a_sum_of_parts():
    _m, problems = schema.validate(spec(segments=[dict(SEGMENTS[0])]))
    assert any("between 2 and 12 segments" in p for p in problems)


def test_two_segments_with_one_name_are_refused():
    segs = [dict(SEGMENTS[0]), dict(SEGMENTS[1], name=SEGMENTS[0]["name"])]
    _m, problems = schema.validate(spec(segments=segs))
    assert any("appears twice" in p for p in problems)


def test_a_segment_without_a_multiple_is_asked_for():
    segs = [dict(s) for s in SEGMENTS]
    del segs[0]["multiple"]
    _m, problems = schema.validate(spec(segments=segs))
    assert any("'multiple' for Regulated utility" in p for p in problems)


def test_no_segments_at_all_asks_for_them():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec(segments=[]))
    assert any("segments" in p for p in exc.value.problems)
