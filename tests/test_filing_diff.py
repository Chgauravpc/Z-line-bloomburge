"""A6 -- server/filing_diff.py and server/routers/filing_diff.py.

Offline throughout. The filings here are small hand-built documents shaped like the real ones,
each one carrying a structure measured off live EDGAR: the duplicated table of contents, the
running page headers Microsoft emits, the Part I/Part II item collision in a 10-Q, and the
JPMorgan case where the two years disagree about which part an item belongs to.

The test that matters most is `test_a_filer_with_one_filing_is_unavailable_not_unchanged`.
An empty diff reads as a finding -- a reassuring one -- and if it were allowed to stand in for
a comparison that could not be made, every failure of this feature would present as good news.
"""

import ast

import pytest

from server import config, filing_diff, llm, llm_budget
from server.routers import filing_diff as router


@pytest.fixture(autouse=True)
def _budget_allows(monkeypatch):
    """Keep this file offline.

    `_summarise` gates on `llm_budget.decline_reason`, which reads the rate-limit
    counters out of Postgres. These tests are about the comparison and the model
    degrading, not about the ceiling -- the tests that ARE about it override this.
    """
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: None)


def make_filing(items, toc=True, running_header=None, part_titles=True):
    """A filing shaped like a real one: a table of contents that lists every item without its
    title, then the body with titled headings."""
    out = []
    if toc:
        out.append("TABLE OF CONTENTS")
        for part, item, _title, _body in items:
            if part:
                out.append(f"Part {part}")
            out.append(f"Item {item}.")
    seen_parts = set()
    for part, item, title, body in items:
        if part and part not in seen_parts:
            seen_parts.add(part)
            out.append(f"PART {part} — {'FINANCIAL INFORMATION' if part_titles else ''}".strip())
        out.append(f"Item {item}. {title}")
        if running_header:
            # Twice per item, so three items clear the four-repeat furniture threshold the way
            # a real running header does by appearing on every printed page.
            out.append(running_header)
        out.append(body)
        if running_header:
            out.append(running_header)
    return "\n\n".join(out)


SIMPLE = [
    ("I", "1", "Business", "We sell things. We sell them widely."),
    ("I", "1A", "Risk Factors", "Competition is intense. Supply may be disrupted."),
    ("II", "7", "MD&A", "Revenue rose. Costs rose too."),
]


# --- sectioning -----------------------------------------------------------------------------

def test_the_table_of_contents_does_not_become_sections():
    secs = filing_diff.split_sections(make_filing(SIMPLE))
    assert [s["key"] for s in secs] == ["Part I Item 1", "Part I Item 1A", "Part II Item 7"]
    assert all(s["chars"] > 0 for s in secs)


def test_a_toc_that_files_items_under_other_parts_creates_no_ghost_sections():
    """JPMorgan's shape, and the one the test above does NOT cover: the table of contents
    files items under Parts I-IV, while the body carries only a running "Part I" header. The
    ToC entry and the body heading then have DIFFERENT keys, so choosing the last occurrence
    per key keeps both -- 37 sections instead of 23, half of them a few characters long.
    """
    text = "\n\n".join([
        "TABLE OF CONTENTS",
        "Part I", "Item 1.", "Item 1A.",
        "Part II", "Item 7.",
        "Part IV", "Item 15.",
        # The body: one running header, every heading titled, no further PART markers.
        "Part I",
        "Item 1. Business", "We sell things.",
        "Part I",
        "Item 1A. Risk Factors", "Competition is intense.",
        "Part I",
        "Item 7. MD&A", "Revenue rose.",
        "Part I",
        "Item 15. Exhibits", "Exhibit 10.1 is filed herewith.",
    ])
    secs = filing_diff.split_sections(text)
    assert [s["key"] for s in secs] == [
        "Part I Item 1", "Part I Item 1A", "Part I Item 7", "Part I Item 15"]
    assert all(s["chars"] > 10 for s in secs), "a ghost ToC section would be nearly empty"


def test_a_running_page_header_does_not_become_the_heading():
    """Microsoft repeats a bare "Item 1A" on every page of Risk Factors. Choosing the last
    occurrence lands on the final page header and leaves a section of almost nothing."""
    text = make_filing(SIMPLE, running_header="Item 1A")
    secs = filing_diff.split_sections(text)
    risk = [s for s in secs if s["key"] == "Part I Item 1A"][0]
    assert "Competition is intense" in risk["body"]
    # And the repeated header is stripped out of the body rather than diffed as content.
    assert "Item 1A" not in risk["body"]


def test_part_one_item_one_is_not_confused_with_part_two_item_one():
    """A 10-Q has an Item 1 in each part. Keying on the number alone diffs the financial
    statements against the legal proceedings."""
    items = [("I", "1", "Financial Statements", "Cash was 10. Revenue was 20."),
             ("II", "1", "Legal Proceedings", "We are party to various matters.")]
    secs = filing_diff.split_sections(make_filing(items))
    keys = [s["key"] for s in secs]
    assert keys == ["Part I Item 1", "Part II Item 1"]
    assert "Cash was 10" in secs[0]["body"]
    assert "various matters" in secs[1]["body"]


def test_a_document_with_no_item_headings_yields_no_sections():
    assert filing_diff.split_sections("Just some prose.\n\nNo headings here.") == []
    assert filing_diff.split_sections("") == []


