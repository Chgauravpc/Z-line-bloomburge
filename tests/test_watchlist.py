"""D6: server/routers/watchlist.py -- the watchlist, moved from browser localStorage to the
server so it survives clearing site data and follows the user across devices.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import watchlist as watchlist_router


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(watchlist_router.router)
    return app


def _register(app, username):
    c = TestClient(app)
    res = c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    assert res.status_code == 200
    return dict(c.cookies)


def test_requires_authentication(app):
    res = TestClient(app).get("/api/watchlist")
    assert res.status_code == 401


def test_starts_empty(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    assert client.get("/api/watchlist").json() == []


def test_add_then_list_normalizes_to_uppercase(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    assert client.post("/api/watchlist", json={"symbol": "aapl"}).status_code == 204
    assert client.get("/api/watchlist").json() == ["AAPL"]


def test_adding_the_same_symbol_twice_is_a_no_op(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    client.post("/api/watchlist", json={"symbol": "AAPL"})
    client.post("/api/watchlist", json={"symbol": "AAPL"})
    assert client.get("/api/watchlist").json() == ["AAPL"]


def test_remove(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    client.post("/api/watchlist", json={"symbol": "AAPL"})
    assert client.delete("/api/watchlist/AAPL").status_code == 204
    assert client.get("/api/watchlist").json() == []


def test_removing_a_symbol_never_added_is_not_an_error(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    assert client.delete("/api/watchlist/AAPL").status_code == 204


def test_scoped_to_the_caller_not_every_account(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    bob = TestClient(app, cookies=_register(app, "bob"))
    alice.post("/api/watchlist", json={"symbol": "AAPL"})
    assert bob.get("/api/watchlist").json() == []


def test_empty_symbol_is_refused(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/watchlist", json={"symbol": "   "})
    assert res.status_code == 400
