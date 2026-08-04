from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

from server import config

EIA_DB_PATH = config.data_dir(Path(__file__).resolve().parent.parent) / "eia.db"

MIGRATIONS = [
    """
    CREATE TABLE eia_routes (
        path            TEXT PRIMARY KEY,
        frequency       TEXT,
        data_columns    TEXT,
        facet_names     TEXT,
        row_count       INTEGER,
        last_synced_at  TEXT,
        last_error      TEXT
    );

    CREATE TABLE eia_raw_rows (
        route_path      TEXT NOT NULL,
        row_hash        TEXT NOT NULL,
        period          TEXT,
        payload         TEXT NOT NULL,
        first_seen_at   TEXT NOT NULL,
        last_seen_at    TEXT NOT NULL,
        PRIMARY KEY (route_path, row_hash)
    );
    CREATE INDEX idx_eia_raw_period ON eia_raw_rows(route_path, period);

    CREATE TABLE eia_facts (
        route_path      TEXT NOT NULL,
        period          TEXT NOT NULL,
        facet_key       TEXT NOT NULL,
        metric          TEXT NOT NULL,
        value           REAL,
        units           TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (route_path, period, facet_key, metric)
    );
    CREATE INDEX idx_eia_facts_facet ON eia_facts(facet_key);
    CREATE INDEX idx_eia_facts_period ON eia_facts(period);

    CREATE TABLE eia_entities (
        entity_id       TEXT PRIMARY KEY,
        name            TEXT,
        state           TEXT,
        first_seen_at   TEXT NOT NULL,
        last_seen_at    TEXT NOT NULL
    );

    CREATE TABLE eia_ingest_state (
        route_path      TEXT PRIMARY KEY,
        last_run_at     TEXT,
        last_ok_at      TEXT,
        last_error      TEXT
    );
    """,
]


def init_eia_db(db_path: Path | str | None = None) -> int:
    path = Path(db_path) if db_path else EIA_DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"eia.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )

        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()

        final = conn.execute("PRAGMA user_version").fetchone()[0]
    return final


@contextlib.contextmanager
def get_eia_db(db_path: Path | str | None = None):
    conn = sqlite3.connect(Path(db_path) if db_path else EIA_DB_PATH)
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
def get_eia_db_readonly(db_path: Path | str | None = None):
    path = Path(db_path) if db_path else EIA_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


DISCLAIMER = ("// source: U.S. Energy Information Administration api.eia.gov -- "
              "informational only, not investment advice")

OVERVIEW_MAX_ROWS = 200


def state_overview(state: str, max_rows: int = OVERVIEW_MAX_ROWS, db_path=None) -> dict:
    s = state.upper()
    empty: dict = {"state": s, "facts": [], "entities": [], "disclaimer": DISCLAIMER, "asOf": None}

    with get_eia_db_readonly(db_path) as conn:
        facts = conn.execute(
            """SELECT route_path, period, facet_key, metric, value, units
                 FROM eia_facts
                WHERE facet_key LIKE ? OR facet_key LIKE ?
                ORDER BY period DESC, route_path, metric
                LIMIT ?""",
            (f"%stateid={s}%", f"%state={s}%", max_rows),
        ).fetchall()
        if not facts:
            return empty

        entities = conn.execute(
            "SELECT entity_id, name, state FROM eia_entities WHERE state = ? LIMIT ?",
            (s, max_rows),
        ).fetchall()

        as_of = conn.execute(
            "SELECT MAX(last_synced_at) m FROM eia_routes WHERE last_error IS NULL"
        ).fetchone()["m"]

    return {
        "state": s,
        "facts": [dict(r) for r in facts],
        "entities": [dict(r) for r in entities],
        "disclaimer": DISCLAIMER,
        "asOf": as_of,
    }
