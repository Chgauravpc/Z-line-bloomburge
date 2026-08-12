"""D4 (2.7): server/routers/account.py's GET /api/account/export -- the "send me my data"
answer a GDPR/CCPA request needs. Scoped to what export actually promises: the caller's own
rows, nothing more, and never a live credential (the session token itself).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import account as account_router
from server.routers import auth as auth_router
from server.routers import messages as messages_router


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(account_router.router)
    app.include_router(messages_router.router)
    return app


def _register(app, username):
    c = TestClient(app)
    res = c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    assert res.status_code == 200
    return dict(c.cookies)


def test_export_requires_authentication(app):
    res = TestClient(app).get("/api/account/export")
    assert res.status_code == 401


def test_export_returns_the_callers_own_account_row(app):
    cookies = _register(app, "alice")
    client = TestClient(app, cookies=cookies)

    res = client.get("/api/account/export")
    assert res.status_code == 200
    body = res.json()
    assert body["account"]["username"] == "alice"
    assert body["profile"] is None       # never set one
    assert body["identityKeys"] is None  # never published one
    assert body["messages"] == []


def test_export_lists_the_callers_sessions_but_never_a_token(app):
    cookies = _register(app, "alice")
    client = TestClient(app, cookies=cookies)

    res = client.get("/api/account/export")
    body = res.json()
    # AUTH12: nothing writes `sessions` any more (Supabase owns the credential), so the export's
    # own session list is empty rather than one-per-login. Kept in the payload rather than
    # dropped: a deployment that predates the cutover still has rows there, and an export that
    # silently omitted them would be an incomplete answer to a GDPR request.
    assert body["sessions"] == []

    # The rule that has not changed -- a token is a live credential, not a historical record, so
    # it must never round-trip through export.
    assert cookies[config.ACCESS_COOKIE] not in res.text


def test_export_includes_messages_from_both_sides_of_a_conversation(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    bob = TestClient(app, cookies=_register(app, "bob"))

    send = alice.post("/api/messages/send", json={
        "recipientUsername": "bob", "msgType": 0, "ciphertext": "hi bob"})
    assert send.status_code == 200

    alice_export = alice.get("/api/account/export").json()
    assert len(alice_export["messages"]) == 1
    assert alice_export["messages"][0]["senderUsername"] == "alice"
    assert alice_export["messages"][0]["recipientUsername"] == "bob"
    assert alice_export["messages"][0]["ciphertext"] == "hi bob"

    bob_export = bob.get("/api/account/export").json()
    assert len(bob_export["messages"]) == 1


def test_export_is_scoped_to_the_caller_not_every_account(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    _register(app, "bob")  # a second account whose data alice must never see

    body = alice.get("/api/account/export").json()
    assert body["account"]["username"] == "alice"
    assert body["messages"] == []

def test_delete_account_requires_the_current_password(app):
    cookies = _register(app, "alice")
    client = TestClient(app, cookies=cookies)

    res = client.request("DELETE", "/api/account", json={"password": "wrong-password"})
    assert res.status_code == 401

    # nothing erased -- the session still works
    assert client.get("/api/account/export").status_code == 200


def test_delete_account_erases_the_account_and_signs_out_the_session(app):
    cookies = _register(app, "alice")
    client = TestClient(app, cookies=cookies)

    res = client.request("DELETE", "/api/account", json={"password": "correct-horse-1"})
    assert res.status_code == 200
    assert res.json() == {"ok": True}

    # the same cookie no longer authenticates anything
    assert client.get("/api/account/export").status_code == 401

    # the account is genuinely gone, not just logged out -- a fresh login fails too
    fresh = TestClient(app)
    login = fresh.post("/api/auth/login", json={"username": "alice", "password": "correct-horse-1"})
    assert login.status_code == 401


def test_delete_account_removes_messages_from_both_sides_of_the_conversation(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    bob = TestClient(app, cookies=_register(app, "bob"))

    send = alice.post("/api/messages/send", json={
        "recipientUsername": "bob", "msgType": 0, "ciphertext": "hi bob"})
    assert send.status_code == 200

    res = alice.request("DELETE", "/api/account", json={"password": "correct-horse-1"})
    assert res.status_code == 200

    # bob's own account is untouched, but the shared message is gone -- erasing alice's
    # data necessarily erases her side of a row with no independent existence per party
    bob_export = bob.get("/api/account/export").json()
    assert bob_export["account"]["username"] == "bob"
    assert bob_export["messages"] == []


def test_delete_account_requires_authentication(app):
    res = TestClient(app).request("DELETE", "/api/account", json={"password": "irrelevant"})
    assert res.status_code == 401