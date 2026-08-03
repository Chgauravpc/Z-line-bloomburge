from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from server import config

PUC_DB_PATH = config.data_dir(Path(__file__).resolve().parent.parent) / "puc.db"

MIGRATIONS = [
    """
    CREATE TABLE puc_docket_raw (
        state           TEXT NOT NULL,
        row_hash        TEXT NOT NULL,
        docket_id       TEXT,
        payload         TEXT NOT NULL,
        first_seen_at   TEXT NOT NULL,
        last_seen_at    TEXT NOT NULL,
        PRIMARY KEY (state, row_hash)
    );
    CREATE INDEX idx_puc_raw_docket ON puc_docket_raw(state, docket_id);

    CREATE TABLE puc_dockets (
        state             TEXT NOT NULL,
        docket_id         TEXT NOT NULL,
        case_description  TEXT,
        case_type         TEXT,
        date_filed        TEXT,
        status            TEXT,
        updated_at        TEXT NOT NULL,
        PRIMARY KEY (state, docket_id)
    );
    CREATE INDEX idx_puc_dockets_filed ON puc_dockets(state, date_filed);

    CREATE TABLE puc_parties (
        state           TEXT NOT NULL,
        docket_id       TEXT NOT NULL,
        party_name      TEXT NOT NULL,
        party_role      TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (state, docket_id, party_name)
    );

    CREATE TABLE puc_documents (
        state           TEXT NOT NULL,
        docket_id       TEXT NOT NULL,
        document_id     TEXT NOT NULL,
        title           TEXT,
        filed_date      TEXT,
        document_type   TEXT,
        url             TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (state, docket_id, document_id)
    );

    CREATE TABLE puc_procedural_events (
        state           TEXT NOT NULL,
        docket_id       TEXT NOT NULL,
        event_date      TEXT NOT NULL,
        event_type      TEXT NOT NULL,
        description     TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (state, docket_id, event_date, event_type)
    );

    CREATE TABLE puc_ingest_state (
        state           TEXT PRIMARY KEY,
        last_run_at     TEXT,
        last_ok_at      TEXT,
        last_error      TEXT
    );
    """,
]


def init_puc_db(db_path: Path | str | None = None) -> int:
    path = Path(db_path) if db_path else PUC_DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"puc.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )

        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()

        final = conn.execute("PRAGMA user_version").fetchone()[0]
    return final


@contextlib.contextmanager
def get_puc_db(db_path: Path | str | None = None):
    conn = sqlite3.connect(Path(db_path) if db_path else PUC_DB_PATH)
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
def get_puc_db_readonly(db_path: Path | str | None = None):
    path = Path(db_path) if db_path else PUC_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def row_hash(row: dict) -> str:
    canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def store_raw_dockets(state: str, dockets: list[dict], db_path=None) -> dict:
    now = _now()
    with get_puc_db(db_path) as conn:
        before = conn.execute(
            "SELECT COUNT(*) c FROM puc_docket_raw WHERE state = ?", (state,),
        ).fetchone()["c"]

        for docket in dockets:
            conn.execute(
                """INSERT INTO puc_docket_raw
                       (state, row_hash, docket_id, payload, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(state, row_hash) DO UPDATE SET
                       last_seen_at = excluded.last_seen_at""",
                (state, row_hash(docket), docket.get("docket_id"),
                 json.dumps(docket, sort_keys=True, separators=(",", ":"), default=str),
                 now, now),
            )

        after = conn.execute(
            "SELECT COUNT(*) c FROM puc_docket_raw WHERE state = ?", (state,),
        ).fetchone()["c"]
    return {"new": after - before, "seen": len(dockets)}


