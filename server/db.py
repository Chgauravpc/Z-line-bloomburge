"""The user database: accounts, sessions and E2EE key material.

**This is the one file here that cannot be rebuilt.** `ferc.db` and `rag.db` are caches with an
upstream to re-fetch from; `zlcg.db` holds password hashes and Olm identity keys, and losing it
loses every account. That is why it is a separate database (ARCHITECTURE.md section 6, separation
by durability class) and why the migration discipline below is stricter than it looks worth for
five tables.

Migrations are a `PRAGMA user_version` ladder, mirroring `ferc_store`. Migration N moves the
schema from version N-1 to N, and **migrations are append-only -- never edit one that has
shipped**, because a database that already ran it will not run it again.
"""

import contextlib
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("zlcg.db")

DB_PATH = Path(__file__).resolve().parent.parent / "zlcg.db"

# Migration 1 is the schema as it stood before there was a ladder, kept verbatim and still
# written with IF NOT EXISTS. That is what lets an EXISTING database adopt the ladder: every
# deployed zlcg.db is at user_version 0 with all five tables already in it, so applying this
# is a no-op that stamps it to 1 rather than an error or a re-create. A fresh database gets
# the same tables from the same statements. Both paths end at version 1 with one schema.
_BASELINE = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS identity_keys (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    curve25519_key TEXT NOT NULL,
    ed25519_key TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS one_time_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    key_id TEXT NOT NULL,
    public_key TEXT NOT NULL,
    claimed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, key_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    msg_type INTEGER NOT NULL,
    ciphertext TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient_id);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_id);
CREATE INDEX IF NOT EXISTS idx_otk_user_unclaimed ON one_time_keys(user_id, claimed);
"""


# Append only. Migration N moves the schema from user_version N-1 to N.
MIGRATIONS = [
    _BASELINE,
]


def init_db(db_path: Path | str | None = None) -> int:
    """Create or migrate zlcg.db. Returns the resulting user_version.

    Refuses to run against a database newer than this build understands, the same way
    `ferc_store.init_ferc_db` does. On a cache that would merely be tidy; here it is the point.
    A rollback to an older build silently writing through a schema it does not know is how
    irreplaceable data gets corrupted, and there is no re-fetch to recover with.
    """
    path = Path(db_path) if db_path else DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"zlcg.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )

        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()
            log.info("zlcg.db migrated to user_version %d", i)

        return conn.execute("PRAGMA user_version").fetchone()[0]


@contextlib.contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
