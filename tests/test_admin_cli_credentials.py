"""AUTH12: `admin_cli.py`'s two credential commands, which the cutover silently broke.

Worth its own file because of HOW they broke. `reset-password` wrote `users.password_hash` and
deleted `sessions` rows; after the cutover nothing reads either, so the command printed
"password reset for <user>; all sessions for that account were signed out" and changed **nothing**
— the user kept logging in with the old password and every live session kept working. No error, no
exception, no failing test: the loudest possible success message over a complete no-op. `deactivate`
was half-broken the same way (its `is_active = 0` still bites, its session delete does not).

That is the failure mode AUTH8 names — a second implementation of something the provider now owns,
still running, still believed. These tests exist so the break-glass path cannot regress into it
again quietly.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import admin_cli, config, db, supabase_client
from server.routers import auth as auth_router

CREDS = {"username": "cli_probe", "password": "correct-horse-1"}
NEW_PASSWORD = "a-different-correct-horse-2"


@pytest.fixture
def client(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    c = TestClient(app)
    assert c.post("/api/auth/register", json=CREDS).status_code == 200
    return c


@pytest.fixture
def answer_the_prompts(monkeypatch):
    """`reset_password` asks for the password twice via getpass and then for the username, as a
    confirmation, because it destroys the account's message history."""
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda *_: NEW_PASSWORD)
    monkeypatch.setattr("builtins.input", lambda *_: CREDS["username"])


def test_reset_password_actually_changes_the_password_at_the_provider(
        client, answer_the_prompts, gotrue):
    admin_cli.reset_password(CREDS["username"])

    email = supabase_client.email_for_username(CREDS["username"])
    assert gotrue.users[email]["password"] == NEW_PASSWORD

    fresh = TestClient(client.app)
    assert fresh.post("/api/auth/login", json=CREDS).status_code == 401, "the OLD password"
    assert fresh.post("/api/auth/login", json={
        "username": CREDS["username"], "password": NEW_PASSWORD}).status_code == 200


def test_reset_password_signs_the_account_out_everywhere(client, answer_the_prompts):
    """What the command's own success message promises. It used to promise it and do nothing."""
    assert client.get("/api/auth/me").status_code == 200
    admin_cli.reset_password(CREDS["username"])
    assert client.get("/api/auth/me").status_code == 401


def test_reset_password_refuses_an_unconfirmed_username(client, monkeypatch, gotrue):
    """The confirmation is not ceremony: an operator reset destroys the Olm message history on
    every device, because the pickle key is PBKDF2 over the password and nobody here has the old
    one to re-wrap with (AUTH3/AUTH4). Fat-fingering the username must not be enough."""
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda *_: NEW_PASSWORD)
    monkeypatch.setattr("builtins.input", lambda *_: "not-the-username")

    with pytest.raises(SystemExit):
        admin_cli.reset_password(CREDS["username"])

    email = supabase_client.email_for_username(CREDS["username"])
    assert gotrue.users[email]["password"] == CREDS["password"], "nothing may have changed"


def test_reset_password_on_an_unknown_user_exits_before_touching_the_provider(
        client, answer_the_prompts, gotrue):
    before = dict(gotrue.users)
    with pytest.raises(SystemExit):
        admin_cli.reset_password("nobody_here")
    assert gotrue.users == before


def test_a_provider_outage_fails_loudly_rather_than_reporting_success(
        client, answer_the_prompts, gotrue):
    """The specific regression this file is about: a reset that could not happen must not print
    that it happened."""
    gotrue.unavailable = True
    with pytest.raises(SystemExit):
        admin_cli.reset_password(CREDS["username"])
    # And the account is untouched -- still signed in, still on the old password.
    gotrue.unavailable = False
    assert client.get("/api/auth/me").status_code == 200


def test_deactivate_refuses_the_account_and_revokes_its_live_tokens(client):
    admin_cli.deactivate(CREDS["username"])

    assert client.get("/api/auth/me").status_code == 401
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT is_active, tokens_valid_after FROM users WHERE username = %s",
            (CREDS["username"],)).fetchone()
    assert row["is_active"] == 0
    # Both halves. `is_active` alone already refuses the next HTTP request, but it does not reach
    # a socket that is already open -- that one re-checks nothing until its token expires, and
    # `tokens_valid_after` is what its next reconnect hits.
    assert row["tokens_valid_after"] is not None
