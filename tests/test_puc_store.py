import contextlib
import sqlite3

import pytest

from server import puc_store


@pytest.fixture
def db(tmp_path):
    return tmp_path / "puc.db"


def test_init_creates_schema_at_latest_version(db):
    version = puc_store.init_puc_db(db)
    assert version == len(puc_store.MIGRATIONS)

    with puc_store.get_puc_db(db) as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    for expected in ("puc_docket_raw", "puc_dockets", "puc_parties", "puc_documents",
                     "puc_procedural_events", "puc_ingest_state"):
        assert expected in names


def test_init_is_idempotent(db):
    first = puc_store.init_puc_db(db)
    second = puc_store.init_puc_db(db)
    assert first == second == len(puc_store.MIGRATIONS)


def test_readonly_connection_cannot_write(db):
    puc_store.init_puc_db(db)
    with puc_store.get_puc_db_readonly(db) as conn:
        conn.execute("SELECT * FROM puc_dockets").fetchall()
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO puc_dockets (state, docket_id, updated_at)"
                " VALUES ('CA', 'X', '2026-07-22')")


def test_refuses_newer_schema(db):
    puc_store.init_puc_db(db)
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.execute(f"PRAGMA user_version = {len(puc_store.MIGRATIONS) + 5}")
        conn.commit()

    with pytest.raises(RuntimeError, match="newer schema"):
        puc_store.init_puc_db(db)


DOCKET = {
    "docket_id": "24-00123",
    "case_description": "Rate case for ACME Electric",
    "case_type": "rate case",
    "date_filed": "2024-03-01",
    "status": "open",
    "parties": [{"name": "ACME Electric", "role": "applicant"},
                {"name": "Office of Public Counsel", "role": "intervenor"}],
    "documents": [{"document_id": "D1", "title": "Application", "filed_date": "2024-03-01",
                   "document_type": "application", "url": "https://example.gov/d1"}],
    "procedural_events": [{"event_date": "2024-04-01", "event_type": "hearing",
                            "description": "Prehearing conference"}],
}


def test_store_raw_dockets_is_idempotent(db):
    puc_store.init_puc_db(db)
    first = puc_store.store_raw_dockets("CA", [DOCKET], db)
    second = puc_store.store_raw_dockets("CA", [DOCKET], db)
    assert first["new"] == 1
    assert second["new"] == 0


def test_project_dockets_populates_related_tables(db):
    puc_store.init_puc_db(db)
    puc_store.project_dockets("CA", [DOCKET], db)

    with puc_store.get_puc_db_readonly(db) as conn:
        docket = conn.execute(
            "SELECT * FROM puc_dockets WHERE state='CA' AND docket_id=?", (DOCKET["docket_id"],)
        ).fetchone()
        parties = conn.execute(
            "SELECT * FROM puc_parties WHERE state='CA' AND docket_id=?", (DOCKET["docket_id"],)
        ).fetchall()
        documents = conn.execute(
            "SELECT * FROM puc_documents WHERE state='CA' AND docket_id=?", (DOCKET["docket_id"],)
        ).fetchall()
        events = conn.execute(
            "SELECT * FROM puc_procedural_events WHERE state='CA' AND docket_id=?", (DOCKET["docket_id"],)
        ).fetchall()

    assert docket["case_type"] == "rate case"
    assert len(parties) == 2
    assert len(documents) == 1
    assert len(events) == 1


def test_docket_overview_returns_empty_for_unknown_docket(db):
    puc_store.init_puc_db(db)
    result = puc_store.docket_overview("CA", "does-not-exist", db_path=db)
    assert result["docket"] is None


def test_docket_overview_assembles_full_record(db):
    puc_store.init_puc_db(db)
    puc_store.project_dockets("CA", [DOCKET], db)
    puc_store.record_sync("CA", None, db)

    result = puc_store.docket_overview("CA", DOCKET["docket_id"], db_path=db)
    assert result["docket"]["case_description"] == "Rate case for ACME Electric"
    assert len(result["parties"]) == 2
    assert len(result["documents"]) == 1
    assert len(result["proceduralEvents"]) == 1
    assert result["asOf"] is not None