def test_a_cross_reference_mid_paragraph_is_not_a_heading():
    text = make_filing(SIMPLE).replace(
        "Competition is intense.",
        "As described in Item 7 below, competition is intense.")
    secs = filing_diff.split_sections(text)
    assert [s["key"] for s in secs] == ["Part I Item 1", "Part I Item 1A", "Part II Item 7"]


# --- the comparison -------------------------------------------------------------------------

def test_identical_filings_report_nothing_changed():
    text = make_filing(SIMPLE)
    result = filing_diff.compare(text, text)
    assert result["sectioned"] is True
    assert all(s["status"] == "unchanged" for s in result["sections"])
    assert all(s["addedSentences"] == 0 and s["removedSentences"] == 0
               for s in result["sections"])


def test_one_added_sentence_is_reported_and_nothing_else_is():
    old = make_filing(SIMPLE)
    new = make_filing([
        ("I", "1", "Business", "We sell things. We sell them widely."),
        ("I", "1A", "Risk Factors",
         "Competition is intense. Supply may be disrupted. A new tariff was announced."),
        ("II", "7", "MD&A", "Revenue rose. Costs rose too."),
    ])
    result = filing_diff.compare(old, new)
    by_key = {s["key"]: s for s in result["sections"]}
    risk = by_key["Part I Item 1A"]
    assert risk["status"] == "changed"
    assert risk["added"] == ["A new tariff was announced."]
    assert risk["removed"] == []
    assert by_key["Part I Item 1"]["status"] == "unchanged"
    assert by_key["Part II Item 7"]["status"] == "unchanged"


def test_a_changed_number_is_reported_as_numbers_only():
    old = make_filing([("I", "1", "Business", "Revenue was 100 in fiscal 2024.")])
    new = make_filing([("I", "1", "Business", "Revenue was 120 in fiscal 2025.")])
    section = filing_diff.compare(old, new)["sections"][0]
    assert section["status"] == "numbers only"
    assert section["numericEdits"] == 1
    assert section["addedSentences"] == 0 and section["removedSentences"] == 0
    assert section["numericOnly"][0]["before"] == "Revenue was 100 in fiscal 2024."
    assert section["numericOnly"][0]["after"] == "Revenue was 120 in fiscal 2025."


def test_a_reworded_sentence_is_an_edit_not_a_deletion_plus_an_insertion():
    """Nvidia changed "component availability" to "capacity availability". Reported as an
    add plus a remove, that one word is buried in two long sentences."""
    old = make_filing([("I", "1A", "Risk Factors",
                        "Long lead times and uncertain supply and component availability "
                        "could lead to mismatches between supply and demand.")])
    new = make_filing([("I", "1A", "Risk Factors",
                        "Long lead times and uncertain supply and capacity availability "
                        "could lead to mismatches between supply and demand.")])
    section = filing_diff.compare(old, new)["sections"][0]
    assert section["status"] == "changed"
    assert section["editedSentences"] == 1
    assert section["addedSentences"] == 0 and section["removedSentences"] == 0
    edit = section["edits"][0]
    assert "component availability" in edit["before"]
    assert "capacity availability" in edit["after"]
    assert edit["similarity"] > 0.9


def test_a_moved_sentence_is_reported_as_reordered_not_as_a_rewrite():
    old = make_filing([("I", "1A", "Risk Factors",
                        "Alpha risk applies. Beta risk applies. Gamma risk applies.")])
    new = make_filing([("I", "1A", "Risk Factors",
                        "Gamma risk applies. Alpha risk applies. Beta risk applies.")])
    section = filing_diff.compare(old, new)["sections"][0]
    assert section["status"] == "reordered"
    assert section["movedSentences"] >= 1
    assert section["addedSentences"] == 0
    assert section["removedSentences"] == 0


def test_a_section_present_in_only_one_filing_is_added_or_removed():
    old = make_filing([("I", "1", "Business", "We sell things.")])
    new = make_filing([("I", "1", "Business", "We sell things."),
                       ("I", "1C", "Cybersecurity", "We manage cyber risk.")])
    by_key = {s["key"]: s for s in filing_diff.compare(old, new)["sections"]}
    assert by_key["Part I Item 1C"]["status"] == "added"

    by_key_back = {s["key"]: s for s in filing_diff.compare(new, old)["sections"]}
    assert by_key_back["Part I Item 1C"]["status"] == "removed"


def test_an_unsectionable_filing_is_reported_as_such_not_as_an_empty_diff():
    result = filing_diff.compare("no headings at all", make_filing(SIMPLE))
    assert result["sectioned"] is False
    assert result["sections"] == []
    assert "could not be split" in result["reason"]


def test_an_item_that_moves_between_parts_is_still_compared_against_itself():
    """JPMorgan's body carries only a running "Part I" header, so which part an item lands
    under can differ between two years of the same filer. Aligning on the exact key alone
    reported the exhibit index as 9,322 sentences added and 9,434 removed."""
    old = make_filing([("IV", "15", "Exhibits", "Exhibit 10.1 is filed herewith.")])
    new = make_filing([("I", "15", "Exhibits", "Exhibit 10.2 is filed herewith.")])
    sections = filing_diff.compare(old, new)["sections"]
    assert len(sections) == 1
    assert sections[0]["status"] in ("changed", "numbers only")
    assert sections[0]["addedSentences"] <= 1


