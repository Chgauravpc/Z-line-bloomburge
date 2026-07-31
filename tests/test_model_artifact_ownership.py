"""A3: modeling uploads and workbooks are bound to their owner.

The token was never guessable (secrets.token_urlsafe(16), 128 bits) -- what this fixes is a
SHARED download url, a far more likely leak than a brute force. A build+download flow over
HTTP as two different users is the regression this file exists to catch.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.modeling import store
from server.routers import auth as auth_router
from server.routers import model_copilot


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ownership.db")
    db.init_db()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(model_copilot.router)
    return TestClient(app)


def _register(client, username):
    client.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})


def _good_spec():
    return {
        "model_type": "income_statement",
        "company": "Harbour Freight Rail",
        "periods": ["FY2024", "FY2025"],
        "sections": {"revenue": [{"label": "Intermodal haulage", "values": [800.0, 860.0]}],
                     "operating_expenses": [{"label": "Crew and dispatch",
                                             "values": [300.0, 315.0]}]},
        "assumptions": {"tax_rate": 0.25},
    }


def test_user_b_gets_404_on_user_as_download_token_identical_to_expired(client, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")  # "alice" is the bootstrap admin
    _register(client, "alice")
    from server import llm, llm_budget
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm_budget, "decline_reason", lambda subject: None)

    def fake_run_tools(messages, tools, fns, **kw):
        fns["build_model"](spec=_good_spec())
        return "built it"

    monkeypatch.setattr(llm, "run_tools", fake_run_tools)
    body = client.post("/api/model/chat", json={"question": "build me an income statement"}).json()
    url = body["download"]["url"]
    assert client.get(url).status_code == 200, "the owner can read their own workbook"

    client.post("/api/auth/logout")
    _register(client, "bob")
    stranger_res = client.get(url)
    expired_res = client.get("/api/model/download/definitely-not-a-real-token")
    assert stranger_res.status_code == expired_res.status_code == 404
    assert stranger_res.text == expired_res.text, (
        "a token owned by someone else must be indistinguishable from an expired one")


def test_anonymous_download_401s(client):
    assert client.get("/api/model/download/whatever").status_code == 401


def test_get_at_the_store_level_returns_none_for_the_wrong_owner():
    s = store.TTLStore(ttl=60, max_entries=4)
    token = s.put({"data": b"x"}, owner=1)
    assert s.get(token, owner=2) is None
    assert s.get(token, owner=1) == {"data": b"x"}
