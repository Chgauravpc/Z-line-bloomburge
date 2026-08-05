"""The migration ladder on zlcg.db.

`ferc.db` and `rag.db` have had versioned migrations for a long time; the one database that
cannot be rebuilt did not, until this ladder (server/db.py) and the move to Postgres/Supabase
landed together. Unlike SQLite's `PRAGMA user_version`, Postgres has no adoption story to
test -- every deployment starts fresh under `schema_migrations`, there is no pre-ladder
`CREATE TABLE IF NOT EXISTS` legacy database to absorb (see server/db.py's own migration-1
comment). What is still worth pinning: each migration adds exactly what it claims, an older
version upgrades without losing data, migrating twice is safe, and a newer schema than this
build knows is refused rather than silently written through.
"""

import psycopg
import pytest

from server import db


def _version(url):
    with psycopg.connect(url) as conn:
        return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def _tables(url):
    with psycopg.connect(url) as conn:
        return {r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def test_a_fresh_database_lands_on_the_latest_version(zlcg_db):
    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)
    assert {"users", "sessions", "identity_keys", "one_time_keys", "messages"} <= _tables(zlcg_db)


def test_migrating_twice_changes_nothing(zlcg_db):
    """Startup runs this every time, so it has to be safe to run against an up-to-date database."""
    db.init_db(zlcg_db)
    first = _tables(zlcg_db)
    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)
    assert _tables(zlcg_db) == first


def test_a_database_from_a_newer_build_is_refused(zlcg_db):
    """A rollback must not write through a schema it does not understand.

    On a rebuildable cache this would be tidiness. Here it is the guard that matters: there is no
    re-fetch, so a newer database quietly written to by an older build is unrecoverable.
    """
    db.init_db(zlcg_db)
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO schema_migrations (version) VALUES (%s)", (len(db.MIGRATIONS) + 5,))
    with pytest.raises(RuntimeError) as exc:
        db.init_db(zlcg_db)
    assert "refusing to run against a newer schema" in str(exc.value)


def test_init_db_reads_the_environment_when_called_bare(zlcg_db, monkeypatch):
    """`main.lifespan` and the auth tests both call `init_db()` with no argument -- it must
    fall back to DATABASE_URL, which the `zlcg_db` fixture already points at this database."""
    assert db.init_db() == len(db.MIGRATIONS)
    assert {"users", "sessions"} <= _tables(zlcg_db)


def test_missing_database_url_raises_a_clear_error(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError) as exc:
        db.init_db()
    assert "DATABASE_URL is not set" in str(exc.value)


def test_migration_four_adds_the_authorization_columns(zlcg_db):
    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)
    with psycopg.connect(zlcg_db) as conn:
        cols = {r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'")}
        assert {"app_role", "is_active"} <= cols
        cols = {r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'sessions'")}
        assert {"ip", "user_agent", "last_seen_at"} <= cols
    assert {"auth_events", "invite_codes", "usage_counters"} <= _tables(zlcg_db)


def test_a_version_three_database_adopts_migration_four_without_losing_data(zlcg_db):
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        for ddl in db.MIGRATIONS[:3]:
            conn.execute(ddl)
        conn.execute(
            "CREATE TABLE schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (3)")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (%s,%s,%s)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.execute(
            """INSERT INTO sessions (token, user_id, created_at, expires_at)
               VALUES (%s,%s,%s,%s)""",
            ("tok1", 1, "2026-01-01T00:00:00Z", "2099-01-01T00:00:00Z"))
    assert _version(zlcg_db) == 3

    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)

    with psycopg.connect(zlcg_db) as conn:
        user = conn.execute(
            "SELECT username, app_role, is_active FROM users WHERE username='ada'").fetchone()
        assert user == ("ada", "user", 1)
        session = conn.execute(
            "SELECT created_at, last_seen_at FROM sessions WHERE token='tok1'").fetchone()
        assert session[1] == session[0]


def test_migration_five_adds_identity_key_history(zlcg_db):
    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)
    assert "identity_key_history" in _tables(zlcg_db)
    with psycopg.connect(zlcg_db) as conn:
        cols = {r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'identity_key_history'")}
    assert {"user_id", "old_curve25519_key", "old_ed25519_key",
            "new_curve25519_key", "new_ed25519_key", "rotated_at"} <= cols


def test_a_version_four_database_adopts_migration_five_without_losing_data(zlcg_db):
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        for ddl in db.MIGRATIONS[:4]:
            conn.execute(ddl)
        conn.execute(
            "CREATE TABLE schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (4)")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (%s,%s,%s)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.execute(
            """INSERT INTO identity_keys (user_id, curve25519_key, ed25519_key, updated_at)
               VALUES (1, 'curve-1', 'ed-1', '2026-01-01T00:00:00Z')""")
    assert _version(zlcg_db) == 4

    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)

    with psycopg.connect(zlcg_db) as conn:
        identity = conn.execute(
            "SELECT curve25519_key FROM identity_keys WHERE user_id = 1").fetchone()
        assert identity[0] == "curve-1"
    assert "identity_key_history" in _tables(zlcg_db)


def test_migration_one_is_the_baseline_and_stays_that_way():
    """Append, never edit. A shipped migration cannot be changed -- a database that already ran
    it will not run it again, so an edit reaches new installs only and the two silently diverge.

    Pinned by content rather than by comment: migration 1 must still create the five tables
    every Postgres-backed deployment gets on first boot.
    """
    baseline = db.MIGRATIONS[0]
    for table in ("users", "sessions", "identity_keys", "one_time_keys", "messages"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in baseline
    assert "CREATE TABLE users" not in baseline
