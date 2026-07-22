import contextlib
import sqlite3

import pytest

from server import eia_store


@pytest.fixture
def db(tmp_path):
    return tmp_path / "eia.db"


def test_init_creates_schema_at_latest_version(db):
    version = eia_store.init_eia_db(db)
    assert version == len(eia_store.MIGRATIONS)

    with eia_store.get_eia_db(db) as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    for expected in ("eia_routes", "eia_raw_rows", "eia_facts", "eia_entities",
                     "eia_ingest_state"):
        assert expected in names


def test_init_is_idempotent(db):
    first = eia_store.init_eia_db(db)
    second = eia_store.init_eia_db(db)
    assert first == second == len(eia_store.MIGRATIONS)


def test_readonly_connection_cannot_write(db):
    eia_store.init_eia_db(db)
    with eia_store.get_eia_db_readonly(db) as conn:
        conn.execute("SELECT * FROM eia_facts").fetchall()
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO eia_entities (entity_id, first_seen_at, last_seen_at)"
                " VALUES ('X', '2026-07-22', '2026-07-22')")


def test_refuses_newer_schema(db):
    eia_store.init_eia_db(db)
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.execute(f"PRAGMA user_version = {len(eia_store.MIGRATIONS) + 5}")
        conn.commit()

    with pytest.raises(RuntimeError, match="newer schema"):
        eia_store.init_eia_db(db)


def test_state_overview_filters_by_facet_key(db):
    eia_store.init_eia_db(db)
    with eia_store.get_eia_db(db) as conn:
        conn.execute(
            """INSERT INTO eia_routes (path, last_synced_at) VALUES (?, ?)""",
            ("electricity/retail-sales", "2026-07-22T00:00:00"),
        )
        conn.execute(
            """INSERT INTO eia_facts (route_path, period, facet_key, metric, value, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("electricity/retail-sales", "2024", "sectorid=RES|stateid=CA",
             "customers", 100.0, "2026-07-22T00:00:00"),
        )
        conn.execute(
            """INSERT INTO eia_facts (route_path, period, facet_key, metric, value, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("electricity/retail-sales", "2024", "sectorid=RES|stateid=TX",
             "customers", 200.0, "2026-07-22T00:00:00"),
        )

    result = eia_store.state_overview("CA", db_path=db)
    assert len(result["facts"]) == 1
    assert result["facts"][0]["value"] == 100.0


def test_state_overview_empty_for_unknown_state(db):
    eia_store.init_eia_db(db)
    result = eia_store.state_overview("ZZ", db_path=db)
    assert result["facts"] == []
    assert result["entities"] == []
