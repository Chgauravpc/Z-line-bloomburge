"""Persistence for the copilot's RAG layer: cached embeddings of doc sections and SEC filing
chunks, in a dedicated SQLite file (rag.db).

Why its own file rather than a table in ferc.db: this corpus is documentation + SEC text, not
FERC, and ferc.db is gated on FERC_ENABLED. More importantly, embeddings are a derived cache
that must be rebuilt wholesale when the embedding model changes -- a self-contained,
rebuildable file is the clean unit to delete and regenerate. rag.db is gitignored alongside
ferc.db for the same reason: it is reconstructable from the docs and SEC, never authored.

The migration machinery is a deliberate copy of ferc_store's -- numbered append-only
MIGRATIONS driven by PRAGMA user_version, WAL, and matching get/get_readonly context
managers -- so the repo has one persistence idiom, not two. See ferc_store.py for the full
rationale behind each choice.
"""

import contextlib
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("zlcg.rag.store")

RAG_DB_PATH = Path(__file__).resolve().parent.parent / "rag.db"


# Migration N moves the schema from user_version N-1 to N. APPEND ONLY -- a database that has
# already run an entry will not re-run it, so editing a shipped migration silently applies
# only to fresh databases. To fix one, add another after it. (Same rule as ferc_store.)
MIGRATIONS = [
    # --- 1: the chunk cache -------------------------------------------------------------
    """
    -- One row per embedded chunk. A 'doc' chunk is a docs/ section; a 'sec' chunk is a
    -- window of a filing's text. content_hash (sha256 of kind|source|body) is the
    -- idempotency key: a rebuild re-embeds only chunks whose text actually changed, so
    -- restarts and unchanged docs cost no API calls.
    --
    -- model is stored per row so a change to config.EMBEDDINGS_MODEL invalidates cleanly:
    -- rows with a stale model are ignored on read and re-embedded on the next build,
    -- rather than being cosine-compared against vectors from a different model (which are
    -- not in the same space and would rank meaninglessly).
    CREATE TABLE chunk (
        id            INTEGER PRIMARY KEY,
        kind          TEXT NOT NULL,          -- 'doc' | 'sec'
        source        TEXT NOT NULL,          -- citation, e.g. 'ARCHITECTURE.md#4. The cache'
        ticker        TEXT,                   -- NULL for docs; set for sec, for scoped search
        accession     TEXT,                   -- SEC accession no; NULL for docs
        content_hash  TEXT NOT NULL UNIQUE,
        body          TEXT NOT NULL,
        embedding     TEXT NOT NULL,          -- JSON float array
        model         TEXT NOT NULL,          -- config.EMBEDDINGS_MODEL at embed time
        updated_at    TEXT NOT NULL
    );
    -- Read paths filter by kind (doc search vs filing search) and, for filings, by ticker.
    CREATE INDEX idx_chunk_kind ON chunk(kind);
    CREATE INDEX idx_chunk_ticker ON chunk(kind, ticker);
    """,
]


def init_rag_db(db_path: Path | str | None = None) -> int:
    """Create or migrate rag.db. Returns the resulting user_version. Idempotent: applies only
    unseen migrations, each committed separately. Takes an optional path for tests.

    A direct copy of ferc_store.init_ferc_db's shape -- see there for the WAL/synchronous
    and refuse-newer-schema rationale."""
    path = Path(db_path) if db_path else RAG_DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"rag.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )
        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
            # user_version is a pragma and takes no bound parameter; i is a loop index over a
            # module constant, never user input.
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()
            log.info("rag.db migrated to user_version %d", i)

        final = conn.execute("PRAGMA user_version").fetchone()[0]
    return final


@contextlib.contextmanager
def get_rag_db(db_path: Path | str | None = None):
    """Read/write connection. Mirrors ferc_store.get_ferc_db: Row factory, foreign keys on,
    commit on success, rollback on exception, always close."""
    conn = sqlite3.connect(Path(db_path) if db_path else RAG_DB_PATH)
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


@contextlib.contextmanager
def get_rag_db_readonly(db_path: Path | str | None = None):
    """Read-only connection (mode=ro), enforced by SQLite itself. Fails loudly if the file
    does not exist rather than creating an empty one. Mirrors ferc_store.get_ferc_db_readonly."""
    path = Path(db_path) if db_path else RAG_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()
