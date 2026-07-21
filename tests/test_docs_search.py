"""Tests for keyword search over docs/*.md.

These run against the REAL docs directory rather than fixtures. That is deliberate: the
value of this tool is entirely in whether it retrieves the right section of the actual
corpus, and a synthetic fixture would pass while the real thing returned nothing useful.
The cost is that editing a heading can break a test -- which is the correct trade, because
a heading that no longer matches its content is a real regression in retrievability.
"""

import pytest

from server import config, docs_index
from server.routers import copilot


@pytest.fixture(autouse=True)
def fresh_index():
    docs_index.reset()
    yield
    docs_index.reset()


def test_the_corpus_parses_into_sections():
    secs = docs_index.sections()
    assert len(secs) > 40, "all five docs should split into many sections"
    files = {s["file"] for s in secs}
    for expected in ("ARCHITECTURE.md", "DATA-CONTRACTS.md", "SCHEMA.md", "RUNBOOK.md"):
        assert expected in files


def test_sections_split_on_headings_and_keep_their_titles():
    secs = docs_index.sections()
    headings = {s["heading"] for s in secs}
    assert any("cache" in h.lower() for h in headings)
    assert all(s["body"] for s in secs), "an empty section is never worth returning"


@pytest.mark.parametrize("query,expect_file,expect_in_heading", [
    ("why is there a separate ferc database", "ARCHITECTURE.md", "separate database"),
    ("how do I rebuild ferc.db from scratch", "SCHEMA.md", "rebuild"),
    ("what does the copilot busy quota message mean", "RUNBOOK.md", "quota"),
])
def test_retrieval_finds_the_section_that_answers_the_question(
        query, expect_file, expect_in_heading):
    results = docs_index.search(query, limit=3)
    assert results, f"no results for {query!r}"
    sources = " ".join(r["source"] for r in results).lower()
    assert expect_file.lower() in sources
    assert expect_in_heading.lower() in sources


def test_stemming_matches_a_query_verb_to_a_heading_gerund():
    """The single worst retrieval failure found in testing: 'rebuild' scored zero against
    the section titled 'Rebuilding ferc.db from nothing', because they are different
    strings. Without stemming the tool missed the one section that answered the question.
    """
    results = docs_index.search("rebuild the database", limit=3)
    assert any("rebuilding" in r["source"].lower() for r in results)


def test_stopwords_do_not_drive_ranking():
    """Scoring on 'the' or 'data' ranks by section length, not relevance -- whichever
    section is longest wins every query containing a common word."""
    assert docs_index.search("the and of is") == []


def test_every_result_carries_a_citation():
    """A citation is what lets a reader check an answer rather than trust it."""
    results = docs_index.search("ferc pipeline", limit=3)
    assert results
    for r in results:
        filename, _, heading = r["source"].partition("#")
        assert filename.endswith(".md"), f"citation must name a real doc: {r['source']}"
        assert heading, f"citation must name a section, not just a file: {r['source']}"


def test_long_sections_are_truncated_with_a_visible_marker():
    """A silently cut section reads as a complete one, so the model presents a partial
    answer as whole."""
    results = docs_index.search("ferc", limit=3, max_chars=200)
    assert results
    for r in results:
        assert len(r["content"]) <= 260
    assert any("truncated" in r["content"] for r in results)


def test_search_is_bounded_by_the_limit():
    assert len(docs_index.search("data", limit=2)) <= 2


def test_a_missing_docs_directory_returns_nothing_rather_than_raising(monkeypatch, tmp_path):
    monkeypatch.setattr(docs_index, "DOCS_DIR", tmp_path / "nope")
    docs_index.reset()
    assert docs_index.sections() == []
    assert docs_index.search("anything") == []


# --- the tool wrapper -------------------------------------------------------------------

def test_search_docs_tool_returns_sections_and_asks_for_citation():
    out = copilot.search_docs("why is there a separate ferc database")
    assert "ARCHITECTURE.md" in out
    assert "cite the source" in out


def test_search_docs_reports_no_match_rather_than_an_empty_structure():
    out = copilot.search_docs("the and of")
    assert "no documentation section matches" in out


def test_search_docs_respects_the_configured_caps():
    out = copilot.search_docs("ferc data")
    assert out.count("'source':") <= config.DOCS_TOOL_MAX_SECTIONS


def test_ground_rules_are_declared_to_outrank_doc_search():
    """Observed 2026-07-20: asked why SOME utilities show no FERC capacity, the model
    retrieved the runbook's "empty for EVERY ticker" troubleshooting section and answered
    from it -- overriding a system-prompt rule that already said coverage is uneven by
    design. Keyword search can return a merely-similar section, so the prompt has to state
    which wins."""
    prompt = copilot._build_system_prompt()
    assert "OUTRANK search_docs" in prompt
    assert "troubleshooting" in prompt


def test_the_literal_question_retrieves_the_section_that_answers_it():
    """Pins the case above from the retrieval side: searching what the user actually asked
    ranks the right section first. The failure was the model's reformulation, not the
    index -- which is why the query is now logged."""
    results = docs_index.search(
        "why do some utilities show no FERC generation capacity", limit=3)
    assert "coverage is uneven" in results[0]["source"].lower()
