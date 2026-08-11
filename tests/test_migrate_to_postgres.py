"""server/migrate_to_postgres.py: the one-shot SQLite -> Postgres data migration for a
deployment that ran on the old SQLite zlcg.db before the D1 move.

The legacy schema is built here with raw DDL rather than by importing a historical version of
server/db.py, which no longer exists in this tree -- this file is what future readers should
trust for "what did a pre-migration zlcg.db actually look like."
"""

import sqlite3
from datetime import datetime, timezone

import psycopg
import pytest

from server import db
from server import migrate_to_postgres as migrator

_LEGACY_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash BLOB NOT NULL,
    created_at TEXT NOT NULL,
    app_role TEXT NOT NULL DEFAULT 'user',
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip TEXT, user_agent TEXT, last_seen_at TEXT
);
CREATE TABLE identity_keys (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    curve25519_key TEXT NOT NULL,
    ed25519_key TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE user_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    role TEXT, intent TEXT, industries TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE one_time_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    key_id TEXT NOT NULL, public_key TEXT NOT NULL,
    claimed INTEGER NOT NULL DEFAULT 0, signature TEXT NOT NULL DEFAULT ''
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    msg_type INTEGER NOT NULL, ciphertext TEXT NOT NULL,
    created_at TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0
);
"""


@pytest.fixture
def legacy_sqlite(tmp_path):
    """A pre-migration zlcg.db: the old AUTOINCREMENT/BLOB shape, real rows, two users."""
    path = tmp_path / "legacy_zlcg.db"
    conn = sqlite3.connect(path)
    conn.executescript(_LEGACY_SCHEMA)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO users (username, password_hash, created_at, app_role) VALUES (?,?,?,?)",
        ("alice", b"bcrypt-hash-bytes", now, "admin"))
    conn.execute(
        "INSERT INTO users (username, password_hash, created_at, app_role) VALUES (?,?,?,?)",
        ("bob", b"bcrypt-hash-bytes-2", now, "user"))
    conn.execute(
        """INSERT INTO sessions (token, user_id, created_at, expires_at, ip, user_agent,
                                  last_seen_at) VALUES (?,?,?,?,?,?,?)""",
        ("tok-abc", 1, now, "2099-01-01T00:00:00Z", "1.2.3.4", "test-agent", now))
    conn.execute(
        "INSERT INTO identity_keys (user_id, curve25519_key, ed25519_key, updated_at) "
        "VALUES (?,?,?,?)", (1, "alice-curve", "alice-ed", now))
    conn.execute(
        "INSERT INTO one_time_keys (user_id, key_id, public_key, claimed, signature) "
        "VALUES (?,?,?,?,?)", (1, "k1", "pub1", 0, "sig1"))
    conn.execute(
        "INSERT INTO messages (sender_id, recipient_id, msg_type, ciphertext, created_at) "
        "VALUES (?,?,?,?,?)", (1, 2, 0, "opaque-cipher", now))
    conn.commit()
    conn.close()
    return path


def test_migrates_every_row_and_preserves_relationships(legacy_sqlite, zlcg_db):
    """Was `..._and_preserves_ids`. The integer ids ARE still preserved through the copy --
    that is what `_LAST_INTEGER_KEYED_VERSION` exists for -- but migration 9 (AUTH5) re-keys
    them to UUIDs before this function returns, so what survives end to end is the
    relationships, not the literal id values. Asserted by joining rather than by id."""
    migrator.migrate(str(legacy_sqlite), zlcg_db)

    with psycopg.connect(zlcg_db) as conn:
        users = conn.execute(
            "SELECT username, app_role FROM users ORDER BY username").fetchall()
        assert users == [("alice", "admin"), ("bob", "user")]

        session = conn.execute(
            "SELECT u.username, s.ip FROM sessions s JOIN users u ON u.id = s.user_id"
        ).fetchone()
        assert session == ("alice", "1.2.3.4")

        identity = conn.execute(
            "SELECT k.curve25519_key FROM identity_keys k JOIN users u ON u.id = k.user_id "
            "WHERE u.username = 'alice'").fetchone()
        assert identity == ("alice-curve",)

        message = conn.execute(
            """SELECT s.username, r.username, m.ciphertext FROM messages m
                 JOIN users s ON s.id = m.sender_id
                 JOIN users r ON r.id = m.recipient_id""").fetchone()
        assert message == ("alice", "bob", "opaque-cipher")


def test_the_destination_ends_up_on_the_uuid_schema(legacy_sqlite, zlcg_db):
    """The copy lands on version 8 to keep the integer ids valid, then the ladder finishes.
    A migration that stopped at 8 and left it there would put the destination behind the
    running app's own schema -- the exact drift AUTH7 found on the real production database."""
    from uuid import UUID

    migrator.migrate(str(legacy_sqlite), zlcg_db)

    with psycopg.connect(zlcg_db) as conn:
        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        assert version == len(db.MIGRATIONS)
        ids = [r[0] for r in conn.execute("SELECT id FROM users").fetchall()]
    assert all(isinstance(i, UUID) for i in ids)
    assert len(set(ids)) == 2, "each migrated user must get its own uuid"


def test_a_fresh_registration_after_the_migration_does_not_collide(legacy_sqlite, zlcg_db):
    """Was a test that the integer identity SEQUENCE was advanced past the migrated rows.
    Migration 9 replaces that sequence with `DEFAULT gen_random_uuid()`, so the collision it
    guarded against is now impossible by construction rather than by a setval -- but the
    property worth keeping is the same one: registering after a migration must work and must
    not clash with a migrated row."""
    migrator.migrate(str(legacy_sqlite), zlcg_db)

    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (%s,%s,%s)",
            ("carol", b"new-hash", datetime.now(timezone.utc).isoformat()))
        ids = [r[0] for r in conn.execute("SELECT id FROM users").fetchall()]
    assert len(ids) == 3 and len(set(ids)) == 3


def test_row_count_mismatch_raises_rather_than_reporting_success(legacy_sqlite, zlcg_db, monkeypatch):
    """If a row silently failed to insert, the destination has fewer rows than the source --
    this must be treated as a failed migration, not a quiet undercount."""
    real_copy_table = migrator._copy_table

    def _lying_copy_table(sqlite_conn, pg_cur, table):
        table_name, src, dst = real_copy_table(sqlite_conn, pg_cur, table)
        if table_name == "messages" and src > 0:
            return table_name, src, 0  # simulate a silently-dropped row
        return table_name, src, dst

    monkeypatch.setattr(migrator, "_copy_table", _lying_copy_table)
    with pytest.raises(RuntimeError, match="fewer destination rows"):
        migrator.migrate(str(legacy_sqlite), zlcg_db)


def test_an_empty_source_table_is_skipped_without_error(tmp_path, zlcg_db):
    """A source database from an older migration version legitimately lacks tables this
    build knows about (e.g. no identity_key_history yet) -- must not crash on that."""
    path = tmp_path / "minimal_legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT "
        "NULL, password_hash BLOB NOT NULL, created_at TEXT NOT NULL);")
    conn.commit()
    conn.close()

    migrator.migrate(str(path), zlcg_db)  # must not raise despite every other table missing
    with psycopg.connect(zlcg_db) as pg_conn:
        assert pg_conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
