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


# --- the bootstrap-admin race (security review, 2026-08-01) -----------------------------
#
# is_empty was read via a bare SELECT -- SQLite takes no lock for that -- and bcrypt hashing
# (100-300ms) then ran between that read and the INSERT with no lock held at all. Two
# concurrent registrations on an empty database could both read is_empty=True before either
# had written a row, and both land as admin. register() now opens the transaction with
# BEGIN IMMEDIATE before the emptiness check, so the second caller blocks on the write lock
# until the first commits and sees the row it just inserted.

import threading

from fastapi import Response


class _FakeRequest:
    def __init__(self):
        self.client = type("C", (), {"host": "127.0.0.1"})()
        self.headers = {}


def test_concurrent_registrations_on_an_empty_database_cannot_both_become_admin(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "race.db")
    db.init_db()
    # 'open' so BOTH concurrent registrations succeed regardless of who wins the race -- an
    # invite-gated loser failing with 400 would be correct behaviour, not proof the race is
    # fixed. The property under test is "of however many succeed, at most one is admin."
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")

    # Widen the race window deterministically rather than trusting bcrypt's own timing (and
    # make both threads actually overlap, via the barrier) -- this only tests whether the
    # DATABASE section is serialized, which is what the fix actually guarantees.
    real_hash = auth_router.hash_password
    barrier = threading.Barrier(2)

    def slow_hash(password):
        barrier.wait(timeout=5)
        return real_hash(password)

    monkeypatch.setattr(auth_router, "hash_password", slow_hash)

    outcomes = {}

    def do_register(name):
        try:
            outcomes[name] = auth_router.register(
                auth_router.Credentials(username=name, password="correct-horse-1"),
                _FakeRequest(), Response(),
            )
        except Exception as exc:  # noqa: BLE001 -- captured for the assertion below, not raised
            outcomes[name] = exc

    threads = [threading.Thread(target=do_register, args=(name,))
               for name in ("racer_a", "racer_b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    with db.get_db() as conn:
        admins = conn.execute("SELECT username FROM users WHERE app_role = 'admin'").fetchall()
        total = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]

    assert total == 2, "both registrations must still succeed -- this is about WHO becomes admin"
    assert len(admins) == 1, (
        f"exactly one of the two concurrent registrations may become admin, got "
        f"{[a['username'] for a in admins]}")


# --- invite codes never reach the audit trail (security review, 2026-08-01) --------------

def test_register_opens_its_transaction_with_begin_immediate():
    """Pinned by source shape, the way test_neither_ask_endpoint_uses_the_strict_dependency
    pins a property that a timing-based test cannot reliably reproduce. The behavioural test
    above exercises the real code path; this one exercises the exact mechanism it depends
    on, deterministically: see the next test for proof BEGIN IMMEDIATE actually blocks a
    second connection."""
    import inspect
    src = inspect.getsource(auth_router.register)
    assert 'db.execute("BEGIN IMMEDIATE")' in src
    # And it must come before the emptiness check, or it protects nothing.
    assert src.index('"BEGIN IMMEDIATE"') < src.index("SELECT COUNT(*)")


def test_begin_immediate_blocks_a_second_connection_until_the_first_releases(tmp_path, monkeypatch):
    """The primitive the fix relies on, isolated from register()'s own logic: a connection
    that has taken the write lock via BEGIN IMMEDIATE must make a SECOND connection's own
    BEGIN IMMEDIATE wait (and time out, at a short busy_timeout) rather than silently
    proceeding to read the pre-lock state."""
    import sqlite3

    path = tmp_path / "lock.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()

    holder = sqlite3.connect(path)
    holder.execute("PRAGMA busy_timeout = 200")
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("SELECT COUNT(*) FROM users")  # the write lock is held from here

    blocked = sqlite3.connect(path)
    blocked.execute("PRAGMA busy_timeout = 200")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            blocked.execute("BEGIN IMMEDIATE")
    finally:
        holder.rollback()
        holder.close()

    # Once the holder releases, a fresh attempt succeeds immediately.
    blocked.execute("BEGIN IMMEDIATE")
    blocked.rollback()
    blocked.close()


def test_the_invite_code_itself_never_appears_in_the_audit_trail(seeded, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    code = _mint_code(uses=1)
    res = seeded.post("/api/auth/register",
                      json={"username": "auditcheck", "password": "correct-horse-1", "inviteCode": code})
    assert res.status_code == 200

    with db.get_db() as conn:
        rows = conn.execute("SELECT event, detail FROM auth_events").fetchall()
    assert any(r["event"] == "invite_used" for r in rows), "the event itself must still be recorded"
    assert all(code not in (r["detail"] or "") for r in rows), (
        "a still-valid invite code must never be written into auth_events.detail")
