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
        # Joined through users rather than `WHERE user_id = 1`: migration 9 (AUTH5) re-keys
        # user_id to a UUID, so the integer literal this used to compare against no longer
        # exists by the time init_db has run to head.
        identity = conn.execute(
            "SELECT k.curve25519_key FROM identity_keys k JOIN users u ON u.id = k.user_id "
            "WHERE u.username = 'ada'").fetchone()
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


# --- AUTH5: migration 9, the integer -> UUID re-key --------------------------------------
#
# The highest-risk migration in this ladder: it drops and rebuilds the primary key of the one
# table everything else references. The test that matters is not "did it run" but "did every
# relationship survive it" -- a re-key that silently orphaned a message or a position would
# leave a schema that looks perfect and data that is wrong.

_USER_FK_COLUMNS = [
    ("sessions", "user_id"),
    ("identity_keys", "user_id"),
    ("one_time_keys", "user_id"),
    ("messages", "sender_id"),
    ("messages", "recipient_id"),
    ("user_profiles", "user_id"),
    ("auth_events", "user_id"),
    ("invite_codes", "created_by"),
    ("identity_key_history", "user_id"),
    ("watchlist_items", "user_id"),
    ("positions", "user_id"),
    ("demo_orders", "user_id"),
    # U4, migration 10. Added after the AUTH5 re-key, so it is UUID-keyed from birth rather
    # than converted -- but it belongs in this list all the same: the point of the list is
    # that EVERY table referencing users is accounted for, not just the ones 9 touched.
    ("password_resets", "user_id"),
]


def test_no_application_table_keys_on_an_integer_user_id(zlcg_db):
    """AUTH5's own verification criterion, asserted directly against the live schema."""
    db.init_db(zlcg_db)
    with psycopg.connect(zlcg_db) as conn:
        users_id = conn.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'users' AND column_name = 'id'").fetchone()
        assert users_id[0] == "uuid", "users.id is still not a uuid"

        for table, column in _USER_FK_COLUMNS:
            row = conn.execute(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = %s", (table, column)).fetchone()
            assert row is not None, f"{table}.{column} is missing entirely"
            assert row[0] == "uuid", f"{table}.{column} is {row[0]}, not uuid"


def test_every_user_foreign_key_still_points_at_users_after_the_rekey(zlcg_db):
    """Dropping a column takes its foreign key with it. This is what proves migration 9's
    re-adds actually restored all twelve of them, rather than leaving a UUID column with no
    referential integrity behind it -- which would look identical in a column-type check."""
    db.init_db(zlcg_db)
    with psycopg.connect(zlcg_db) as conn:
        rows = conn.execute("""
            SELECT tc.table_name, kcu.column_name
              FROM information_schema.table_constraints tc
              JOIN information_schema.key_column_usage kcu
                ON kcu.constraint_name = tc.constraint_name
              JOIN information_schema.constraint_column_usage ccu
                ON ccu.constraint_name = tc.constraint_name
             WHERE tc.constraint_type = 'FOREIGN KEY' AND ccu.table_name = 'users'
        """).fetchall()
    assert set(rows) == set(_USER_FK_COLUMNS)


def test_a_version_eight_database_adopts_migration_nine_without_losing_relationships(zlcg_db):
    """Data-preserving, not drop-and-recreate. Two users with a message between them, a
    profile, a watchlist row and an audit event -- every one of those relationships must still
    resolve to the same username after the re-key, or rows were silently reassigned."""
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        for ddl in db.MIGRATIONS[:8]:
            conn.execute(ddl)
        conn.execute(
            "CREATE TABLE schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (8)")
        ada = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES "
            "('ada', %s, 't') RETURNING id", (b"h",)).fetchone()[0]
        bob = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES "
            "('bob', %s, 't') RETURNING id", (b"h",)).fetchone()[0]
        assert isinstance(ada, int) and isinstance(bob, int), "precondition: integer ids at v8"
        conn.execute(
            "INSERT INTO messages (sender_id, recipient_id, msg_type, ciphertext, created_at) "
            "VALUES (%s, %s, 0, 'ct-ada-to-bob', 't')", (ada, bob))
        conn.execute(
            "INSERT INTO user_profiles (user_id, role, updated_at) VALUES (%s, 'analyst', 't')",
            (ada,))
        conn.execute(
            "INSERT INTO watchlist_items (user_id, symbol, added_at) VALUES (%s, 'AAPL', 't')",
            (bob,))
        conn.execute(
            "INSERT INTO auth_events (at, event, user_id, username) "
            "VALUES ('t', 'login_ok', %s, 'ada')", (ada,))
    assert _version(zlcg_db) == 8

    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)

    with psycopg.connect(zlcg_db) as conn:
        # The message still runs from ada to bob specifically -- not merely "two uuids".
        msg = conn.execute("""
            SELECT s.username, r.username, m.ciphertext FROM messages m
              JOIN users s ON s.id = m.sender_id
              JOIN users r ON r.id = m.recipient_id""").fetchone()
        assert msg == ("ada", "bob", "ct-ada-to-bob")

        profile = conn.execute(
            "SELECT u.username, p.role FROM user_profiles p JOIN users u ON u.id = p.user_id"
        ).fetchone()
        assert profile == ("ada", "analyst")

        watch = conn.execute(
            "SELECT u.username, w.symbol FROM watchlist_items w JOIN users u ON u.id = w.user_id"
        ).fetchone()
        assert watch == ("bob", "AAPL")

        event = conn.execute(
            "SELECT u.username FROM auth_events e JOIN users u ON u.id = e.user_id"
        ).fetchone()
        assert event == ("ada",)

        # Two users in, two distinct UUIDs out -- a backfill bug that gave every row the same
        # uuid would still satisfy every join above.
        ids = [r[0] for r in conn.execute("SELECT id FROM users").fetchall()]
        assert len(set(ids)) == 2


