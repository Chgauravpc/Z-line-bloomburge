"""Segment suggestions for a sum-of-the-parts.

`MODELING.md` §3h ends by saying `fetch_segments` is "good enough to **suggest** segments for the
user to confirm, which is the pattern comps already uses for peers. That is the natural next step
and is not wired up." This is that step, and the honesty requirements below are the feature rather
than caveats attached to it:

  * coverage is 3 filers in 10, and an empty result means the table could not be read -- NOT that
    the company has one segment;
  * a row is kept only if it has revenue, so segment profit is often missing, and a SOTP values
    each part on a metric -- a revenue-only suggestion quietly picks a revenue multiple for the
    user;
  * a suggestion must never become a citation. `schema._validate_sotp` still requires a `source`
    per segment, and the filing reference the tool returns is material for the user to cite, not
    a citation the model may supply on their behalf.
"""

import json

import pytest

from server import config
from server.cache import cache
from server.routers import model_copilot


@pytest.fixture(autouse=True)
def _clear_segments():
    cache.set("sec:segments", {})
    yield
    cache.set("sec:segments", {})


def call(ticker):
    return model_copilot.TOOL_IMPLS["get_segment_candidates"](ticker)


def seed(ticker, payload):
    cache.set("sec:segments", {ticker: payload})


def test_an_unknown_ticker_is_refused_before_anything_is_fetched():
    """The gate `get_peer_candidates` has, and for a reason beyond tidiness.

    `sec_client.memoized` stores under a per-ticker key and caches the empty result too, so a
    tool that fetched first would let arbitrary strings from a chat turn grow a cache dict that
    has no eviction -- rule 7 in CLAUDE.md, one level down.
    """
    out = call("NOTATICKER")
    assert "not in the covered universe" in out
    assert cache.get("sec:segments") == {}, "an unknown ticker reached the cache"


def test_segments_come_back_with_the_measures_that_were_actually_read():
    seed("KO", {"periods": ["FY2025"],
                "rows": [{"segment": "Europe", "values": [1000.0], "profit": [200.0]},
                         {"segment": "Bottling Investments", "values": [500.0]}],
                "form": "10-K", "filingDate": "2026-02-20", "url": "https://sec.gov/x"})
    out = json.loads(call("KO"))
    by_name = {s["segment"]: s for s in out["segments"]}
    assert by_name["Europe"]["measures"] == ["revenue", "segment profit"]
    assert by_name["Bottling Investments"]["measures"] == ["revenue"]


def test_a_segment_without_profit_is_called_out_not_quietly_passed_on():
    """A SOTP values each part on a metric. Revenue-only is a modelling decision, not a default."""
    seed("KO", {"rows": [{"segment": "Europe", "values": [1000.0], "profit": [200.0]},
                         {"segment": "Bottling Investments", "values": [500.0]}]})
    note = json.loads(call("KO"))["note"]
    assert "WARNING" in note
    assert "Bottling Investments" in note
    assert "Europe" not in note, "a segment that DID report profit is not a warning"


def test_nothing_read_is_reported_as_nothing_read_not_as_one_segment():
    """Seven filers in ten return nothing, and that is the single most misreadable result here."""
    seed("XOM", {})
    out = json.loads(call("XOM"))
    assert out["segments"] == []
    assert "WARNING" in out["note"]
    assert "NOT evidence the company has one segment" in out["note"]


def test_the_filing_reference_is_offered_as_material_never_as_the_citation():
    seed("PG", {"rows": [{"segment": "Fabric Care", "values": [100.0], "profit": [20.0]}],
                "form": "10-K", "filingDate": "2026-08-01", "url": "https://sec.gov/pg"})
    out = json.loads(call("PG"))
    assert out["filing"]["form"] == "10-K" and out["filing"]["url"] == "https://sec.gov/pg"
    note = out["note"]
    assert "source" in note and "USER" in note
    assert "not" in note.lower() and "citation" in note.lower()


def test_it_is_advertised_as_suggestions_and_not_as_an_input_path():
    desc = next(t["function"]["description"] for t in model_copilot.TOOL_SCHEMAS
                if t["function"]["name"] == "get_segment_candidates").lower()
    assert "suggestion" in desc
    assert "confirm" in desc
    # The coverage has to be in the prompt text, not only in the result.
    assert "three filers in ten" in desc or "3" in desc


def test_build_model_never_reads_segment_candidates():
    """The guarantee: suggesting is not sourcing, so no build path may consume this."""
    import inspect
    src = inspect.getsource(model_copilot._build_model)
    assert "get_segment_candidates" not in src
    assert "_get_segment_candidates" not in src


def test_disabled_sec_says_so_rather_than_returning_an_empty_segment_list():
    """An empty list reads as 'no segments'; a disabled source is a different fact."""
    seed("KO", {"rows": [{"segment": "Europe", "values": [1.0]}]})
    original = config.SEC_ENABLED
    try:
        config.SEC_ENABLED = False
        out = call("KO")
    finally:
        config.SEC_ENABLED = original
    assert "disabled" in out.lower()
