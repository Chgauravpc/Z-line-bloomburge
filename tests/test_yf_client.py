"""D5 -- per-asset-class change basis.

Monkeypatches `yf_client._yf_download` directly (the one seam every bulk-quote path funnels
through) with a synthetic multi-symbol DataFrame in the same MultiIndex-columns shape
`yf.download(group_by="ticker", ...)` returns, so `_extract` sees exactly what it would against a
real response.
"""

import pandas as pd
import pytest

from server import yf_client


def _daily_frame(symbol: str, closes: list[float], dates: list[str], volumes: list[int] | None = None):
    idx = pd.DatetimeIndex(dates)
    vols = volumes or [1_000] * len(closes)
    inner = pd.DataFrame({"Close": closes, "Volume": vols}, index=idx)
    inner.columns = pd.MultiIndex.from_product([[symbol], inner.columns])
    return inner


def _hourly_frame(symbol: str, closes: list[float]):
    idx = pd.date_range("2026-08-01", periods=len(closes), freq="h", tz="UTC")
    inner = pd.DataFrame({"Close": closes, "Volume": [10.0] * len(closes)}, index=idx)
    inner.columns = pd.MultiIndex.from_product([[symbol], inner.columns])
    return inner


def test_session_close_basis_unchanged_for_daily_closes(monkeypatch):
    """Indices/FX: the pre-existing last-two-daily-closes formula, now labelled."""
    frame = _daily_frame("^GSPC", [100.0, 105.0], ["2026-08-27", "2026-08-28"])
    monkeypatch.setattr(yf_client, "_yf_download", lambda symbols, period, interval, threads: frame)

    out = yf_client._bulk_daily(["^GSPC"])

    assert out["^GSPC"]["c"] == pytest.approx(5.0)
    assert out["^GSPC"]["prevClose"] == pytest.approx(100.0)


def test_commodity_gap_guard_refuses_a_stale_comparison(monkeypatch):
    """A >3-calendar-day gap between the two most recent closes (the shape a roll or an illiquid
    stretch produces once dropna() has removed the NaN rows in between) must not be silently
    read as a one-day move -- that is a plausible wrong number, not a missing one."""
    frame = _daily_frame("CL=F", [100.0, 90.0], ["2026-08-01", "2026-08-11"])
    monkeypatch.setattr(yf_client, "_yf_download", lambda symbols, period, interval, threads: frame)

    out = yf_client._bulk_daily(["CL=F"], max_gap_days=3)

    assert out["CL=F"]["c"] is None
    assert out["CL=F"]["prevClose"] is None
    assert out["CL=F"]["v"] == pytest.approx(90.0)


def test_commodity_gap_guard_leaves_a_normal_one_day_gap_alone(monkeypatch):
    frame = _daily_frame("CL=F", [100.0, 95.0], ["2026-08-27", "2026-08-28"])
    monkeypatch.setattr(yf_client, "_yf_download", lambda symbols, period, interval, threads: frame)

    out = yf_client._bulk_daily(["CL=F"], max_gap_days=3)

    assert out["CL=F"]["c"] == pytest.approx(-5.0)


def test_gap_guard_is_opt_in_so_equities_are_unaffected(monkeypatch):
    """The equity path (fetch_bulk_quotes) never passes max_gap_days -- confirm the default
    leaves a wide gap alone rather than newly refusing it."""
    frame = _daily_frame("AAPL", [100.0, 90.0], ["2026-08-01", "2026-08-11"])
    monkeypatch.setattr(yf_client, "_yf_download", lambda symbols, period, interval, threads: frame)

    out = yf_client._bulk_daily(["AAPL"])

    assert out["AAPL"]["c"] == pytest.approx(-10.0)


def test_rolling_24h_uses_24_hours_back_not_a_utc_midnight_bar(monkeypatch):
    """Crypto trades 24/7, so there is no session close -- the correct 'previous' point is the
    price ~24 hours ago, not whatever row a daily bar happened to land on."""
    # 48 hourly closes, monotonically increasing by 1 per hour: 100, 101, ..., 147.
    closes = [100.0 + i for i in range(48)]
    frame = _hourly_frame("BTC-USD", closes)
    monkeypatch.setattr(yf_client, "_yf_download", lambda symbols, period, interval, threads: frame)

    out = yf_client._bulk_rolling_24h(["BTC-USD"])

    # last close 147.0, close 24 bars back (index 23) is 123.0 -- NOT the first bar (100.0),
    # which is what a naive "first vs. last of whatever window we fetched" would give.
    assert out["BTC-USD"]["v"] == pytest.approx(147.0)
    assert out["BTC-USD"]["prevClose"] == pytest.approx(123.0)
    assert out["BTC-USD"]["c"] == pytest.approx((147.0 - 123.0) / 123.0 * 100, abs=0.01)


def test_fetch_world_quotes_dispatches_each_group_to_its_own_basis(monkeypatch):
    """The signature change itself is the regression guard: pre-D5 code took one flat symbol
    list and ran every group through the identical daily-close formula. Feeding one symbol per
    group and asserting three distinct basis labels would fail outright against that shape."""

    def fake_yf_download(symbols, period, interval, threads):
        if interval == "1h":
            return _hourly_frame("BTC-USD", [100.0 + i for i in range(48)])
        if symbols == ["CL=F"]:
            return _daily_frame("CL=F", [100.0, 95.0], ["2026-08-27", "2026-08-28"])
        return _daily_frame("^GSPC", [100.0, 105.0], ["2026-08-27", "2026-08-28"])

    monkeypatch.setattr(yf_client, "_yf_download", fake_yf_download)

    out = yf_client.fetch_world_quotes(
        indices=[("S&P 500", "^GSPC")],
        fx=[],
        commodities=[("WTI Crude", "CL=F")],
        crypto=[("BTC-USD", "BTC-USD")],
    )

    assert out["^GSPC"]["basis"] == "session-close"
    assert out["CL=F"]["basis"] == "futures-continuation"
    assert out["BTC-USD"]["basis"] == "rolling-24h"
    assert out["BTC-USD"]["c"] != out["^GSPC"]["c"]