def test_registration_still_works_without_supplying_an_id(zlcg_db):
    """`INSERT INTO users (username, ...)` with no id is exactly what routers/auth.py's
    register does. The DEFAULT gen_random_uuid() is what keeps that call site untouched until
    a Supabase sign-in flow writes the verified `sub` explicitly instead."""
    db.init_db(zlcg_db)
    from uuid import UUID
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        new_id = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES "
            "('ada', %s, 't') RETURNING id", (b"h",)).fetchone()[0]
    assert isinstance(new_id, UUID)


def test_a_version_nine_database_adopts_migration_ten_without_losing_accounts(zlcg_db):
    """U4, migration 10. Adds a nullable column to the one table that must never lose a row.

    The account is created BEFORE the migration and must come out the other side with its
    username, hash and role intact and `email` NULL -- an existing user is someone who never
    supplied an address, and the reset flow has to treat that as "no self-service recovery",
    not as an empty string that could later collide on the unique index.
    """
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        for ddl in db.MIGRATIONS[:9]:
            conn.execute(ddl)
        conn.execute(
            "CREATE TABLE schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (9)")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at, app_role) VALUES "
            "('ada', %s, 't', 'admin')", (b"hash-ada",))
    assert _version(zlcg_db) == 9

    assert db.init_db(zlcg_db) == len(db.MIGRATIONS)

    with psycopg.connect(zlcg_db) as conn:
        row = conn.execute(
            "SELECT username, password_hash, app_role, email FROM users").fetchone()
        assert row == ("ada", b"hash-ada", "admin", None)


def test_two_accounts_may_both_have_no_email_but_not_the_same_one(zlcg_db):
    """The unique index is partial and case-folded, and both halves are load-bearing.

    Partial: every pre-existing account has NULL, so a plain UNIQUE that treated NULLs as
    equal would make the migration unappliable. Case-folded: `A@b.com` and `a@b.com` are one
    mailbox, so allowing both would let two accounts recover each other.
    """
    db.init_db(zlcg_db)
    with psycopg.connect(zlcg_db, autocommit=True) as conn:
        conn.execute("INSERT INTO users (username, password_hash, created_at) "
                     "VALUES ('nobody1', %s, 't')", (b"h",))
        conn.execute("INSERT INTO users (username, password_hash, created_at) "
                     "VALUES ('nobody2', %s, 't')", (b"h",))
        assert conn.execute("SELECT count(*) FROM users WHERE email IS NULL").fetchone()[0] == 2

        conn.execute("INSERT INTO users (username, password_hash, created_at, email) "
                     "VALUES ('ada', %s, 't', 'ada@example.com')", (b"h",))
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("INSERT INTO users (username, password_hash, created_at, email) "
                         "VALUES ('mallory', %s, 't', 'ADA@Example.COM')", (b"h",))
