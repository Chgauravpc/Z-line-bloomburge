"""D3: /api/universe must not let a filed EPS from an unrelated period pose as this quarter's
reported print.

Before this fix, `eps = sf.get("eps") if sf.get("eps") is not None else e.get("eps")` let the
SEC's latest as-filed quarterly EPS win over the earnings-calendar figure whenever SEC data was
present -- including on a row whose `eDate` is in the future, where `fetch_earnings` deliberately
returns `eps: None`. The earnings table then showed a filed figure beside a not-yet-reported date
and read as an already-reported beat or miss (I1's bug). The fix carries the SEC figure as its
own field, `epsFiled`, and never lets it fill `eps`.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.cache import cache
from server.routers import universe as universe_router


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(universe_router.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch):
    monkeypatch.setattr(cache._backend, "_data", dict(cache._backend._data), raising=False)
    for key in ("fundamentals", "earnings", "sec:facts"):
        cache.set(key, {})
    monkeypatch.setattr(universe_router.stream_client, "merged_quotes", lambda: {})


def _aapl(rows):
    return next(r for r in rows if r["t"] == "AAPL")


def test_a_future_earnings_date_shows_no_eps_even_when_sec_has_a_filed_figure(client):
    """The exact corruption D3 fixes: a filed figure must never stand in for an unreported print."""
    cache.set("earnings", {"AAPL": {"eps": None, "epsE": 2.10, "eDate": "2099-01-01",
                                     "eDatePast": False}})
    cache.set("sec:facts", {"AAPL": {"eps": 8.71}})

    row = _aapl(client.get("/api/universe").json())

    assert row["eps"] is None, "a future earnings date must never show a reported EPS"
    assert row["epsFiled"] == 8.71, "the SEC figure is still carried, just in its own field"


def test_a_past_earnings_date_shows_the_reported_figure_not_the_filed_one(client):
    """The two are different periods; `eps` must stay the earnings-calendar print regardless of
    what SEC has filed most recently."""
    cache.set("earnings", {"AAPL": {"eps": 2.02, "epsE": 1.95, "eDate": "2026-01-30",
                                     "eDatePast": True}})
    cache.set("sec:facts", {"AAPL": {"eps": 8.71}})

    row = _aapl(client.get("/api/universe").json())

    assert row["eps"] == 2.02
    assert row["epsFiled"] == 8.71


def test_no_sec_coverage_leaves_eps_filed_null_without_touching_eps(client):
    cache.set("earnings", {"AAPL": {"eps": 2.02, "epsE": 1.95, "eDate": "2026-01-30",
                                     "eDatePast": True}})
    cache.set("sec:facts", {})

    row = _aapl(client.get("/api/universe").json())

    assert row["eps"] == 2.02
    assert row["epsFiled"] is None