def test_alignment_by_item_number_never_merges_two_parts_that_both_exist():
    """The fallback must not undo the Part I / Part II separation it sits behind."""
    items = [("I", "1", "Financial Statements", "Cash was 10."),
             ("II", "1", "Legal Proceedings", "We are party to matters.")]
    text = make_filing(items)
    sections = filing_diff.compare(text, text)["sections"]
    assert sorted(s["key"] for s in sections) == ["Part I Item 1", "Part II Item 1"]
    assert all(s["status"] == "unchanged" for s in sections)


def test_page_footers_carrying_a_page_number_are_treated_as_furniture():
    """Apple's footer "Apple Inc. | 2024 Form 10-K | 5" is unique on every page because of the
    page number, so an exact-text repeat rule catches none of them."""
    body = "\n\n".join(f"Sentence {i} stands here.\n\nAcme Inc. | 2024 Form 10-K | {i}"
                       for i in range(8))
    section = filing_diff.split_sections(make_filing([("I", "1", "Business", body)]))[0]
    assert "Form 10-K" not in section["body"]
    assert "Sentence 3 stands here." in section["body"]


# --- the summary layer ----------------------------------------------------------------------

def diff_sections():
    old = make_filing(SIMPLE)
    new = make_filing([
        ("I", "1", "Business", "We sell things. We sell them widely."),
        ("I", "1A", "Risk Factors",
         "Competition is intense. Supply may be disrupted. A new tariff was announced."),
        ("II", "7", "MD&A", "Revenue rose. Costs rose too."),
    ])
    return filing_diff.compare(old, new)["sections"]


def test_summary_material_numbers_every_passage_uniquely():
    material, _omitted = router._summary_material(diff_sections())
    ids = [p["id"] for entry in material for p in entry["passages"]]
    assert ids == sorted(ids)
    assert len(ids) == len(set(ids))


def test_a_point_citing_an_unknown_passage_is_discarded():
    material, _ = router._summary_material(diff_sections())
    raw = {"points": [{"passage": 99999, "note": "invented"},
                      {"passage": "not a number", "note": "invented"},
                      {"passage": None, "note": "invented"},
                      "not even a dict"]}
    assert router._validated_points(raw, material) == []


def test_a_surviving_point_carries_the_servers_copy_of_the_passage():
    """The model cites an id and never writes the quote, so the evidence cannot be invented,
    mis-transcribed, or lost to a JSON string it broke on the filing's own quotation marks."""
    material, _ = router._summary_material(diff_sections())
    first = material[0]["passages"][0]
    kept = router._validated_points(
        {"points": [{"passage": first["id"], "note": "a note"}]}, material)
    assert len(kept) == 1
    assert kept[0]["quote"] == first["text"]
    assert kept[0]["section"] == material[0]["section"]
    assert kept[0]["note"] == "a note"


def test_the_summary_never_sees_sections_that_did_not_change():
    material, _omitted = router._summary_material(diff_sections())
    assert [m["section"] for m in material] == ["Part I Item 1A"]


def test_sections_that_did_not_fit_the_budget_are_named(monkeypatch):
    monkeypatch.setattr(config, "FILING_DIFF_SUMMARY_MAX_SECTIONS", 1)
    old = make_filing(SIMPLE)
    new = make_filing([
        ("I", "1", "Business", "We sell things. We changed this line entirely."),
        ("I", "1A", "Risk Factors",
         "Competition is intense. Supply may be disrupted. A new tariff was announced."),
        ("II", "7", "MD&A", "Revenue rose. Costs rose too and then some."),
    ])
    material, omitted = router._summary_material(filing_diff.compare(old, new)["sections"])
    assert len(material) == 1
    assert omitted, "a section the summary never looked at must be reported, not dropped"


def test_the_public_payload_says_when_its_passage_lists_are_capped(monkeypatch):
    monkeypatch.setattr(config, "FILING_DIFF_MAX_PASSAGES_PER_SECTION", 1)
    old = make_filing([("I", "1A", "Risk Factors", "One risk. Two risk.")])
    new = make_filing([("I", "1A", "Risk Factors",
                        "One risk. Two risk. Three risk. Four risk. Five risk.")])
    public = filing_diff._public_sections(filing_diff.compare(old, new)["sections"])[0]
    assert public["counts"]["added"] == 3
    assert len(public["added"]) == 1
    assert public["truncated"] is True


def test_a_long_passage_is_truncated_with_a_marker(monkeypatch):
    monkeypatch.setattr(config, "FILING_DIFF_MAX_PASSAGE_CHARS", 40)
    assert filing_diff._passage_cap(["x" * 200])[0].endswith("...")
    assert len(filing_diff._passage_cap(["x" * 200])[0]) <= 43


# --- availability ---------------------------------------------------------------------------

def test_a_filer_with_one_filing_is_unavailable_not_unchanged(monkeypatch):
    """The failure this whole feature must not have. "Nothing changed" is a finding; "we could
    not fetch the other filing" is not, and rendering both as an empty list makes every outage
    look like reassurance."""
    monkeypatch.setattr(filing_diff.sec_client, "filing_series",
                        lambda t, f, n: [{"accession": "0000-1", "filed": "2026-01-01",
                                          "doc": "a.htm", "cik": "1", "form": f,
                                          "url": "http://x"}])
    out = filing_diff._build("AAPL", "10-K")
    assert out["available"] is False
    assert out["sections"] == []
    assert out["summary"] is None
    assert "needs two" in out["reason"]
    assert len(out["filingsFound"]) == 1


