"""Tests for the session cookie in server/routers/auth.py.

The React terminal's login gate is this endpoint (`components/login-gate.tsx`), so these
flags are what actually stands between the terminal and an unauthenticated caller. The
`Secure` flag in particular is config-driven and defaults off, which is right for
http://127.0.0.1 development and wrong for anything behind TLS -- so it is worth a test that
fails loudly if the wiring is dropped.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.auth import SESSION_COOKIE
from server.routers import auth

CREDS = {"username": "cookie_probe", "password": "probe-password-123"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def cookie_header(res) -> str:
    return res.headers["set-cookie"]


def test_register_sets_an_httponly_lax_session_cookie(client):
    res = client.post("/api/auth/register", json=CREDS)
    assert res.status_code == 200
    header = cookie_header(res)
    assert SESSION_COOKIE in header
    assert "HttpOnly" in header      # JS must never be able to read it
    assert "SameSite=lax" in header  # blocks the cookie on cross-site POSTs


def test_the_cookie_is_not_secure_by_default(client):
    """Dev runs on plain http; a Secure cookie there would simply never come back."""
    assert config.SESSION_COOKIE_SECURE is False
    assert "Secure" not in cookie_header(client.post("/api/auth/register", json=CREDS))


def test_the_cookie_is_secure_when_configured(client, monkeypatch):
    """What a TLS deployment sets, per RUNBOOK section 9."""
    monkeypatch.setattr(config, "SESSION_COOKIE_SECURE", True)
    assert "Secure" in cookie_header(client.post("/api/auth/register", json=CREDS))


def test_the_session_survives_a_new_request_and_dies_on_logout(client):
    """The reload path the terminal depends on: no local flag, only this cookie."""
    client.post("/api/auth/register", json=CREDS)
    assert client.get("/api/auth/me").json() == {"username": CREDS["username"]}

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401


def test_login_with_a_wrong_password_sets_no_cookie(client):
    client.post("/api/auth/register", json=CREDS)
    client.cookies.clear()
    res = client.post("/api/auth/login", json={**CREDS, "password": "not-the-password"})
    assert res.status_code == 401
    assert "set-cookie" not in res.headers


def test_register_rejects_a_password_over_72_bytes(client):
    """bcrypt.hashpw raises ValueError above 72 bytes -- this is what stops that reaching
    the caller as an unhandled 500 instead of a 400."""
    res = client.post("/api/auth/register", json={"username": "long_pw_probe", "password": "a" * 73})
    assert res.status_code == 400


def test_the_first_account_on_an_empty_database_is_an_admin(client):
    """The virgin-database bootstrap rule (A5/A11): the very first registration on a fresh
    zlcg.db needs no invite code and lands app_role='admin', since server/admin_cli.py is
    otherwise the only door and it needs SOMEONE to already exist."""
    client.post("/api/auth/register", json=CREDS)
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT app_role FROM users WHERE username = ?", (CREDS["username"],)).fetchone()
    assert row["app_role"] == "admin"


def test_a_second_registration_on_the_same_database_is_not_an_admin(client, monkeypatch):
    """The bootstrap rule fires exactly once per database -- everyone after the first is
    subject to REGISTRATION_MODE like any other deployment."""
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    client.post("/api/auth/register", json=CREDS)
    client.cookies.clear()
    client.post("/api/auth/register", json={"username": "second_probe", "password": "probe-password-123"})
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT app_role FROM users WHERE username = 'second_probe'").fetchone()
    assert row["app_role"] == "user"
