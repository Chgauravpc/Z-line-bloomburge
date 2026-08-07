"""D6: server/routers/demo_orders.py -- the demo order blotter, moved from browser
localStorage to the server. Still a DEMO log, never routed anywhere -- see the router's own
docstring and order-ticket.tsx's UI copy, which says exactly that.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import demo_orders as demo_orders_router


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(demo_orders_router.router)
    return app


def _register(app, username):
    c = TestClient(app)
    res = c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    assert res.status_code == 200
    return dict(c.cookies)


def _order(**overrides):
    body = {"symbol": "aapl", "side": "BUY", "qty": 10, "orderType": "MKT", "price": 150}
    body.update(overrides)
    return body


def test_requires_authentication(app):
    res = TestClient(app).get("/api/demo-orders")
    assert res.status_code == 401


def test_record_then_list(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/demo-orders", json=_order())
    assert res.status_code == 200
    body = res.json()
    assert body["symbol"] == "AAPL"
    assert body["side"] == "BUY"
    assert body["limitPrice"] is None

    assert len(client.get("/api/demo-orders").json()) == 1


def test_limit_order_records_the_limit_price(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/demo-orders", json=_order(orderType="LMT", limitPrice=145))
    assert res.json()["limitPrice"] == 145


def test_newest_first(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    client.post("/api/demo-orders", json=_order(symbol="AAPL"))
    client.post("/api/demo-orders", json=_order(symbol="MSFT"))
    listed = client.get("/api/demo-orders").json()
    assert [o["symbol"] for o in listed] == ["MSFT", "AAPL"]


def test_capped_at_the_configured_maximum(app, monkeypatch):
    monkeypatch.setattr(demo_orders_router, "MAX_DEMO_ORDERS_PER_USER", 3)
    client = TestClient(app, cookies=_register(app, "alice"))
    for i in range(5):
        client.post("/api/demo-orders", json=_order(symbol=f"SYM{i}"))
    listed = client.get("/api/demo-orders").json()
    assert len(listed) == 3
    assert [o["symbol"] for o in listed] == ["SYM4", "SYM3", "SYM2"]  # most recent 3 survive


def test_clear(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    client.post("/api/demo-orders", json=_order())
    assert client.delete("/api/demo-orders").status_code == 204
    assert client.get("/api/demo-orders").json() == []


def test_scoped_to_the_caller(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    bob = TestClient(app, cookies=_register(app, "bob"))
    alice.post("/api/demo-orders", json=_order())
    assert bob.get("/api/demo-orders").json() == []


def test_qty_must_be_positive(app):
    client = TestClient(app, cookies=_register(app, "alice"))
    res = client.post("/api/demo-orders", json=_order(qty=0))
    assert res.status_code == 400
