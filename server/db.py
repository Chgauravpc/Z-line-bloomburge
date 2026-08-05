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

from server import config

log = logging.getLogger("zlcg.db")

DB_PATH = config.data_dir(Path(__file__).resolve().parent.parent) / "zlcg.db"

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
_PROFILES = """
-- Who the terminal is being shaped for. One row per user, every column optional: a user who
-- tells us nothing is a supported state, not an incomplete one, and gets the default terminal.
--
-- Plain CREATE TABLE, deliberately, where migration 1 uses IF NOT EXISTS. That was written to
-- absorb databases which already had the tables; this table has never existed anywhere, so if
-- it is somehow already present something is wrong and erroring is the honest response.
--
-- `industries` is a JSON array in a TEXT column because SQLite has no array type. It is
-- validated against the GICS sectors derived from the universe on the way in
-- (server/profile.py), and read defensively on the way out -- a value that is somehow not a
-- list is treated as absent rather than trusted.
CREATE TABLE user_profiles (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    role       TEXT,
    intent     TEXT,
    industries TEXT,
    updated_at TEXT NOT NULL
);
"""

# One-time keys were published and claimed with no signature (tracker D3): the server fetched
# a claimant's ed25519 identity key and never used it for anything, so a compromised or
# malicious server could hand out a one-time key it fabricated itself and MITM the very first
# message of a conversation. `signature` holds an ed25519 signature, made by the publishing
# client over `f"{keyId}:{publicKey}"` with its own identity key, that the *claiming* client
# verifies before trusting the key (server/routers/keys.py, zentinel-ai's messenger.ts). A
# default of '' rather than NULL keeps the column NOT NULL -- rows published before this
# migration simply fail verification on the client (fail closed) rather than the migration
# needing to backfill a signature nobody can retroactively produce.
_OTK_SIGNATURES = """
ALTER TABLE one_time_keys ADD COLUMN signature TEXT NOT NULL DEFAULT '';
"""

# Append only. Migration N moves the schema from user_version N-1 to N. Independent of
# _OTK_SIGNATURES above -- neither touches a table or column the other does -- so the two
# merge as sibling migrations (3 and 4) rather than one absorbing the other.
_AUTH_HARDENING = """
-- Authorization, session forensics, an audit trail, registration control and counters.
--
-- Plain ALTER/CREATE, following _PROFILES rather than _BASELINE: _BASELINE uses
-- IF NOT EXISTS because it had to absorb databases that already had the tables. None of
-- what follows has ever existed anywhere, so if it is somehow already present something is
-- wrong and erroring is the honest response.

-- `app_role`, deliberately NOT `role`. `user_profiles.role` already exists and means a
-- personalisation persona ("analyst", "trader") that selects prompt text -- it is not and
-- must never become an authorization decision. Two columns named `role` in one database,
-- one load-bearing for security and one not, is a confusion waiting to be exploited.
-- Values: 'user' | 'admin'. Everyone existing becomes 'user' via the DEFAULT, which means
-- no admin exists after this migration -- see server/admin_cli.py.
ALTER TABLE users ADD COLUMN app_role TEXT NOT NULL DEFAULT 'user';

-- Deactivation without deletion (A8's half that needs no email). Enforced in
-- auth.user_for_token and auth router login(), so flipping this to 0 both refuses new
-- logins and kills live sessions on their next request.
ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;

-- Session forensics (A9). Nullable: rows created before this migration have no IP or
-- user-agent and inventing one would be worse than an honest NULL.
ALTER TABLE sessions ADD COLUMN ip TEXT;
ALTER TABLE sessions ADD COLUMN user_agent TEXT;
ALTER TABLE sessions ADD COLUMN last_seen_at TEXT;

-- Carry existing rows over: a session that has never been touched is treated as last seen
-- when it was created, which is the only defensible reading and keeps the idle-timeout
-- check from firing on every pre-migration session at once.
UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL;

-- delete_sessions_for_user and sweep_expired_sessions both scan on these.
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

-- The audit trail (A10). Append-only in practice; pruned by age, never updated.
--
-- `username` is stored alongside `user_id` on purpose: a failed login against a username
-- that does not exist has no user_id, and that is exactly the event worth counting. It is
-- also what survives if the user row is ever deleted.
--
-- What must NEVER be written here: passwords, password hashes, session tokens, invite
-- codes, and message ciphertext. A message event records sender, recipient and message id
-- and stops there -- the server cannot read the ciphertext and an audit log is not the
-- place to start keeping a copy of it.
CREATE TABLE auth_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    event      TEXT NOT NULL,
    user_id    INTEGER REFERENCES users(id),
    username   TEXT,
    ip         TEXT,
    user_agent TEXT,
    detail     TEXT
);
CREATE INDEX idx_auth_events_at ON auth_events(at);
CREATE INDEX idx_auth_events_user_at ON auth_events(user_id, at);
CREATE INDEX idx_auth_events_username_at ON auth_events(username, at);

-- Closed registration (A5). A code is a row: it can expire, it can be multi-use, and it
-- carries a note so the person who minted it remembers who it was for.
CREATE TABLE invite_codes (
    code       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    expires_at TEXT,
    max_uses   INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    note       TEXT
);

-- One table for two jobs: rate-limit windows (A6) and the per-user daily LLM budget (A2).
-- Both are "count events against a key inside a window", so they get one implementation
-- (server/ratelimit.py) rather than two that can drift.
--
-- SQLite rather than a process dict, for the reason cache.py's TTLCache warns about: the
-- key set here is user- and IP-derived, so an in-process dict is unbounded by construction.
-- It is also why a restart must not clear a lockout. Bounded by ratelimit.prune(), which
-- the housekeeping loop calls -- a table that only grows is the same bug one layer down.
CREATE TABLE usage_counters (
    bucket        TEXT PRIMARY KEY,
    window_start  TEXT NOT NULL,
    count         INTEGER NOT NULL,
    blocked_until TEXT,
    updated_at    TEXT NOT NULL
);
CREATE INDEX idx_usage_counters_updated ON usage_counters(updated_at);
"""

