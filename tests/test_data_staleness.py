"""O3/OBS7: check_data_staleness logs a warning when a swept cache key is older than its
threshold, and stays quiet otherwise. `_loop` (server/main.py) swallows per-cycle exceptions,
so this is what would actually surface a stalled refresh loop in production.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from server import main
from server.cache import cache


def _age_quotes(seconds_old: float):
    """cache.set() always stamps `now`, so backdate `_updated_at` directly to simulate age
    without waiting in real time."""
    cache.set("quotes", {"AAPL": {"p": 1.0, "chg": 0.0, "vol": 1}})
    cache._updated_at["quotes"] = datetime.now(timezone.utc) - timedelta(seconds=seconds_old)


def test_warns_when_a_key_exceeds_its_threshold(caplog):
    threshold = main.STALENESS_THRESHOLDS_SEC["quotes"]
    _age_quotes(threshold + 1)

    with caplog.at_level(logging.WARNING, logger="zlcg.main"):
        asyncio.run(main.check_data_staleness())

    assert any("stale data: 'quotes'" in r.getMessage() for r in caplog.records)


def test_stays_quiet_when_fresh(caplog):
    _age_quotes(1.0)

    with caplog.at_level(logging.WARNING, logger="zlcg.main"):
        asyncio.run(main.check_data_staleness())

    assert not any("stale data" in r.getMessage() for r in caplog.records)


def test_stays_quiet_when_a_key_was_never_populated(caplog, monkeypatch):
    monkeypatch.delitem(cache._updated_at, "quotes", raising=False)

    with caplog.at_level(logging.WARNING, logger="zlcg.main"):
        asyncio.run(main.check_data_staleness())

    assert not any("stale data" in r.getMessage() for r in caplog.records)