def test_a_filer_with_no_filings_of_that_form_is_unavailable(monkeypatch):
    """ExxonMobil's ticker resolves to a holding company with 28 filings and no 10-K."""
    monkeypatch.setattr(filing_diff.sec_client, "filing_series", lambda t, f, n: [])
    out = filing_diff._build("XOM", "10-K")
    assert out["available"] is False
    assert out["filingsFound"] == []


def test_a_filing_whose_text_cannot_be_fetched_is_unavailable(monkeypatch):
    monkeypatch.setattr(filing_diff.sec_client, "filing_series",
                        lambda t, f, n: [{"accession": f"0000-{i}", "filed": f"202{i}-01-01",
                                          "doc": "a.htm", "cik": "1", "form": f,
                                          "url": "http://x"} for i in (6, 5)])
    monkeypatch.setattr(filing_diff.sec_client, "rag_filing_text", lambda doc: "")
    out = filing_diff._build("AAPL", "10-K")
    assert out["available"] is False
    assert "could not fetch" in out["reason"]


def test_identical_filings_never_spend_an_llm_request(monkeypatch):
    """A diff with nothing in it has nothing to summarise, and paying for a model call to say
    so is how a metered budget leaks."""
    called = []
    monkeypatch.setattr(llm, "run_tools",
                        lambda *a, **k: called.append(1) or '{"headline":"x","points":[]}')
    material, _ = router._summary_material(
        filing_diff.compare(make_filing(SIMPLE), make_filing(SIMPLE))["sections"])
    assert material == []
    assert router._summarise("AAPL", "10-K", material, subject="t") is None
    assert called == []


def test_a_model_that_returns_nothing_still_leaves_the_diff_intact(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: None)
    material, _ = router._summary_material(diff_sections())
    assert material
    assert router._summarise("AAPL", "10-K", material, subject="t") is None


def test_a_model_that_returns_prose_instead_of_json_degrades_quietly(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: "I could not do that.")
    material, _ = router._summary_material(diff_sections())
    assert router._summarise("AAPL", "10-K", material, subject="t") is None


def test_the_summary_holds_back_extra_points_and_says_how_many(monkeypatch):
    monkeypatch.setattr(config, "FILING_DIFF_SUMMARY_MAX_POINTS", 1)
    monkeypatch.setattr(llm, "available", lambda: True)
    material, _ = router._summary_material(diff_sections())
    pid = material[0]["passages"][0]["id"]
    import json as _json
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: _json.dumps(
        {"headline": "h", "points": [{"passage": pid, "note": "one"},
                                     {"passage": pid, "note": "two"}]}))
    summary = router._summarise("AAPL", "10-K", material, subject="t")
    assert len(summary["points"]) == 1
    assert summary["withheld"] == 1
    assert summary["discarded"] == 0


# --- the shared JSON extractor ---------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('```\n{"a": 1}\n```', {"a": 1}),
    ('Here is the answer:\n{"a": 1}\nHope that helps.', {"a": 1}),
    ('{"quote": "a } brace and a \\" quote inside a string", "a": 1}',
     {"quote": 'a } brace and a " quote inside a string', "a": 1}),
    ('no json here', None),
    ('{"a": 1', None),          # truncated by an output token limit
    ('[1, 2, 3]', None),        # a list is not the object shape every caller expects
    ('', None),
    (None, None),
])
def test_json_object_handles_what_models_actually_return(raw, expected):
    assert llm.json_object(raw) == expected


# --- the AI console tool ---------------------------------------------------------------------

def test_the_copilot_tool_tells_the_model_an_unavailable_diff_is_not_no_change(monkeypatch):
    """The one answer a model is most likely to soften. "We could not fetch the prior 10-K"
    becomes "no material changes" unless the tool result says otherwise in as many words."""
    from server.routers import copilot

    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": False, "reason": "AAPL has 1 10-K on file; a comparison needs two.",
        "sections": []})
    out = copilot.get_filing_changes("AAPL", "10-K")
    assert "'available': False" in out
    assert "could NOT be made" in out
    assert "must not be reported as one" in out


def test_the_copilot_tool_refuses_a_ticker_outside_the_universe():
    from server.routers import copilot
    assert "not in this terminal's universe" in copilot.get_filing_changes("NOTATICKER", "10-K")


def test_the_copilot_tool_refuses_a_form_it_does_not_compare():
    from server.routers import copilot
    assert "form must be one of" in copilot.get_filing_changes("AAPL", "8-K")


def test_the_copilot_tool_caps_how_many_sections_it_returns(monkeypatch):
    """Tool results are re-sent on every later round, so an uncapped diff would be replayed
    into the transcript with each follow-up question."""
    from server.routers import copilot

    monkeypatch.setattr(config, "FILING_DIFF_COPILOT_MAX_SECTIONS", 2)
    sections = [{"key": f"Part I Item {i}", "title": "t", "status": "changed",
                 "counts": {"added": i, "removed": 0, "edited": 0}} for i in range(6)]
    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 6, "sectionsCompared": 6,
        "sections": sections})
    out = copilot.get_filing_changes("AAPL", "10-K")
    assert out.count("'key':") == 2
    assert "'sectionsChanged': 6" in out, "the full count must still be reported"


# --- what the A6 review found ----------------------------------------------------------------

