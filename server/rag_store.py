import contextlib
import logging
import sqlite3
from pathlib import Path

from server import config

log = logging.getLogger("zlcg.rag.store")

RAG_DB_PATH = config.data_dir(Path(__file__).resolve().parent.parent) / "rag.db"


MIGRATIONS = [
    """
    CREATE TABLE chunk (
        id            INTEGER PRIMARY KEY,
        kind          TEXT NOT NULL,
        source        TEXT NOT NULL,
        ticker        TEXT,
        accession     TEXT,
        content_hash  TEXT NOT NULL UNIQUE,
        body          TEXT NOT NULL,
        embedding     TEXT NOT NULL,
        model         TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );
    CREATE INDEX idx_chunk_kind ON chunk(kind);
    CREATE INDEX idx_chunk_ticker ON chunk(kind, ticker);
    """,
]


def init_rag_db(db_path: Path | str | None = None) -> int:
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
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()
            log.info("rag.db migrated to user_version %d", i)

        final = conn.execute("PRAGMA user_version").fetchone()[0]
    return final


@contextlib.contextmanager
def get_rag_db(db_path: Path | str | None = None):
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
    path = Path(db_path) if db_path else RAG_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()
