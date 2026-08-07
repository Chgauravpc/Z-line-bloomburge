"""D6: server/routers/positions.py -- position notes, moved from browser localStorage to
the server. Still "notes to self," not a real holding or execution record -- see the
router's own docstring.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import positions as positions_router


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(positions_router.router)
    return app


def _register(app, username):
    c = TestClient(app)
    res = c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    assert res.status_code == 200
    return dict(c.cookies)


def test_requires_authentication(app):
    res = TestClient(app).get("/api/positions")
    assert res.status_code == 401


def test_add_then_list(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/positions", json={"symbol": "aapl", "shares": 10, "avgCost": 150})
    assert res.status_code == 200
    body = res.json()
    assert body["symbol"] == "AAPL"
    assert body["shares"] == 10
    assert body["avgCost"] == 150
    assert isinstance(body["id"], int)

    listed = client.get("/api/positions").json()
    assert len(listed) == 1
    assert listed[0]["symbol"] == "AAPL"


def test_adding_the_same_symbol_again_averages_into_the_existing_lot(app):
    """Pins the exact averaging formula positions.ts's own add() used client-side, so the
    server-side upsert is a behaviour-preserving move, not a silent change in what "add"
    means."""
    client = TestClient(app, cookies=_register(app, "alice"))
    client.post("/api/positions", json={"symbol": "AAPL", "shares": 10, "avgCost": 100})
    res = client.post("/api/positions", json={"symbol": "AAPL", "shares": 10, "avgCost": 200})
    body = res.json()
    assert body["shares"] == 20
    assert body["avgCost"] == 150  # (100*10 + 200*10) / 20

    listed = client.get("/api/positions").json()
    assert len(listed) == 1  # never two rows for the same symbol


def test_remove(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    added = client.post(
        "/api/positions", json={"symbol": "AAPL", "shares": 10, "avgCost": 150}
    ).json()
    assert client.delete(f"/api/positions/{added['id']}").status_code == 204
    assert client.get("/api/positions").json() == []


def test_cannot_remove_someone_elses_position(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    bob = TestClient(app, cookies=_register(app, "bob"))
    added = alice.post(
        "/api/positions", json={"symbol": "AAPL", "shares": 10, "avgCost": 150}
    ).json()

    bob.delete(f"/api/positions/{added['id']}")  # scoped by user_id -- a silent no-op for bob
    assert alice.get("/api/positions").json() != []  # alice's position survives


def test_shares_must_be_positive(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/positions", json={"symbol": "AAPL", "shares": 0, "avgCost": 150})
    assert res.status_code == 400


def test_avg_cost_must_be_positive(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/positions", json={"symbol": "AAPL", "shares": 10, "avgCost": 0})
    assert res.status_code == 400
