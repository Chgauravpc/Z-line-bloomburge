"""The migration ladder on zlcg.db.

`ferc.db` and `rag.db` have had versioned migrations for a long time; the one database that
cannot be rebuilt did not. It was a single `CREATE TABLE IF NOT EXISTS` block, which can create a
table and can do nothing else -- so the first time a column needed adding to a deployed database
there would have been no way to add it.

The test that matters most here is adoption. Every zlcg.db in existence is at `user_version` 0
with all five tables already in it, so the ladder has to absorb that case without dropping,
re-creating or erroring. Everything else is a detail by comparison: this database holds password
hashes and Olm identity keys, and there is no upstream to re-fetch from.
"""

import sqlite3

import pytest

from server import db


def _version(path):
    with sqlite3.connect(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def _tables(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}


def test_a_fresh_database_lands_on_the_latest_version(tmp_path):
    path = tmp_path / "fresh.db"
    assert db.init_db(path) == len(db.MIGRATIONS)
    assert {"users", "sessions", "identity_keys", "one_time_keys", "messages"} <= _tables(path)


def test_an_existing_unversioned_database_adopts_the_ladder_without_losing_data(tmp_path):
    """The adoption case, and the only one with real data at stake.

    A deployed zlcg.db is at version 0 with the tables already present, because it was built by
    the old `CREATE TABLE IF NOT EXISTS` block. Applying migration 1 to it must be a no-op that
    stamps the version -- not a re-create, and not a failure. If this test ever goes red, the
    upgrade path for every existing account is broken.
    """
    path = tmp_path / "legacy.db"
    # Build it exactly the way the pre-ladder code did: the same DDL, no version stamp.
    with sqlite3.connect(path) as conn:
        conn.executescript(db.MIGRATIONS[0])
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.commit()
    assert _version(path) == 0, "the fixture must start unversioned or it proves nothing"

    assert db.init_db(path) == len(db.MIGRATIONS)

    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT username, password_hash FROM users").fetchall()
    assert rows == [("ada", b"hash")], "the account did not survive adoption"


def test_migrating_twice_changes_nothing(tmp_path):
    """Startup runs this every time, so it has to be safe to run against an up-to-date file."""
    path = tmp_path / "twice.db"
    db.init_db(path)
    first = _tables(path)
    assert db.init_db(path) == len(db.MIGRATIONS)
    assert _tables(path) == first


def test_a_database_from_a_newer_build_is_refused(tmp_path):
    """A rollback must not write through a schema it does not understand.

    On a rebuildable cache this would be tidiness. Here it is the guard that matters: there is no
    re-fetch, so a newer database quietly written to by an older build is unrecoverable.
    """
    path = tmp_path / "future.db"
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 5}")
    with pytest.raises(RuntimeError) as exc:
        db.init_db(path)
    assert "refusing to run against a newer schema" in str(exc.value)


def test_init_db_still_reads_the_module_path_when_called_bare(tmp_path, monkeypatch):
    """`main.lifespan` and the auth tests both call `init_db()` with no argument."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "bare.db")
    assert db.init_db() == len(db.MIGRATIONS)
    assert (tmp_path / "bare.db").exists()


def test_wal_is_enabled_after_init(tmp_path):
    """After A1 every request reads `sessions`; WAL is what keeps that read from blocking
    behind the housekeeping loop's writes."""
    path = tmp_path / "wal.db"
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"


def test_migration_three_adds_the_authorization_columns(tmp_path):
    path = tmp_path / "fresh3.db"
    assert db.init_db(path) == len(db.MIGRATIONS)
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        assert {"app_role", "is_active"} <= cols
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
        assert {"ip", "user_agent", "last_seen_at"} <= cols
    assert {"auth_events", "invite_codes", "usage_counters"} <= _tables(path)


def test_a_version_two_database_adopts_migration_three_without_losing_data(tmp_path):
    path = tmp_path / "v2.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(db.MIGRATIONS[0])
        conn.executescript(db.MIGRATIONS[1])
        conn.execute("PRAGMA user_version = 2")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.execute(
            """INSERT INTO sessions (token, user_id, created_at, expires_at)
               VALUES (?,?,?,?)""",
            ("tok1", 1, "2026-01-01T00:00:00Z", "2099-01-01T00:00:00Z"))
        conn.commit()
    assert _version(path) == 2

    assert db.init_db(path) == len(db.MIGRATIONS)

    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        user = conn.execute(
            "SELECT username, app_role, is_active FROM users WHERE username='ada'").fetchone()
        assert user["username"] == "ada"
        assert user["app_role"] == "user"
        assert user["is_active"] == 1
        session = conn.execute(
            "SELECT created_at, last_seen_at FROM sessions WHERE token='tok1'").fetchone()
        assert session["last_seen_at"] == session["created_at"]


def test_migration_five_adds_identity_key_history(tmp_path):
    path = tmp_path / "fresh5.db"
    assert db.init_db(path) == len(db.MIGRATIONS)
    assert "identity_key_history" in _tables(path)
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(identity_key_history)")}
    assert {"user_id", "old_curve25519_key", "old_ed25519_key",
            "new_curve25519_key", "new_ed25519_key", "rotated_at"} <= cols


def test_a_version_four_database_adopts_migration_five_without_losing_data(tmp_path):
    path = tmp_path / "v4.db"
    with sqlite3.connect(path) as conn:
        for ddl in db.MIGRATIONS[:4]:
            conn.executescript(ddl)
        conn.execute("PRAGMA user_version = 4")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.execute(
            """INSERT INTO identity_keys (user_id, curve25519_key, ed25519_key, updated_at)
               VALUES (1, 'curve-1', 'ed-1', '2026-01-01T00:00:00Z')""")
        conn.commit()
    assert _version(path) == 4

    assert db.init_db(path) == len(db.MIGRATIONS)

    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        identity = conn.execute(
            "SELECT curve25519_key FROM identity_keys WHERE user_id = 1").fetchone()
        assert identity["curve25519_key"] == "curve-1"
    assert "identity_key_history" in _tables(path)


def test_migration_one_is_the_baseline_and_stays_that_way():
    """Append, never edit. A shipped migration cannot be changed -- a database that already ran
    it will not run it again, so an edit reaches new installs only and the two silently diverge.

    Pinned by content rather than by comment: migration 1 must still create the five tables the
    deployed databases have, so nobody can 'tidy' it into something a live file never ran.
    """
    baseline = db.MIGRATIONS[0]
    for table in ("users", "sessions", "identity_keys", "one_time_keys", "messages"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in baseline
    # IF NOT EXISTS is what makes adoption a no-op rather than an error.
    assert "CREATE TABLE users" not in baseline