def project_dockets(state: str, dockets: list[dict], db_path=None) -> None:
    now = _now()
    with get_puc_db(db_path) as conn:
        for docket in dockets:
            docket_id = docket.get("docket_id")
            if not docket_id:
                continue
            conn.execute(
                """INSERT INTO puc_dockets
                       (state, docket_id, case_description, case_type, date_filed, status, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(state, docket_id) DO UPDATE SET
                       case_description = excluded.case_description,
                       case_type        = excluded.case_type,
                       date_filed       = excluded.date_filed,
                       status           = excluded.status,
                       updated_at       = excluded.updated_at""",
                (state, docket_id, docket.get("case_description"), docket.get("case_type"),
                 docket.get("date_filed"), docket.get("status"), now),
            )

            for party in docket.get("parties", []):
                name = party.get("name") if isinstance(party, dict) else party
                if not name:
                    continue
                role = party.get("role") if isinstance(party, dict) else None
                conn.execute(
                    """INSERT INTO puc_parties (state, docket_id, party_name, party_role, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(state, docket_id, party_name) DO UPDATE SET
                           party_role = excluded.party_role,
                           updated_at = excluded.updated_at""",
                    (state, docket_id, name, role, now),
                )

            for doc in docket.get("documents", []):
                doc_id = doc.get("document_id") if isinstance(doc, dict) else None
                if not doc_id:
                    continue
                conn.execute(
                    """INSERT INTO puc_documents
                           (state, docket_id, document_id, title, filed_date, document_type, url, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(state, docket_id, document_id) DO UPDATE SET
                           title         = excluded.title,
                           filed_date    = excluded.filed_date,
                           document_type = excluded.document_type,
                           url           = excluded.url,
                           updated_at    = excluded.updated_at""",
                    (state, docket_id, doc_id, doc.get("title"), doc.get("filed_date"),
                     doc.get("document_type"), doc.get("url"), now),
                )

            for event in docket.get("procedural_events", []):
                event_date = event.get("event_date") if isinstance(event, dict) else None
                event_type = event.get("event_type") if isinstance(event, dict) else None
                if not event_date or not event_type:
                    continue
                conn.execute(
                    """INSERT INTO puc_procedural_events
                           (state, docket_id, event_date, event_type, description, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(state, docket_id, event_date, event_type) DO UPDATE SET
                           description = excluded.description,
                           updated_at  = excluded.updated_at""",
                    (state, docket_id, event_date, event_type, event.get("description"), now),
                )


def record_sync(state: str, error: str | None, db_path=None) -> None:
    now = _now()
    with get_puc_db(db_path) as conn:
        conn.execute(
            """INSERT INTO puc_ingest_state (state, last_run_at, last_ok_at, last_error)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(state) DO UPDATE SET
                   last_run_at = excluded.last_run_at,
                   last_ok_at  = CASE WHEN ? IS NULL THEN excluded.last_run_at
                                      ELSE puc_ingest_state.last_ok_at END,
                   last_error  = excluded.last_error""",
            (state, now, None if error else now, error, error),
        )


DISCLAIMER = ("// source: state public utility commission docket systems -- informational "
              "only, not investment advice; self-reported filer data")

OVERVIEW_MAX_ROWS = 200


def docket_overview(state: str, docket_id: str, max_rows: int = OVERVIEW_MAX_ROWS, db_path=None) -> dict:
    s = state.upper()
    empty: dict = {"state": s, "docketId": docket_id, "docket": None, "parties": [],
                   "documents": [], "proceduralEvents": [], "disclaimer": DISCLAIMER, "asOf": None}

    with get_puc_db_readonly(db_path) as conn:
        docket = conn.execute(
            """SELECT docket_id, case_description, case_type, date_filed, status
                 FROM puc_dockets WHERE state = ? AND docket_id = ?""",
            (s, docket_id),
        ).fetchone()
        if not docket:
            return empty

        parties = conn.execute(
            """SELECT party_name, party_role FROM puc_parties
                WHERE state = ? AND docket_id = ? LIMIT ?""",
            (s, docket_id, max_rows),
        ).fetchall()

        documents = conn.execute(
            """SELECT document_id, title, filed_date, document_type, url FROM puc_documents
                WHERE state = ? AND docket_id = ? ORDER BY filed_date DESC LIMIT ?""",
            (s, docket_id, max_rows),
        ).fetchall()

        events = conn.execute(
            """SELECT event_date, event_type, description FROM puc_procedural_events
                WHERE state = ? AND docket_id = ? ORDER BY event_date LIMIT ?""",
            (s, docket_id, max_rows),
        ).fetchall()

        as_of = conn.execute(
            "SELECT last_ok_at FROM puc_ingest_state WHERE state = ?", (s,),
        ).fetchone()

    return {
        "state": s,
        "docketId": docket_id,
        "docket": dict(docket),
        "parties": [dict(r) for r in parties],
        "documents": [dict(r) for r in documents],
        "proceduralEvents": [dict(r) for r in events],
        "disclaimer": DISCLAIMER,
        "asOf": as_of["last_ok_at"] if as_of else None,
    }
