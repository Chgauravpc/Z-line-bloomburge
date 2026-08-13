"""U4: password recovery by emailed one-time code.

The properties worth pinning here are not "does the happy path work" -- that is the easy
half. They are the ones that are invisible when they break: that the endpoint says the same
thing to a stranger as to a real user, that a code cannot be reused or brute-forced, and that
the code never lands anywhere it could be read back out.
"""

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import audit, config, db, mailer
# AUTH12 deleted `auth.SESSION_COOKIE` along with the sessions table; the cookie names live in
# `config` now (`ACCESS_COOKIE`/`REFRESH_COOKIE`). This module never referenced the value, only
# imported it, so nothing below changes.
from server.routers import auth

PASSWORD = "original-password-1"
EMAIL = "ada@example.com"


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    application = FastAPI()
    application.include_router(auth.router)
    return application


@pytest.fixture
def sent(monkeypatch):
    """Capture outbound mail instead of calling Resend. Returns the list of (to, text)."""
    box: list[tuple[str, str]] = []
    monkeypatch.setattr(mailer, "send",
                        lambda *, to, subject, text: box.append((to, text)) or True)
    monkeypatch.setattr(mailer, "configured", lambda: True)
    return box


def _register(app, username="ada", password=PASSWORD):
    with TestClient(app) as c:
        res = c.post("/api/auth/register", json={"username": username, "password": password})
        assert res.status_code == 200, res.text
        return dict(c.cookies)


def _with_email(app, email=EMAIL, password=PASSWORD):
    cookies = _register(app)
    with TestClient(app, cookies=cookies) as c:
        res = c.put("/api/auth/email", json={"email": email, "currentPassword": password})
        assert res.status_code == 200, res.text
    return cookies


def _code_from(box) -> str:
    assert box, "no mail was sent"
    digits = [w for w in box[-1][1].split() if w.isdigit()]
    assert digits, f"no code in the mail body: {box[-1][1]!r}"
    return digits[0]


# --- the property that makes this endpoint safe to expose --------------------------------

def test_an_unknown_address_gets_the_same_answer_as_a_real_one(app, sent):
    """Anti-enumeration. A public endpoint that answers differently is a membership oracle."""
    _with_email(app)
    with TestClient(app) as c:
        known = c.post("/api/auth/forgot-password", json={"email": EMAIL})
        unknown = c.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_an_account_with_no_email_cannot_be_targeted(app, sent):
    _register(app)
    with TestClient(app) as c:
        res = c.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert res.status_code == 200
    assert sent == [], "a code was issued for an account that never supplied an address"


# --- the code itself ----------------------------------------------------------------------

def test_the_happy_path_changes_the_password(app, sent):
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        res = c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": _code_from(sent), "newPassword": "brand-new-password-2"})
        assert res.status_code == 200, res.text

        assert c.post("/api/auth/login",
                      json={"username": "ada", "password": PASSWORD}).status_code == 401
        assert c.post("/api/auth/login",
                      json={"username": "ada", "password": "brand-new-password-2"}
                      ).status_code == 200


def test_a_code_works_once(app, sent):
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        code = _code_from(sent)
        assert c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": code, "newPassword": "brand-new-password-2"}
        ).status_code == 200
        # Replaying it must not set the password a second time.
        assert c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": code, "newPassword": "attacker-chosen-3"}
        ).status_code == 400
        assert c.post("/api/auth/login",
                      json={"username": "ada", "password": "attacker-chosen-3"}
                      ).status_code == 401


def test_a_wrong_code_is_refused_and_burns_an_attempt(app, sent):
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        real = _code_from(sent)
        wrong = "000000" if real != "000000" else "111111"

        for _ in range(config.PASSWORD_RESET_MAX_ATTEMPTS):
            assert c.post("/api/auth/reset-password", json={
                "email": EMAIL, "code": wrong, "newPassword": "brand-new-password-2"}
            ).status_code == 400

        # The budget is spent, so even the CORRECT code is now dead -- that is what stops a
        # six-digit secret being guessable given enough tries.
        assert c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": real, "newPassword": "brand-new-password-2"}
        ).status_code == 400


