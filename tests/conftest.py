"""Suite-wide guards.

The one rule this file enforces: **the test suite is offline**. Every data path is exercised
against a seeded cache, so a test that reaches the network is either slow and flaky in CI or,
worse, silently passing on live data that will not be there tomorrow.

Consensus estimates were the first driver whose source is neither the SEC cache nor the quotes
cache, and `_memo_estimates` fetches on a miss. Left alone, every comps test would have hit
Yahoo once per ticker.
"""

import pytest

from server import yf_client


@pytest.fixture(autouse=True)
def no_live_estimates(monkeypatch):
    """No test reaches Yahoo for consensus. A test that wants estimates seeds the cache."""

    def refuse(ticker):
        raise AssertionError(
            f"a test asked for live consensus estimates for {ticker}. Seed "
            f"cache.set('estimates', {{...}}) instead -- the suite does not go to the network.")

    monkeypatch.setattr(yf_client, "fetch_estimates", refuse)