def test_a_transient_fetch_failure_is_not_cached(monkeypatch):
    """EDGAR being briefly unreachable must not pin "unavailable" as the standing answer for
    the next six hours. Only a durable fact -- this filer has one 10-K -- deserves the cache."""
    filing_diff.diffs.set("TESTX:10-K", None)
    calls = []

    def flaky_series(t, f, n):
        calls.append(1)
        return [{"accession": f"0000-{i}", "filed": f"202{i}-01-01", "doc": "a.htm",
                 "cik": "1", "form": f, "url": "http://x"} for i in (6, 5)]

    monkeypatch.setattr(filing_diff.sec_client, "filing_series", flaky_series)
    monkeypatch.setattr(filing_diff.sec_client, "rag_filing_text", lambda doc: "")

    first = filing_diff.build_diff("TESTX", "10-K")
    assert first["available"] is False and first["transient"] is True
    filing_diff.build_diff("TESTX", "10-K")
    assert len(calls) == 2, "a transient failure was cached and the retry never happened"


def test_a_durable_unavailable_answer_is_cached(monkeypatch):
    """The positive control. Without it the test above would pass against a build_diff that
    simply never cached anything."""
    filing_diff.diffs.set("TESTY:10-K", None)
    calls = []

    def one_filing(t, f, n):
        calls.append(1)
        return [{"accession": "0000-1", "filed": "2026-01-01", "doc": "a.htm",
                 "cik": "1", "form": f, "url": "http://x"}]

    monkeypatch.setattr(filing_diff.sec_client, "filing_series", one_filing)
    filing_diff.build_diff("TESTY", "10-K")
    filing_diff.build_diff("TESTY", "10-K")
    assert len(calls) == 1, "a durable answer should be served from the cache"


def test_a_rate_limited_edgar_is_an_unavailable_answer_not_an_exception(monkeypatch):
    """Only main.py's sweeps catch SECRateLimitError. Uncaught here it 500s the route and
    reaches the AI console as an exception string inside the tool loop."""
    def boom(*a, **k):
        raise filing_diff.sec_client.SECRateLimitError("https://sec.gov/whatever")

    monkeypatch.setattr(filing_diff.sec_client, "filing_series", boom)
    out = filing_diff._build("AAPL", "10-K")
    assert out["available"] is False
    assert out["transient"] is True
    assert "rate-limiting" in out["reason"]


def test_rate_limiting_during_the_text_fetch_is_also_handled(monkeypatch):
    monkeypatch.setattr(filing_diff.sec_client, "filing_series",
                        lambda t, f, n: [{"accession": f"0000-{i}", "filed": f"202{i}-01-01",
                                          "doc": "a.htm", "cik": "1", "form": f,
                                          "url": "http://x"} for i in (6, 5)])

    def boom(doc):
        raise filing_diff.sec_client.SECRateLimitError("https://sec.gov/whatever")

    monkeypatch.setattr(filing_diff.sec_client, "rag_filing_text", boom)
    out = filing_diff._build("AAPL", "10-K")
    assert out["available"] is False and out["transient"] is True


# --- the metered budget ----------------------------------------------------------------------

def test_an_exhausted_budget_stops_the_summary_before_it_spends(monkeypatch):
    """`llm_budget.note_request` COUNTS a request but does not refuse one -- it ignores the
    decision `ratelimit.take` returns. The caller-side `decline_reason` check is the only thing
    that stops an exhausted budget from spending anyway, which is why every other LLM caller
    here has one. A new metered consumer without it exempts itself from the ceiling.
    """
    from server import llm_budget
    from server.routers import filing_diff as diff_router

    called = []
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: called.append(1) or "{}")
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: "over quota today")

    material, _ = diff_router._summary_material(diff_sections())
    assert material, "the fixture must have something to summarise or this proves nothing"
    assert diff_router._summarise("AAPL", "10-K", material, subject="user:1") is None
    assert called == [], "a request was sent despite the budget being spent"


def test_an_available_budget_still_lets_the_summary_run(monkeypatch):
    """The positive control. Without it the test above would pass against a _summarise that
    never called the model at all."""
    from server import llm_budget
    from server.routers import filing_diff as diff_router

    called = []
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: None)
    monkeypatch.setattr(
        llm, "run_tools",
        lambda *a, **k: called.append(1) or '{"headline": "h", "points": []}')

    material, _ = diff_router._summary_material(diff_sections())
    result = diff_router._summarise("AAPL", "10-K", material, subject="user:1")
    assert called == [1]
    assert result is not None and result["headline"] == "h"


def test_the_summary_is_charged_to_the_caller_not_to_the_ticker(monkeypatch):
    """A per-ticker subject keys the per-user bucket by the wrong thing in both directions:
    one user viewing twelve tickers would get twelve separate allowances, and two users
    viewing the same ticker would share one."""
    from server import llm_budget
    from server.routers import filing_diff as diff_router

    seen = {}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: '{"headline": "h", "points": []}')
    monkeypatch.setattr(llm_budget, "decline_reason",
                        lambda subject: seen.setdefault("subject", subject) and None)
    monkeypatch.setattr(config, "FILING_DIFF_ENABLED", True)
    monkeypatch.setattr(diff_router.sec_client, "available", lambda: True)
    # The route's rate limiter reads Postgres; this test is about WHO the summary is charged
    # to, not about the ceiling, and this file is deliberately offline.
    monkeypatch.setattr(diff_router.ratelimit, "take",
                        lambda *a, **k: type("D", (), {"allowed": True,
                                                       "retry_after_sec": 0})())
    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 1, "sectionsCompared": 1,
        "sections": [], "raw": diff_sections()})

    class Req:
        client = None

    diff_router.get_filing_diff("AAPL", Req(), form="10-K",
                                user={"id": "abc-123", "username": "analyst"})
    assert seen["subject"] == "user:abc-123", (
        f"charged to {seen['subject']!r} -- the per-user ceiling is keyed by the wrong thing")