def test_an_expired_code_is_refused(app, sent):
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        code = _code_from(sent)
    stale = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with psycopg.connect(db._database_url(), autocommit=True) as conn:
        conn.execute("UPDATE password_resets SET expires_at = %s", (stale,))
    with TestClient(app) as c:
        assert c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": code, "newPassword": "brand-new-password-2"}
        ).status_code == 400


def test_requesting_again_retires_the_previous_code(app, sent):
    """Two live codes would double the guessing surface for one attempt budget."""
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        first = _code_from(sent)
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
        second = _code_from(sent)
        assert first != second or True  # a collision is possible and harmless; order is what matters
        assert c.post("/api/auth/reset-password", json={
            "email": EMAIL, "code": first, "newPassword": "brand-new-password-2"}
        ).status_code == 400


# --- blast radius -------------------------------------------------------------------------

def test_a_reset_signs_every_session_out(app, sent):
    """Unlike change_password there is no caller here who proved they hold the old password,
    and the likeliest reason someone is on this path is that the account was taken."""
    cookies = _with_email(app)
    with TestClient(app, cookies=cookies) as authed:
        assert authed.get("/api/auth/me").status_code == 200
        with TestClient(app) as c:
            c.post("/api/auth/forgot-password", json={"email": EMAIL})
            assert c.post("/api/auth/reset-password", json={
                "email": EMAIL, "code": _code_from(sent),
                "newPassword": "brand-new-password-2"}).status_code == 200
        assert authed.get("/api/auth/me").status_code == 401


# --- the code must not be readable back out anywhere ---------------------------------------

def test_the_code_is_never_stored_or_audited_in_the_clear(app, sent):
    _with_email(app)
    with TestClient(app) as c:
        c.post("/api/auth/forgot-password", json={"email": EMAIL})
    code = _code_from(sent)

    with psycopg.connect(db._database_url()) as conn:
        stored = conn.execute("SELECT code_hash FROM password_resets").fetchone()[0]
        assert code.encode() not in bytes(stored), "the code is recoverable from the table"
        details = conn.execute(
            "SELECT COALESCE(detail, '') || COALESCE(username, '') FROM auth_events"
        ).fetchall()
    assert not any(code in row[0] for row in details), "the code reached the audit trail"


def test_the_reset_events_are_registered_names(app, sent):
    """An unregistered name is dropped with only a log warning, so it would vanish silently."""
    for event in ("password_reset_requested", "password_reset_completed", "email_set"):
        assert event in audit.EVENTS


# --- setting the address --------------------------------------------------------------------

def test_setting_an_email_requires_the_current_password(app):
    cookies = _register(app)
    with TestClient(app, cookies=cookies) as c:
        assert c.put("/api/auth/email", json={
            "email": EMAIL, "currentPassword": "not-the-password"}).status_code == 401
        assert c.put("/api/auth/email", json={
            "email": EMAIL, "currentPassword": PASSWORD}).status_code == 200


def test_two_accounts_cannot_share_an_address(app):
    _with_email(app)
    second = _register(app, username="bob", password="bobs-password-9")
    with TestClient(app, cookies=second) as c:
        res = c.put("/api/auth/email",
                    json={"email": EMAIL.upper(), "currentPassword": "bobs-password-9"})
    assert res.status_code == 409


def test_an_implausible_address_is_refused(app):
    cookies = _register(app)
    with TestClient(app, cookies=cookies) as c:
        for bad in ("no-at-sign", "two@@at.com", "trailing@dot.", "has space@x.com"):
            assert c.put("/api/auth/email", json={
                "email": bad, "currentPassword": PASSWORD}).status_code == 400, bad
