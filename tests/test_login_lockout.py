"""A6: login rate limiting -- the per-IP window and the per-username lockout.

The anti-enumeration pin matters most here: docs/ARCHITECTURE.md claims login is
indistinguishable for a wrong password vs. an unknown username, and a lockout that surfaced
as 429 only for real accounts would hand that property straight back.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router

CREDS = {"username": "lockout_probe", "password": "correct-horse-1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "lockout.db")
    db.init_db()
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app)


@pytest.fixture
def registered(client):
    client.post("/api/auth/register", json=CREDS)
    client.cookies.clear()
    return client


def test_n_failures_lock_the_username_and_the_locked_response_is_401_not_429(registered, monkeypatch):
    monkeypatch.setattr(config, "RL_LOGIN_FAILS_PER_USERNAME", (3, 15 * 60))
    monkeypatch.setattr(config, "RL_LOGIN_LOCKOUT_SEC", 900)

    wrong = {**CREDS, "password": "not-the-password"}
    for _ in range(3):
        res = registered.post("/api/auth/login", json=wrong)
        assert res.status_code == 401

    locked = registered.post("/api/auth/login", json=wrong)
    assert locked.status_code == 401, "a lockout must read identically to a wrong password"
    assert locked.json() == registered.post("/api/auth/login", json=wrong).json()

    # Even the CORRECT password is refused while locked -- the lockout is on the username,
    # not on repeating bad guesses.
    still_locked = registered.post("/api/auth/login", json=CREDS)
    assert still_locked.status_code == 401


def test_a_successful_login_clears_the_failure_count(registered, monkeypatch):
    monkeypatch.setattr(config, "RL_LOGIN_FAILS_PER_USERNAME", (3, 15 * 60))
    wrong = {**CREDS, "password": "not-the-password"}
    registered.post("/api/auth/login", json=wrong)
    registered.post("/api/auth/login", json=wrong)

    ok = registered.post("/api/auth/login", json=CREDS)
    assert ok.status_code == 200

    # The count reset, so two more failures should not lock it out yet.
    registered.post("/api/auth/login", json=wrong)
    res = registered.post("/api/auth/login", json=wrong)
    assert res.status_code == 401
    # And a third correct attempt should still succeed (not locked).
    assert registered.post("/api/auth/login", json=CREDS).status_code == 200


def test_the_per_ip_limit_returns_429_with_retry_after(registered, monkeypatch):
    monkeypatch.setattr(config, "RL_LOGIN_PER_IP", (2, 15 * 60))
    wrong = {**CREDS, "password": "not-the-password"}
    registered.post("/api/auth/login", json=wrong)
    registered.post("/api/auth/login", json=wrong)
    res = registered.post("/api/auth/login", json=wrong)
    assert res.status_code == 429
    assert "retry-after" in {k.lower() for k in res.headers}


def test_the_lockout_survives_a_simulated_restart(registered, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RL_LOGIN_FAILS_PER_USERNAME", (2, 15 * 60))
    wrong = {**CREDS, "password": "not-the-password"}
    registered.post("/api/auth/login", json=wrong)
    registered.post("/api/auth/login", json=wrong)

    # A fresh connection to the SAME database file stands in for a process restart -- the
    # counter is a row in zlcg.db, not a process-local dict, so it must still be there.
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT count FROM usage_counters WHERE bucket = ?",
            (f"login:user:{CREDS['username'].lower()}",),
        ).fetchone()
    assert row is not None and row["count"] >= 2

    # Even the CORRECT password is refused while the failure count sits at the limit -- a
    # dict-backed counter would have forgotten this the moment the process restarted.
    still_locked = registered.post("/api/auth/login", json=CREDS)
    assert still_locked.status_code == 401


def test_is_active_false_refuses_login(registered):
    with db.get_db() as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE username = ?", (CREDS["username"],))
    res = registered.post("/api/auth/login", json=CREDS)
    assert res.status_code == 401
