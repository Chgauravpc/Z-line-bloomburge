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

# A holdco or conglomerate discount is a discount to NET ASSET VALUE, not to enterprise value.
# Taking it off EV first and then deducting the full net debt is materially more aggressive:
# on these figures that gave 11,844 against the conventional 12,294 -- always understating
# equity, and never labelled as a choice.
NAV = TOTAL_EV - 4500.0                              # 13,660
EQUITY = NAV * (1 - 0.10)                            # 12,294
PER_SHARE = EQUITY / 210.0                           # 58.54

L_TOTAL = "Total segment value"
L_NAV = "Net asset value before any discount"
L_EQUITY = "Equity value after discount"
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
    assert ev.at(L_NAV) == pytest.approx(NAV)
    assert ev.at(L_EQUITY) == pytest.approx(EQUITY)
    assert ev.at(L_PS) == pytest.approx(PER_SHARE)


def test_every_derived_cell_is_a_formula():
    ws, _d, _s = build()
    for row in seg_rows(ws):
        for column in ("E", "F"):
            v = ws[f"{column}{row}"].value
            assert isinstance(v, str) and v.startswith("="), f"{column}{row} = {v!r}"
    for label in (L_NAV, L_EQUITY, L_PS):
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
    assert L_EQUITY not in labels(ws), "no discount line and no discounted total"
    assert ev.at(L_NAV) == pytest.approx(TOTAL_EV - 4500.0)


def test_the_discount_actually_reduces_the_value():
    _ws, plain, _s = build(assumptions={"conglomerate_discount": 0.0})
    _ws2, discounted, _s2 = build(assumptions={"conglomerate_discount": 0.25})
    assert evaluator(discounted).at(L_PS) < evaluator(plain).at(L_PS)


def test_a_missing_share_count_is_refused_rather_than_silently_truncating():
    """`_validate_sotp` returned before the generic required-assumption loop, so a spec without
    shares built a workbook that simply STOPPED at the segment total -- no equity value, no
    per-share figure, and nothing anywhere saying so."""
    s = spec()
    del s["assumptions"]["shares_outstanding"]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(s)
    assert any("shares_outstanding" in p for p in exc.value.problems)


def test_a_missing_net_debt_is_refused_too():
    s = spec()
    del s["assumptions"]["net_debt"]
    with pytest.raises(modeling.SpecIncomplete):
        modeling.build(s)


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
    # Column 7 now carries the per-segment basis (enterprise vs equity), source moved to 8.
    assert ws.cell(head, 7).value == "Basis"
    assert ws.cell(head, 8).value == "Source"
    assert [ws.cell(r, 8).value for r in seg_rows(ws)] == [s["source"] for s in SEGMENTS]
    assert {ws.cell(r, 7).value for r in seg_rows(ws)} == {"enterprise"}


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


# --- an equity-metric segment must not be charged net debt twice ------------------------------

MIXED = [
    {"name": "Industrial", "metric": "EBITDA", "value": 100.0, "multiple": 10.0,
     "source": "10-K"},
    # A captive finance arm on a P/E. Its multiple already yields EQUITY value, so the group's
    # net debt must not come off it again -- and finance arms are the most levered piece of a
    # conglomerate, so the double-charge is not small.
    {"name": "Finance arm", "metric": "Net income", "value": 20.0, "multiple": 8.0,
     "source": "10-K"},
]


def mixed_sheet(**over):
    a = {"net_debt": 200.0, "shares_outstanding": 100.0}
    a.update(over)
    data, _ = modeling.build({"model_type": "sotp", "company": "C", "units": "USD m",
                              "segments": [dict(x) for x in MIXED], "assumptions": a})
    return evaluator(data)


def test_the_basis_is_read_off_the_metric():
    ws = openpyxl.load_workbook(io.BytesIO(modeling.build({
        "model_type": "sotp", "company": "C", "units": "USD m",
        "segments": [dict(x) for x in MIXED],
        "assumptions": {"net_debt": 200.0, "shares_outstanding": 100.0}})[0])).active
    head = next(c.row for c in ws["A"] if c.value == "Segment")
    assert [ws.cell(head + 1 + i, 7).value for i in range(2)] == ["enterprise", "equity"]


def test_an_explicit_basis_overrides_the_metric_keyword():
    """No keyword list covers every way a desk labels a captive finance arm."""
    segs = [dict(MIXED[0]), dict(MIXED[1], metric="Segment profit", basis="equity")]
    ws = openpyxl.load_workbook(io.BytesIO(modeling.build({
        "model_type": "sotp", "company": "C", "units": "USD m", "segments": segs,
        "assumptions": {"net_debt": 200.0, "shares_outstanding": 100.0}})[0])).active
    head = next(c.row for c in ws["A"] if c.value == "Segment")
    assert ws.cell(head + 2, 7).value == "equity"


def test_net_debt_comes_off_the_enterprise_segments_only():
    ev = mixed_sheet()
    assert ev.at("Segments valued on an enterprise metric") == pytest.approx(1000.0)
    assert ev.at("Segments valued on an equity metric (net debt already inside)") == \
        pytest.approx(160.0)
    # 1000 - 200 + 160, NOT (1000 + 160) - 200 charged against the finance arm as well.
    assert ev.at("Net asset value before any discount") == pytest.approx(960.0)


def test_the_discount_applies_to_nav_not_to_enterprise_value():
    """A holdco discount is a discount to net asset value. Taking it off EV first and then
    deducting the full net debt is materially more aggressive and was never labelled a choice."""
    ev = mixed_sheet(conglomerate_discount=0.10)
    assert ev.at("Equity value after discount") == pytest.approx(960.0 * 0.9)


@pytest.mark.parametrize("bad", [25, 1.0, -0.1])
def test_a_discount_outside_zero_to_one_is_refused(bad):
    """It is a fraction. `conglomerate_discount: 25` meaning 25% built cleanly and produced an
    equity value of roughly minus twenty-four times enterprise value."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build({"model_type": "sotp", "company": "C", "units": "USD m",
                        "segments": [dict(x) for x in MIXED],
                        "assumptions": {"net_debt": 200.0, "shares_outstanding": 100.0,
                                        "conglomerate_discount": bad}})
    assert any("between 0 and 1" in p for p in exc.value.problems)
