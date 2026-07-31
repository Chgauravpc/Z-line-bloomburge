"""A5: registration control. ZLCG_REGISTRATION_MODE gates who can create an account, and
the virgin-database bootstrap rule is the one door that needs no code/mode at all -- it can
only ever fire once per database, which is the property most worth pinning here.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router

CREDS = {"username": "first_admin", "password": "correct-horse-1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "reg.db")
    db.init_db()
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app)


@pytest.fixture
def seeded(client):
    """A non-empty database: the first registration (the bootstrap admin) is already done,
    so every test using this fixture exercises the ordinary registration path, not the
    virgin-database one."""
    client.post("/api/auth/register", json=CREDS)
    client.cookies.clear()
    return client


def _mint_code(uses=1, days=None, note=None):
    code = "test-invite-code"
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=days)).isoformat() if days else None
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO invite_codes (code, created_at, expires_at, max_uses, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (code, now.isoformat(), expires, uses, note),
        )
    return code


def test_invite_mode_without_a_code_is_refused(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    res = seeded.post("/api/auth/register", json={"username": "nocode", "password": "correct-horse-1"})
    assert res.status_code == 400


def test_invite_mode_with_a_valid_code_succeeds_and_increments_used_count(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    code = _mint_code(uses=2)
    res = seeded.post("/api/auth/register",
                      json={"username": "withcode", "password": "correct-horse-1", "inviteCode": code})
    assert res.status_code == 200
    with db.get_db() as conn:
        row = conn.execute("SELECT used_count FROM invite_codes WHERE code = ?", (code,)).fetchone()
    assert row["used_count"] == 1


def test_a_single_use_code_cannot_be_used_twice(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    code = _mint_code(uses=1)
    seeded.post("/api/auth/register",
               json={"username": "once", "password": "correct-horse-1", "inviteCode": code})
    seeded.cookies.clear()
    res = seeded.post("/api/auth/register",
                      json={"username": "twice", "password": "correct-horse-1", "inviteCode": code})
    assert res.status_code == 400


def test_an_expired_code_is_refused(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    code = _mint_code(uses=5, days=-1)  # expired yesterday
    res = seeded.post("/api/auth/register",
                      json={"username": "expired", "password": "correct-horse-1", "inviteCode": code})
    assert res.status_code == 400


def test_closed_mode_refuses_even_with_a_valid_code(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "closed")
    code = _mint_code(uses=5)
    res = seeded.post("/api/auth/register",
                      json={"username": "closed_out", "password": "correct-horse-1", "inviteCode": code})
    assert res.status_code == 403


def test_open_mode_needs_no_code(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    res = seeded.post("/api/auth/register",
                      json={"username": "opendoor", "password": "correct-horse-1"})
    assert res.status_code == 200


def test_the_first_ever_registration_succeeds_with_no_code_and_lands_admin(client):
    """The virgin-database rule, exercised directly against config's real default (invite)."""
    assert config.REGISTRATION_MODE == "invite"
    res = client.post("/api/auth/register", json=CREDS)
    assert res.status_code == 200
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT app_role FROM users WHERE username = ?", (CREDS["username"],)).fetchone()
    assert row["app_role"] == "admin"


def test_the_second_registration_is_not_exempt(seeded):
    """Confirms the bootstrap rule really is one-shot: the SEEDED fixture already used it, so
    this registration (no code, default invite mode) must be refused."""
    res = seeded.post("/api/auth/register", json={"username": "second", "password": "correct-horse-1"})
    assert res.status_code == 400
