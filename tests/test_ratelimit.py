"""server/ratelimit.py: window counters backed by zlcg.db's usage_counters table.

One implementation for two callers (A2's per-user LLM budget and A6's auth rate limits), and
SQLite rather than a process dict on purpose -- the keys are user/IP-derived, so an in-process
dict would be unbounded (CLAUDE.md section 3.7). A lockout must also survive a restart, which
a dict cannot do across a process boundary; a fresh connection to the same tmp_path db file
here stands in for that.
"""

from datetime import datetime, timedelta, timezone

import pytest

from server import db, ratelimit


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "rl.db")
    db.init_db()


def test_allows_up_to_the_limit_then_refuses():
    for _ in range(3):
        d = ratelimit.take("b1", limit=3, window_sec=60)
        assert d.allowed
    d = ratelimit.take("b1", limit=3, window_sec=60)
    assert not d.allowed
    assert d.retry_after_sec > 0


def test_window_rolls_over(monkeypatch):
    for _ in range(3):
        assert ratelimit.take("b2", limit=3, window_sec=60).allowed
    assert not ratelimit.take("b2", limit=3, window_sec=60).allowed

    # Age the bucket out of the window by rewriting window_start directly.
    old = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE usage_counters SET window_start = ? WHERE bucket = ?", (old, "b2"))

    assert ratelimit.take("b2", limit=3, window_sec=60).allowed


def test_block_sec_outlives_the_window():
    d = ratelimit.take("b3", limit=1, window_sec=1, block_sec=3600)
    assert d.allowed
    d = ratelimit.take("b3", limit=1, window_sec=1, block_sec=3600)
    assert not d.allowed
    assert d.retry_after_sec > 60  # far longer than the 1s window, because block_sec applies

    # Even after the 1s window would have rolled over, the lockout still refuses.
    old = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE usage_counters SET window_start = ? WHERE bucket = ?", (old, "b3"))
    d = ratelimit.take("b3", limit=1, window_sec=1, block_sec=3600)
    assert not d.allowed


def test_clear_forgets_the_bucket():
    ratelimit.take("b4", limit=1, window_sec=60)
    assert not ratelimit.take("b4", limit=1, window_sec=60).allowed
    ratelimit.clear("b4")
    assert ratelimit.take("b4", limit=1, window_sec=60).allowed


def test_prune_removes_stale_rows_and_leaves_fresh_ones():
    ratelimit.take("stale", limit=100, window_sec=60)
    ratelimit.take("fresh", limit=100, window_sec=60)
    old = (datetime.now(timezone.utc) - timedelta(seconds=1000)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE usage_counters SET updated_at = ? WHERE bucket = ?", (old, "stale"))

    removed = ratelimit.prune(max_age_sec=500)
    assert removed == 1
    with db.get_db() as conn:
        buckets = {r["bucket"] for r in conn.execute("SELECT bucket FROM usage_counters")}
    assert buckets == {"fresh"}


def test_peek_does_not_increment():
    ratelimit.take("b5", limit=1, window_sec=60)
    before = ratelimit.peek("b5", limit=1, window_sec=60)
    after = ratelimit.peek("b5", limit=1, window_sec=60)
    assert before.used == after.used == 1
    assert not before.allowed and not after.allowed


class _FakeRequest:
    def __init__(self, host, headers=None):
        self.client = type("C", (), {"host": host})()
        self.headers = headers or {}


def test_client_ip_ignores_xff_when_proxy_untrusted(monkeypatch):
    monkeypatch.setattr("server.config.TRUST_PROXY_IP", False)
    req = _FakeRequest("1.2.3.4", {"x-forwarded-for": "9.9.9.9, 8.8.8.8"})
    assert ratelimit.client_ip(req) == "1.2.3.4"


def test_client_ip_takes_the_last_hop_when_trusted(monkeypatch):
    monkeypatch.setattr("server.config.TRUST_PROXY_IP", True)
    req = _FakeRequest("1.2.3.4", {"x-forwarded-for": "9.9.9.9, 8.8.8.8"})
    assert ratelimit.client_ip(req) == "8.8.8.8"