# --- the tool result's own prose -------------------------------------------------------------

def test_the_copilot_notes_are_terse_enough_not_to_be_echoed(monkeypatch):
    """A tool-result `note` is guidance for the MODEL, and a long imperative one gets
    reproduced as prose for the user.

    Found by driving the real model rather than by reading the code: the first version of this
    note closed the user's answer verbatim -- "quote it and cite the section and both filing
    dates, do not endorse it or explain the company's motive" -- which is an instruction to the
    model and nonsense addressed to a person. Pinned against the old text the way the roster
    pins from the tool-description fixes are, because nothing else here would catch it: the
    unit tests all stub `build_diff` and never see a model at all.
    """
    from server.routers import copilot

    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 1, "sectionsCompared": 1,
        "sections": [{"key": "Part I Item 1A", "title": "Risk Factors", "status": "changed",
                      "counts": {"added": 1, "removed": 0, "edited": 0}}]})
    out = copilot.get_filing_changes("AAPL", "10-K")

    # The tool returns a stringified dict by design; literal_eval reads it back
    # without the hazards of eval.
    note = ast.literal_eval(out)["note"]
    assert "quote it and cite the section" not in note
    assert "explain the company" not in note
    assert "marked truncated" not in note, (
        "every section already carries a `truncated` boolean; explaining it in prose is both "
        "redundant and something the model reproduces")
    assert note.count(".") <= 1, f"a multi-sentence note reads as prose to copy: {note!r}"
    assert len(note) <= 120, f"note is {len(note)} chars -- the house style is one clause"


def test_the_unavailable_note_keeps_its_force():
    """The counterweight to the test above. This note is deliberately emphatic and must stay
    that way: its job is to stop the model softening "we could not fetch the prior filing" into
    "no material changes", which is the single worst answer this feature can give.
    """
    from server.routers import copilot

    original = filing_diff.build_diff
    try:
        filing_diff.build_diff = lambda t, f: {
            "available": False, "reason": "AAPL has 1 10-K on file", "sections": []}
        note = ast.literal_eval(copilot.get_filing_changes("AAPL", "10-K"))["note"]
    finally:
        filing_diff.build_diff = original
    assert "could NOT be made" in note
    assert "must not be reported as one" in note


# --- review findings: the ones that made a wrong answer look like a right one ----------------

def _titled_toc_untitled_body(items):
    """A filing whose ToC carries titles and whose BODY headings do not.

    The ordinary result of flattening table- or div-based headings to text: the number and the
    title land on separate lines, so the body heading is untitled while the ToC entry is not.
    """
    out = ["TABLE OF CONTENTS"]
    for item, title, _body in items:
        out.append(f"Item {item}. {title}")
    for item, _title, body in items:
        out.append(f"Item {item}")
        out.append(body)
    return "\n\n".join(out)


def test_a_filing_whose_headings_never_matched_its_body_is_not_served_as_a_diff():
    """`_drop_untitled_duplicates` prefers a titled mark, which is right when both are real
    headings -- but when only the ToC is titled, every body heading loses to its ToC entry, all
    the marks land in the table of contents, and one trailing section absorbs the document.

    Nothing caught it: marks exist, so `sectioned` read True, and the "same section count in both
    years" property holds when both years share the shape. The result was an available-looking
    comparison in which one pseudo-section swallowed the filing."""
    items = [("1", "Business", "We sell things. " * 40),
             ("1A", "Risk Factors", "Competition is intense. " * 40),
             ("7", "MD&A", "Revenue rose. " * 400)]
    text = _titled_toc_untitled_body(items)
    secs = filing_diff.split_sections(text)
    assert filing_diff._collapsed(secs), "this is the shape the guard exists for"

    out = filing_diff.compare(text, text)
    assert out["sectioned"] is False
    assert "could not be located in its body" in out["reason"]


def test_a_genuinely_lopsided_filing_is_still_compared():
    """The guard needs both conditions, so a filer whose Item 8 dwarfs everything else -- which
    is most of them -- is not refused. Only an actual collapse is."""
    items = [("I", "1", "Business", "We sell things. We sell them widely."),
             ("I", "1A", "Risk Factors", "Competition is intense. Supply may be disrupted."),
             ("II", "8", "Financial Statements", "Cash moved. " * 4000)]
    text = make_filing(items)
    secs = filing_diff.split_sections(text)
    assert not filing_diff._collapsed(secs)
    assert filing_diff.compare(text, text)["sectioned"] is True


_BOILERPLATE = [
    ("I", "1", "Business", "We sell things. We sell them widely."),
    ("I", "4", "Mine Safety", "Not applicable."),
    ("I", "5", "Market for Stock", "Not applicable."),
    ("I", "6", "Reserved", "Not applicable."),
]


