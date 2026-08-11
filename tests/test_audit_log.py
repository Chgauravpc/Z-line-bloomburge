"""server/audit.py: the auth_events trail (A10). record() must never raise -- an audit log
that can 500 the thing it audits is a denial-of-service on yourself."""

import pytest

from server import audit, db


# AUTH5: users.id is a UUID now, so these ids are read back from the inserts rather than
# written as literals -- a test that hardcoded 1 and 2 was pinning the old integer key.
@pytest.fixture(autouse=True)
def ids(zlcg_db):
    db.init_db()
    out = {}
    with db.get_db() as conn:
        for name in ("ada", "bob"):
            row = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) "
                "VALUES (%s, %s, 't') RETURNING id", (name, b"\x00")).fetchone()
            out[name] = row["id"]
    return out


def test_record_writes_a_row(ids):
    audit.record("login_ok", user_id=ids["ada"], username="ada", ip="1.2.3.4", detail="ok")
    rows = audit.recent()
    assert len(rows) == 1
    assert rows[0]["event"] == "login_ok"
    assert rows[0]["username"] == "ada"


def test_recent_filters_by_event_and_user_and_orders_newest_first(ids):
    audit.record("login_ok", user_id=ids["ada"], username="ada")
    audit.record("login_fail", user_id=ids["bob"], username="bob")
    audit.record("login_ok", user_id=ids["bob"], username="bob")

    by_event = audit.recent(event="login_ok")
    assert {r["username"] for r in by_event} == {"ada", "bob"}

    by_user = audit.recent(user_id=ids["bob"])
    assert len(by_user) == 2
    assert all(r["user_id"] == ids["bob"] for r in by_user)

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