# Append only. Migration N moves the schema from user_version N-1 to N. Independent of
# _AUTH_HARDENING above -- neither touches a table or column the other does -- so the two
# merge as sibling migrations (4 and 5) rather than one absorbing the other.
_IDENTITY_KEY_HISTORY = """
-- publish_keys used to accept a silent overwrite of a user's identity key on every call
-- (tracker D3): first-write-wins now refuses that and routes an intentional change through
-- POST /api/keys/rotate-identity instead, which records the old and new key here before
-- swapping it in identity_keys -- a key change becomes a recorded event rather than an
-- invisible in-place update.
CREATE TABLE identity_key_history (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL REFERENCES users(id),
    old_curve25519_key TEXT NOT NULL,
    old_ed25519_key    TEXT NOT NULL,
    new_curve25519_key TEXT NOT NULL,
    new_ed25519_key    TEXT NOT NULL,
    rotated_at         TEXT NOT NULL
);
CREATE INDEX idx_identity_key_history_user ON identity_key_history(user_id, rotated_at);
"""

MIGRATIONS = [
    _BASELINE,
    _PROFILES,
    _OTK_SIGNATURES,
    _AUTH_HARDENING,
    _IDENTITY_KEY_HISTORY,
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

        # WAL is persistent in the database file, so setting it once here is enough --
        # every later connection (get_db) inherits it. After A1, every request reads
        # `sessions`, and the housekeeping loop plus session touches plus rate-limit/audit
        # writes now contend with those reads. Without WAL a writer blocks every reader.
        conn.execute("PRAGMA journal_mode = WAL")

        return conn.execute("PRAGMA user_version").fetchone()[0]


@contextlib.contextmanager
def get_db(db_path: Path | str | None = None):
    """O4/B2. `db_path` mirrors `init_db`'s own override param and the analogous
    `get_ferc_db`/`get_eia_db`/`get_puc_db`/`get_rag_db` -- this function used to be the one
    outlier that always opened the module constant `DB_PATH` regardless of any override, which
    every caller here still gets by omitting the argument."""
    conn = sqlite3.connect(Path(db_path) if db_path else DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Per-connection, so it must be set here rather than only in init_db: without it, a
    # contended write raises "database is locked" instead of waiting a bounded time for the
    # writer holding the lock (see the WAL comment above for why contention now exists).
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
