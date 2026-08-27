"""D1/D2: a failed fundamentals fetch must not be recorded as a covered ticker, and a missing
dividend must not render as a fabricated $0.00.

Before D1, `yf_client.fetch_fundamentals` caught every non-rate-limit exception from
`get_info()`, set `info = {}`, and returned a fully-formed dict of nulls -- a shape `_sweep`
(server/main.py) could not tell apart from a real (if sparse) response. The ticker was written
into the cache, dropped out of `missing`, and counted by the coverage log, and because it was no
longer "missing" it was never retried either. Nothing in this repo tested `fetch_fundamentals` or
`_sweep` before this file.
"""

import asyncio
import logging

import pytest

from server import config, main, yf_client
from server.cache import cache


class _StubTicker:
    def __init__(self, ticker, info=None, raises=None):
        self._info = info
        self._raises = raises

    def get_info(self):
        if self._raises is not None:
            raise self._raises
        return self._info


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch):
    monkeypatch.setattr(cache._backend, "_data", dict(cache._backend._data), raising=False)


# --- D1: fetch_fundamentals must not swallow a failure into a dict of nulls ------------------

def test_fetch_fundamentals_raises_rather_than_returning_nulls_on_failure(monkeypatch):
    monkeypatch.setattr(
        yf_client.yf, "Ticker",
        lambda t: _StubTicker(t, raises=RuntimeError("scrape broke")))

    with pytest.raises(RuntimeError):
        yf_client.fetch_fundamentals("AAPL")


def test_fetch_fundamentals_still_works_on_a_real_response(monkeypatch):
    monkeypatch.setattr(
        yf_client.yf, "Ticker",
        lambda t: _StubTicker(t, info={"marketCap": 3.0e12, "trailingPE": 30.0,
                                       "dividendRate": 1.0, "fiftyTwoWeekHigh": 300.0,
                                       "fiftyTwoWeekLow": 150.0, "beta": 1.2}))
    out = yf_client.fetch_fundamentals("AAPL")
    assert out["mc"] == 3000.0
    assert out["div"] == 1.0


# --- D2: an absent dividend must be None, never a fabricated 0.0 -----------------------------

def test_a_missing_dividend_is_none_not_a_fabricated_zero(monkeypatch):
    monkeypatch.setattr(
        yf_client.yf, "Ticker",
        lambda t: _StubTicker(t, info={"marketCap": 1.0e11}))  # no dividendRate key at all
    out = yf_client.fetch_fundamentals("AAPL")
    assert out["div"] is None


# --- D1: _sweep must not record a raised failure as coverage, and must retry it first ---------

def test_a_raised_fetch_leaves_the_ticker_out_of_the_store_and_is_retried(monkeypatch):
    monkeypatch.setattr(config, "TICKERS", ["GOOD", "BAD"])
    cache.set("fundamentals", {})

    calls = []

    def fetch(ticker):
        calls.append(ticker)
        if ticker == "BAD":
            raise RuntimeError("fetch failed")
        return {"mc": 1.0}

    asyncio.run(main._sweep("fundamentals", fetch))
    store = cache.get("fundamentals")
    assert "GOOD" in store
    assert "BAD" not in store, "a raised fetch must never be written into the cache as success"
    # `missing` (server/main.py:82) is computed as "not in store" -- BAD staying out of the
    # cache IS what gives it retry priority, so this is the load-bearing assertion. A separate
    # ordering check on top of it would be asserting asyncio.gather()'s scheduling order, which
    # is not a guarantee this codebase makes or needs.

    # Second sweep: BAD is still absent, so it must be attempted again rather than skipped.
    calls.clear()
    asyncio.run(main._sweep("fundamentals", fetch))
    assert "BAD" in calls, "a ticker that never succeeded must be retried, not abandoned"
    assert "BAD" not in cache.get("fundamentals")


def test_a_fetch_failure_is_logged_exactly_once(monkeypatch, caplog):
    """fetch_fundamentals used to log its own failure (with a traceback) and then re-raise
    into _sweep.one, which logged the same failure again -- the same ticker, twice, for one
    event. The traceback now lives only at _sweep.one, the one place every sweep's failures
    pass through."""
    monkeypatch.setattr(config, "TICKERS", ["BAD"])
    cache.set("fundamentals", {})
    monkeypatch.setattr(
        yf_client.yf, "Ticker",
        lambda t: _StubTicker(t, raises=RuntimeError("scrape broke")))

    with caplog.at_level(logging.WARNING):
        asyncio.run(main._sweep("fundamentals", yf_client.fetch_fundamentals))

    failure_logs = [r for r in caplog.records if "BAD" in r.getMessage()
                    and "fetch failed" in r.getMessage()]
    assert len(failure_logs) == 1, (
        f"expected exactly one failure log for BAD, got {len(failure_logs)}: "
        f"{[r.getMessage() for r in failure_logs]}")
    assert failure_logs[0].exc_info is not None, "the traceback must still be captured somewhere"


# --- D1: the coverage log counts real data, not just cache presence --------------------------

def test_coverage_log_counts_non_null_fields_for_fundamentals(monkeypatch, caplog):
    monkeypatch.setattr(config, "TICKERS", ["REAL", "EMPTY"])
    cache.set("fundamentals", {})
    # refresh_fundamentals() sets the module-level `fundamentals_ready` event as a side effect
    # (the earnings loop waits on it at cold start) -- give this test its own Event so it can't
    # leak an already-set state into whatever test runs next. monkeypatch restores the original
    # object afterward.
    monkeypatch.setattr(main, "fundamentals_ready", asyncio.Event())

    def fetch(ticker):
        if ticker == "REAL":
            return {"mc": 1.0, "pe": None, "div": None, "hi52": None, "lo52": None, "beta": None}
        # get_info() succeeded but had nothing usable -- no exception, still not coverage.
        return {"mc": None, "pe": None, "div": None, "hi52": None, "lo52": None, "beta": None}

    with caplog.at_level(logging.INFO, logger="zlcg.main"):
        asyncio.run(main.refresh_fundamentals())

    store = cache.get("fundamentals")
    assert set(store) == {"REAL", "EMPTY"}, "both are still cached -- neither one raised"

    [msg] = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("fundamentals coverage")]
    assert msg == "fundamentals coverage 1/2 tickers", (
        "EMPTY has no non-null field and must not count as coverage even though it is cached")


def test_default_is_covered_keeps_todays_behavior_for_other_sweeps(monkeypatch, caplog):
    """Regression guard: a sweep that does not pass `is_covered` (earnings, sec:facts,
    sec:filings) must keep counting by cache presence. fetch_earnings's own failure sentinel
    carries `eDatePast: False` -- never None -- so a blanket non-null-field rule would silently
    call every earnings failure "covered"; that must not happen because those sweeps never opted
    into the predicate."""
    monkeypatch.setattr(config, "TICKERS", ["FAILED"])
    cache.set("earnings", {})

    def fetch(ticker):
        return {"eps": None, "epsE": None, "eDate": None, "eDatePast": False}

    with caplog.at_level(logging.INFO, logger="zlcg.main"):
        asyncio.run(main._sweep("earnings", fetch))

    [msg] = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("earnings coverage")]
    assert msg == "earnings coverage 1/1 tickers", (
        "unchanged default behavior: presence in the cache is still coverage for this sweep")