def test_a_boilerplate_line_crossing_the_repeat_threshold_invents_no_changes():
    """The furniture threshold is a count, so a short line either side of it is furniture in one
    filing and content in the other -- stripped from one side only, and surfacing as a change in
    every section that holds it.

    Measured before the fix: four `"Not applicable."` against three (because ONE item's body
    genuinely changed) reported Items 4, 5 and 6 as changed as well. `"Not applicable."` and
    `"None."` are everywhere in a 10-K and their counts move year to year."""
    old = make_filing(_BOILERPLATE + [("II", "7", "MD&A", "Not applicable.")])
    # One real edit, which drops the count from four to three.
    new = make_filing(_BOILERPLATE + [("II", "7", "MD&A", "Revenue rose sharply.")])

    out = filing_diff.compare(old, new)
    assert out["sectioned"] is True
    by_key = {s["key"]: s for s in out["sections"]}
    for key in ("Part I Item 4", "Part I Item 5", "Part I Item 6"):
        assert by_key[key]["status"] == "unchanged", (
            f"{key} did not change; only Item 7 did. Got {by_key[key]['status']!r} "
            f"with added={by_key[key]['addedSentences']} "
            f"removed={by_key[key]['removedSentences']}")
    assert by_key["Part II Item 7"]["status"] != "unchanged", "the real edit must survive"


def test_the_furniture_union_is_symmetric():
    """Order must not matter: whichever filing is old and whichever is new, the same lines are
    stripped. An asymmetric rule is how the one-sided deletion happened."""
    old = make_filing(_BOILERPLATE + [("II", "7", "MD&A", "Not applicable.")])
    new = make_filing(_BOILERPLATE + [("II", "7", "MD&A", "Revenue rose sharply.")])
    assert filing_diff.furniture_across(old, new) == filing_diff.furniture_across(new, old)


def test_an_edit_passage_is_capped_like_every_other_passage(monkeypatch):
    """`added`/`removed` went through `_passage_cap`; the edit pairs did not, so one long
    sentence -- footnotes routinely pass 2 KB -- went out in full, twice, per edit."""
    monkeypatch.setattr(config, "FILING_DIFF_MAX_PASSAGE_CHARS", 60)
    long_before = "The company reported " + "x" * 300 + " in revenue."
    long_after = "The company reported " + "y" * 300 + " in revenue."
    sections = [{
        "key": "Part I Item 1", "title": "Business", "status": "changed",
        "addedSentences": 0, "removedSentences": 0, "editedSentences": 1, "movedSentences": 0,
        "numericEdits": 0, "newSentences": 1, "oldSentences": 1, "pairingSkipped": False,
        "added": [], "removed": [],
        "edits": [{"before": long_before, "after": long_after, "similarity": 0.9}],
    }]
    out = filing_diff._public_sections(sections)[0]
    assert len(out["edits"][0]["before"]) <= 63, out["edits"][0]["before"]
    assert len(out["edits"][0]["after"]) <= 63
    assert out["edits"][0]["before"].endswith("...")


def test_truncated_accounts_for_the_numbers_only_cap(monkeypatch):
    """A section with 200 numeric edits and 12 shown reported `truncated: false`, which reads as
    "this is the complete set"."""
    monkeypatch.setattr(config, "FILING_DIFF_MAX_PASSAGES_PER_SECTION", 12)
    sections = [{
        "key": "Part II Item 8", "title": "Financial Statements", "status": "numbers only",
        "addedSentences": 0, "removedSentences": 0, "editedSentences": 0, "movedSentences": 0,
        "numericEdits": 200, "newSentences": 400, "oldSentences": 400, "pairingSkipped": False,
        "added": [], "removed": [], "edits": [],
    }]
    assert filing_diff._public_sections(sections)[0]["truncated"] is True


def test_an_unreachable_edgar_is_not_reported_as_a_filer_with_no_filings(monkeypatch):
    """`_get` returns None for a timeout, a connection error, a 403 and every non-200 except 429,
    so an empty series was indistinguishable from "this filer has no 10-K" -- and the branch that
    handled it did NOT set `transient`, so `build_diff` cached the claim for six hours.

    A thirty-second EDGAR blip pinned "AAPL has 0 10-K on file through EDGAR" as the standing
    answer for the afternoon, and the console tool tells the model to say so plainly."""
    from server import sec_client

    monkeypatch.setattr(sec_client, "_CIK", {"AAPL": "0000320193"})
    monkeypatch.setattr(sec_client, "_get", lambda *a, **k: None)

    with pytest.raises(sec_client.SECUnavailableError):
        sec_client.filing_series("AAPL", "10-K", 2)

    built = filing_diff.build_diff("AAPL", "10-K", use_cache=False)
    assert built["available"] is False
    assert built["transient"] is True, "an outage must not be cached as a fact about the filer"
    assert "could not be reached" in built["reason"]
    assert "0 10-K on file" not in built["reason"]



def test_a_filer_that_genuinely_has_one_filing_is_still_a_durable_answer(monkeypatch):
    """The other half of the pair. ExxonMobil's ticker resolves to a holding company with no
    10-K at all -- a real answer, and one worth caching."""
    from server import sec_client

    monkeypatch.setattr(sec_client, "filing_series", lambda t, f, n: [])
    built = filing_diff.build_diff("XOM", "10-K", use_cache=False)
    assert built["available"] is False
    assert built["transient"] is False, "a real shortfall IS cacheable"
    assert "on file through EDGAR" in built["reason"]


