"""Tests for the copilot's tool layer.

The tool DESCRIPTIONS are prompt text, not documentation: they are the only thing the model
reads when deciding whether a tool can answer a question. An understated description is a
silent capability loss -- the model declines a question it could have answered, and the
failure looks like the data being missing rather than the description being wrong. That is
not hypothetical; it is what shipped, and these tests exist because of it.
"""

import pytest

from server.cache import cache
from server.routers import copilot


@pytest.fixture(autouse=True)
def clean_cache():
    for key in ("quotes", "fundamentals", "earnings", "sec:facts"):
        cache.set(key, {})
    yield


def test_schema_descriptions_match_docstrings():
    """The one thing keeping hand-written schemas honest.

    Both the docstring and the schema description are maintained by hand, and they drifted
    once already -- get_quote's schema still advertised "the live cached quote" after the
    function had been widened to return fundamentals, so the model kept refusing P/E
    questions. Comparing on normalized whitespace lets either be re-wrapped freely.
    """
    def norm(text):
        return " ".join((text or "").split())

    for schema in copilot.TOOL_SCHEMAS:
        fn = schema["function"]
        impl = copilot.TOOL_FNS[fn["name"]]
        assert norm(impl.__doc__) == norm(fn["description"]), (
            f"{fn['name']}: schema description has drifted from the docstring. "
            "The schema text is what the model reads -- update both together."
        )


def test_every_declared_tool_has_an_implementation():
    """A schema without a callable is advertised to the model and then fails at call time,
    inside the tool loop, as a string the model has to interpret."""
    declared = {s["function"]["name"] for s in copilot.TOOL_SCHEMAS}
    assert declared == set(copilot.TOOL_FNS)


def test_get_quote_returns_fundamentals_not_just_price():
    """The regression this whole change is about: P/E and market cap were in the cache and
    unreachable through the tool."""
    cache.set("quotes", {"AAPL": {"p": 333.74, "chg": 0.14, "vol": 52561218}})
    cache.set("fundamentals", {"AAPL": {"mc": 4901.8, "pe": 40.5, "div": 1.08,
                                        "hi52": 334.99, "lo52": 201.5, "beta": 1.1}})

    out = copilot.get_quote("AAPL")
    for field in ("peRatio", "marketCapB", "dividendYieldPct", "high52w", "beta", "price"):
        assert field in out, f"{field} must reach the model"
    assert "40.5" in out


def test_get_quote_is_case_insensitive_and_reports_missing_tickers():
    cache.set("quotes", {"AAPL": {"p": 333.74}})
    assert "333.74" in copilot.get_quote("aapl")
    assert copilot.get_quote("NOSUCHTICKER") == "no data for this ticker"


def test_get_quote_omits_missing_fields_rather_than_sending_nulls():
    """A null in the tool result invites the model to read it as zero -- a P/E of 0 is a
    materially different claim from an unavailable P/E."""
    cache.set("quotes", {"AAPL": {"p": 333.74}})
    out = copilot.get_quote("AAPL")
    assert "None" not in out
    assert "peRatio" not in out, "absent, not null"


def test_get_quote_works_for_a_ticker_with_only_universe_metadata():
    """Newly added universe entries (ranks 516+) must not read as 'no data' before their
    first sweep lands -- name and sector alone are a legitimate answer."""
    out = copilot.get_quote("OGE")
    assert "OGE Energy" in out
    assert out != "no data for this ticker"


def test_sec_eps_overrides_yfinance_eps():
    """Same precedence as /api/universe, so the copilot and the panel cannot disagree."""
    cache.set("quotes", {"DUK": {"p": 100.0}})
    cache.set("earnings", {"DUK": {"eps": 1.11}})
    cache.set("sec:facts", {"DUK": {"eps": 2.22}})
    assert "2.22" in copilot.get_quote("DUK")
    assert "1.11" not in copilot.get_quote("DUK")
