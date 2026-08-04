"""A9: password change, sign-out-everywhere, the caller's own session list, and the idle
timeout / touch-throttle that make user_for_token do more than look a token up.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.auth import SESSION_COOKIE, _hash_token
from server.routers import auth as auth_router

CREDS = {"username": "session_probe", "password": "correct-horse-1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "sessions.db")
    db.init_db()
    # A5: several tests here register a SECOND user (the first is the bootstrap admin);
    # session lifecycle, not registration control, is what this file tests.
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app)


@pytest.fixture
def registered(client):
    client.post("/api/auth/register", json=CREDS)
    return client


def test_password_change_signs_out_other_sessions_but_not_the_current_one(registered):
    other = TestClient(registered.app)
    other.post("/api/auth/login", json=CREDS)
    assert other.get("/api/auth/me").status_code == 200

    res = registered.post("/api/auth/password", json={
        "currentPassword": CREDS["password"], "newPassword": "a-new-correct-horse-1"})
    assert res.status_code == 200

    assert registered.get("/api/auth/me").status_code == 200, "the CURRENT session still works"
    assert other.get("/api/auth/me").status_code == 401, "the OTHER session was signed out"


def test_wrong_current_password_401s_and_changes_nothing(registered):
    res = registered.post("/api/auth/password", json={
        "currentPassword": "not-the-password", "newPassword": "a-new-correct-horse-1"})
    assert res.status_code == 401

    registered.cookies.clear()
    still_old = registered.post("/api/auth/login", json=CREDS)
    assert still_old.status_code == 200


def test_the_72_byte_rule_applies_to_the_new_password_too(registered):
    res = registered.post("/api/auth/password", json={
        "currentPassword": CREDS["password"], "newPassword": "a" * 73})
    assert res.status_code == 400


def test_logout_all_kills_every_session(registered):
    other = TestClient(registered.app)
    other.post("/api/auth/login", json=CREDS)

    registered.post("/api/auth/logout-all")

    assert registered.get("/api/auth/me").status_code == 401
    assert other.get("/api/auth/me").status_code == 401


def test_sessions_endpoint_lists_only_the_callers_own_and_no_token(registered):
    other_user = TestClient(registered.app)
    other_user.post("/api/auth/register", json={"username": "someone_else", "password": "correct-horse-1"})

    res = registered.get("/api/auth/sessions")
    assert res.status_code == 200
    sessions = res.json()
    assert len(sessions) == 1
    # No cookie value anywhere in the body -- not even a prefix.
    my_cookie = registered.cookies.get(SESSION_COOKIE)
    assert my_cookie not in res.text


def test_a_session_idle_past_the_timeout_is_rejected_and_deleted(registered, monkeypatch):
    monkeypatch.setattr(config, "SESSION_IDLE_TIMEOUT_DAYS", 7)
    # sessions.token stores sha256(token), not the raw cookie value (tracker D1) -- every direct
    # SQL touch in this file has to hash it the same way auth.py does before comparing.
    token = _hash_token(registered.cookies.get(SESSION_COOKIE))
    stale = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token = ?", (stale, token))

    res = registered.get("/api/auth/me")
    assert res.status_code == 401

    with db.get_db() as conn:
        row = conn.execute("SELECT 1 FROM sessions WHERE token = ?", (token,)).fetchone()
    assert row is None, "the expired session row must be deleted, not just refused"


def test_last_seen_at_advances_after_the_touch_interval_but_not_before(registered, monkeypatch):
    monkeypatch.setattr(config, "SESSION_TOUCH_INTERVAL_SEC", 300)
    token = _hash_token(registered.cookies.get(SESSION_COOKIE))

    recent = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token = ?", (recent, token))
    registered.get("/api/auth/me")
    with db.get_db() as conn:
        row = conn.execute("SELECT last_seen_at FROM sessions WHERE token = ?", (token,)).fetchone()
    assert row["last_seen_at"] == recent, (
        "a request inside the touch interval must not write on every poll")

    old = (datetime.now(timezone.utc) - timedelta(seconds=400)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token = ?", (old, token))
    registered.get("/api/auth/me")
    with db.get_db() as conn:
        row = conn.execute("SELECT last_seen_at FROM sessions WHERE token = ?", (token,)).fetchone()
    assert row["last_seen_at"] != old, "past the touch interval, last_seen_at must advance"


def test_logging_in_twice_from_the_same_client_leaves_exactly_one_live_session(client):
    client.post("/api/auth/register", json=CREDS)
    with db.get_db() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
    assert n == 1

    client.post("/api/auth/login", json=CREDS)
    with db.get_db() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
    assert n == 1, "a re-login on the same client must rotate, not accumulate, sessions"