def test_a_transient_failure_is_not_kept_in_the_cache(monkeypatch):
    from server import sec_client

    monkeypatch.setattr(sec_client, "_CIK", {"KO": "0000021344"})
    monkeypatch.setattr(sec_client, "_get", lambda *a, **k: None)
    built = filing_diff.build_diff("KO", "10-K")
    assert built["transient"] is True
    assert filing_diff.diffs.get("KO:10-K") is None, "cached an outage"


def test_the_copilot_tool_result_is_bounded_in_characters_not_just_sections(monkeypatch):
    """The section cap does not bound volume: each section carries up to 12 added + 12 removed
    passages plus 12 edit PAIRS, so five sections is comfortably 250 KB -- appended to `messages`
    and re-sent on every later round, which is the failure the section cap was added to stop."""
    from server.routers import copilot

    monkeypatch.setattr(config, "FILING_DIFF_COPILOT_MAX_SECTIONS", 5)
    monkeypatch.setattr(config, "FILING_DIFF_COPILOT_MAX_CHARS", 4_000)
    fat = {"key": "Part I Item 1A", "title": "Risk Factors", "status": "changed",
           "counts": {"added": 12, "removed": 12, "edited": 12},
           "added": ["a" * 1200] * 12, "removed": ["r" * 1200] * 12,
           "edits": [{"before": "b" * 1200, "after": "c" * 1200, "similarity": 0.9}] * 12}
    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 5, "sectionsCompared": 5,
        "sections": [dict(fat, key=f"Part I Item {i}") for i in range(5)]})

    out = copilot.get_filing_changes("AAPL", "10-K")
    assert len(out) < 80_000, f"tool result was {len(out)} chars"
    assert "sectionsOmittedForSize" in out, "a list capped for size must say so"


def test_a_tool_result_that_fits_omits_nothing_and_says_nothing(monkeypatch):
    """The budget must not announce itself on an ordinary diff."""
    from server.routers import copilot

    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 1, "sectionsCompared": 3,
        "sections": [{"key": "Part I Item 1A", "title": "Risk Factors", "status": "changed",
                      "counts": {"added": 1, "removed": 0, "edited": 0},
                      "added": ["One new risk."], "removed": [], "edits": []}]})
    out = copilot.get_filing_changes("AAPL", "10-K")
    assert "sectionsOmittedForSize" not in out


def test_a_failed_summary_leaves_the_cached_comparison_retryable(monkeypatch):
    """`built["summary"] = None` created the key, so the "already summarised?" guard never fired
    again -- one offline moment, or one over-budget caller, and the panel said "no written summary
    for this comparison" for the whole six-hour TTL, long after the LLM was answering again.

    Drives the real route body with only its database-touching dependencies replaced, so the
    cached-object interaction that carried the bug is the thing under test."""
    from types import SimpleNamespace

    built = {"available": True, "raw": [], "ticker": "AAPL", "form": "10-K",
             "comparing": {}, "sections": [], "sectionsChanged": 0, "sectionsCompared": 0}
    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: built)
    monkeypatch.setattr(router.ratelimit, "take",
                        lambda *a, **k: SimpleNamespace(allowed=True, retry_after_sec=0))
    monkeypatch.setattr(router.audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(router.llm_budget, "subject_for", lambda u, r: "user:x")
    monkeypatch.setattr(router.sec_client, "available", lambda: True)
    monkeypatch.setattr(router, "_summary_material", lambda raw: ([], []))
    attempts = []
    monkeypatch.setattr(router, "_summarise",
                        lambda *a, **k: (attempts.append(1), None)[1])

    req = SimpleNamespace(client=SimpleNamespace(host="1.2.3.4"), headers={})
    user = {"id": "00000000-0000-0000-0000-000000000001", "username": "reviewer"}

    first = router.get_filing_diff("AAPL", req, form="10-K", user=user)
    assert first["summary"] is None, "the wire contract still carries the key"
    assert "summary" not in built, "but the CACHED object stays clean, so it can be retried"

    router.get_filing_diff("AAPL", req, form="10-K", user=user)
    assert len(attempts) == 2, "a later request must try again, not serve a cached failure"


def test_the_audit_ip_comes_from_the_same_helper_the_auth_trail_uses(monkeypatch):
    """All three new AI audit sites read `request.client.host` directly, while every existing
    `audit.record(..., ip=...)` call goes through `ratelimit.client_ip`. Behind a proxy with
    ZLCG_TRUST_PROXY_IP=true that makes the compliance export's `ip` column a constant -- the
    proxy -- while auth events in the same table are correct, so an auditor diffing the two
    concludes the AI trail is broken."""
    from types import SimpleNamespace
    from server import ratelimit

    recorded = {}
    monkeypatch.setattr(router.audit, "record",
                        lambda event, **kw: recorded.update(kw, event=event))
    monkeypatch.setattr(ratelimit, "client_ip", lambda request: "203.0.113.7")

    req = SimpleNamespace(client=SimpleNamespace(host="10.0.0.1"),
                          headers={"x-forwarded-for": "203.0.113.7"})
    router._record_view({"id": "u1", "username": "reviewer"}, req, "AAPL", "10-K",
                        {"available": True, "comparing": {}, "sectionsChanged": 1})

    assert recorded["ip"] == "203.0.113.7", (
        "recorded %r -- the proxy's address, not the caller's" % recorded.get("ip"))
