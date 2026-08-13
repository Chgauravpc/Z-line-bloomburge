"""Tests for the auth cookies in server/routers/auth.py.

The React terminal's login gate is this endpoint (`components/login-gate.tsx`), so these
flags are what actually stands between the terminal and an unauthenticated caller. The
`Secure` flag in particular is config-driven and defaults off, which is right for
http://127.0.0.1 development and wrong for anything behind TLS -- so it is worth a test that
fails loudly if the wiring is dropped.

AUTH12 replaced the one opaque `zlcg_session` cookie with two: `zlcg_at` (the Supabase access
token, `Path=/`, sent on every request AND on both WebSocket handshakes) and `zlcg_rt` (the
refresh token, `SameSite=Strict` and path-scoped to `/api/auth/refresh` so it is not attached to
anything else). The flag assertions below are per-cookie for that reason -- a single
`"SameSite=strict" in header` check would pass on a response that got them the wrong way round.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth

CREDS = {"username": "cookie_probe", "password": "probe-password-123"}


@pytest.fixture
def client(zlcg_db):
    db.init_db()
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def cookie_header(res) -> str:
    return res.headers["set-cookie"]


def set_cookie_for(res, name: str) -> str:
    """The one `Set-Cookie` line for `name`. There are two per authenticating response now, and
    `res.headers["set-cookie"]` joins them, so a test that means to assert about one of them has
    to pick it out rather than substring-match the pair."""
    matches = [h for h in res.headers.get_list("set-cookie") if h.startswith(f"{name}=")]
    assert len(matches) == 1, f"expected exactly one Set-Cookie for {name}, got {matches!r}"
    return matches[0]


def test_register_sets_an_httponly_lax_access_cookie(client):
    res = client.post("/api/auth/register", json=CREDS)
    assert res.status_code == 200
    header = set_cookie_for(res, config.ACCESS_COOKIE)
    assert "HttpOnly" in header      # JS must never be able to read it
    assert "SameSite=lax" in header  # blocks the cookie on cross-site POSTs
    assert "Path=/" in header        # and it must reach both WebSocket handshakes


def test_register_sets_a_strict_path_scoped_refresh_cookie(client):
    """The refresh token is the longer-lived of the two, so it is scoped harder: Strict (nothing
    but our own fetch to our own route ever needs it) and confined to the refresh path, so it is
    not sent on the several hundred other requests a terminal session makes."""
    header = set_cookie_for(client.post("/api/auth/register", json=CREDS), config.REFRESH_COOKIE)
    assert "HttpOnly" in header
    assert "SameSite=strict" in header
    assert f"Path={config.REFRESH_COOKIE_PATH}" in header


def test_neither_cookie_is_secure_by_default(client):
    """Dev runs on plain http; a Secure cookie there would simply never come back."""
    assert config.SESSION_COOKIE_SECURE is False
    res = client.post("/api/auth/register", json=CREDS)
    assert "Secure" not in set_cookie_for(res, config.ACCESS_COOKIE)
    assert "Secure" not in set_cookie_for(res, config.REFRESH_COOKIE)


def test_both_cookies_are_secure_when_configured(client, monkeypatch):
    """What a TLS deployment sets, per RUNBOOK section 9. Both, or the weaker one is the one an
    attacker on the network reads."""
    monkeypatch.setattr(config, "SESSION_COOKIE_SECURE", True)
    res = client.post("/api/auth/register", json=CREDS)
    assert "Secure" in set_cookie_for(res, config.ACCESS_COOKIE)
    assert "Secure" in set_cookie_for(res, config.REFRESH_COOKIE)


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
    """Originally bcrypt's own limit. Kept after AUTH12 (Supabase holds the password now) because
    it is what the login form advertises, and because an account created above it could not be
    carried into a bcrypt-hashing system by AUTH7's import path."""
    res = client.post("/api/auth/register", json={"username": "long_pw_probe", "password": "a" * 73})
    assert res.status_code == 400


def test_the_first_account_on_an_empty_database_is_an_admin(client):
    """The virgin-database bootstrap rule (A5/A11): the very first registration on a fresh
    zlcg.db needs no invite code and lands app_role='admin', since server/admin_cli.py is
    otherwise the only door and it needs SOMEONE to already exist."""
    client.post("/api/auth/register", json=CREDS)
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT app_role FROM users WHERE username = %s", (CREDS["username"],)).fetchone()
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
