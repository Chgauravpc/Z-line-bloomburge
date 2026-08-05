"""server/audit.py: the auth_events trail (A10). record() must never raise -- an audit log
that can 500 the thing it audits is a denial-of-service on yourself."""

import pytest

from server import audit, db


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    db.init_db()
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO users (id, username, password_hash, created_at) VALUES (1,'ada','\\x00','t')")
        conn.execute(
            "INSERT INTO users (id, username, password_hash, created_at) VALUES (2,'bob','\\x00','t')")


def test_record_writes_a_row():
    audit.record("login_ok", user_id=1, username="ada", ip="1.2.3.4", detail="ok")
    rows = audit.recent()
    assert len(rows) == 1
    assert rows[0]["event"] == "login_ok"
    assert rows[0]["username"] == "ada"


def test_recent_filters_by_event_and_user_and_orders_newest_first():
    audit.record("login_ok", user_id=1, username="ada")
    audit.record("login_fail", user_id=2, username="bob")
    audit.record("login_ok", user_id=2, username="bob")

    by_event = audit.recent(event="login_ok")
    assert {r["username"] for r in by_event} == {"ada", "bob"}

    by_user = audit.recent(user_id=2)
    assert len(by_user) == 2
    assert all(r["user_id"] == 2 for r in by_user)

    all_rows = audit.recent()
    assert all_rows[0]["event"] == "login_ok" and all_rows[0]["username"] == "bob"


def test_record_against_an_unreachable_database_logs_and_returns_rather_than_raising(monkeypatch):
    # Postgres's equivalent of the old "unwritable SQLite path" case: a connection that can
    # never succeed. Port 1 is reserved and nothing listens there.
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:1/nope")
    # No exception -- the doctrine is "never raises", not "raises a caught exception".
    audit.record("login_ok", username="whoever")


def test_prune_deletes_by_age():
    audit.record("login_ok", username="ada")
    with db.get_db() as conn:
        conn.execute("UPDATE auth_events SET at = '2000-01-01T00:00:00+00:00'")
    removed = audit.prune(older_than_days=90)
    assert removed == 1
    assert audit.recent() == []
