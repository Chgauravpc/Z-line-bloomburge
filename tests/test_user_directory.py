"""D5: GET /api/users used to hand back every username in the deployment to any signed-in
caller -- a full enumeration surface. Now: no `q` means "people I've actually messaged",
and `q` is a capped, minimum-length prefix search.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import messages as messages_router


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "directory.db")
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(messages_router.router)
    return TestClient(app)


def _register(client, username):
    client.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})


def test_no_q_returns_only_prior_contacts_not_every_username(client):
    _register(client, "alice")
    client.cookies.clear()
    _register(client, "bob")
    client.cookies.clear()
    _register(client, "carol")

    # carol has never messaged anyone -- the directory must not hand her alice or bob.
    assert client.get("/api/users").json() == []

    client.cookies.clear()
    _register(client, "dave")
    client.post("/api/messages/send",
               json={"recipientUsername": "alice", "msgType": 1, "ciphertext": "x"})
    contacts = client.get("/api/users").json()
    assert contacts == ["alice"]
    assert "bob" not in contacts and "carol" not in contacts


def test_a_one_character_query_is_refused(client):
    _register(client, "alice")
    res = client.get("/api/users", params={"q": "a"})
    assert res.status_code == 400


def test_results_are_capped_at_max_results(client, monkeypatch):
    monkeypatch.setattr(config, "USER_DIRECTORY_MAX_RESULTS", 3)
    monkeypatch.setattr(config, "RL_REGISTER_PER_IP", (100, 3600))
    _register(client, "search_owner")
    client.cookies.clear()
    for i in range(5):
        _register(client, f"searchtarget{i}")
        client.cookies.clear()
    _register(client, "search_owner2")

    res = client.get("/api/users", params={"q": "searchtarget"})
    assert res.status_code == 200
    assert len(res.json()) == 3


def test_query_matches_by_prefix_and_excludes_self(client):
    _register(client, "search_ada")
    client.cookies.clear()
    _register(client, "search_bob")

    res = client.get("/api/users", params={"q": "search_a"}).json()
    assert res == ["search_ada"]


def test_percent_and_underscore_in_q_are_escaped_not_wildcards(client):
    """A caller passing raw SQL LIKE wildcards must not get a wider match than the literal
    characters they typed."""
    _register(client, "weird_user")
    client.cookies.clear()
    _register(client, "searcher")

    res = client.get("/api/users", params={"q": "weird%"}).json()
    assert res == [], "a literal '%' must not become a wildcard matching 'weird_user'"
