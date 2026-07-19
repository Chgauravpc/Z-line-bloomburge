"""Tests for server/routers/ferc.py.

The endpoint reads ferc.db directly rather than via the cache, so these also serve as the
end-to-end check that projections land in a shape the frontend can render.

The success criterion for the whole task is here: data survives a restart. A fresh
connection to an existing database returning populated rows -- with no fetch -- is what
"persistence layer" actually means in practice.
"""

import json

import pytest
from fastapi.testclient import TestClient

from server import config, ferc_project, ferc_store
from server.routers import ferc as ferc_router


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ferc.db"
    ferc_store.init_ferc_db(path)
    monkeypatch.setattr(ferc_store, "FERC_DB_PATH", path)
    monkeypatch.setattr(config, "FERC_ENABLED", True)
    return path


@pytest.fixture
def client(db):
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(ferc_router.router)
    return TestClient(app)


def seed_duke(db):
    """A realistic slice: one holdco with three distinct operating subsidiaries."""
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name, last_pulled_at) VALUES ('CID', '2026-07-18')")
        for cid, name in (("C1", "Duke Energy Carolinas, LLC"),
                          ("C2", "Duke Energy Progress, LLC"),
                          ("C3", "Duke Energy Florida, LLC")):
            conn.execute(
                "INSERT INTO ferc_entities (cid, legal_name, ticker, program, updated_at)"
                " VALUES (?, ?, 'DUK', 'Electric', '2026-07-18')", (cid, name))
            conn.execute(
                "INSERT INTO entity_affiliates (child_cid, parent_name, updated_at)"
                " VALUES (?, 'Duke Energy Corporation', '2026-07-18')", (cid,))
        conn.execute(
            "INSERT INTO mbr_authorizations (cid, docket_no, region, category_status,"
            " updated_at) VALUES ('C1', 'ER24-1234-000', 'PJM', 'Category 1', '2026-07-18')")
        conn.execute(
            "INSERT INTO gen_assets (cid, asset_id, asset_name, capacity_mw, fuel,"
            " updated_at) VALUES ('C1', 'G1', 'Marshall Steam', 2090.0, 'Coal', '2026-07-18')")
        conn.execute(
            "INSERT INTO form1_facts (ticker, report_year, metric, value, units, source,"
            " loaded_at) VALUES ('DUK', 2025, 'total_revenue', 3.05e10, 'USD',"
            " 'pudl:nightly', '2026-07-18')")


def test_ticker_with_no_ferc_nexus_returns_empty(client):
    """Most of the universe has none -- FERC regulates activities, not companies. An empty
    result is correct behaviour, not a gap, and must not be an error."""
    r = client.get("/api/ferc/AAPL")
    assert r.status_code == 200
    d = r.json()
    assert d["entities"] == [] and d["affiliates"] == []


def test_full_payload(client, db):
    seed_duke(db)
    d = client.get("/api/ferc/DUK").json()

    assert len(d["entities"]) == 3, "three distinct operating subsidiaries"
    assert len(d["affiliates"]) == 3
    assert d["affiliates"][0]["parent_name"] == "Duke Energy Corporation"
    assert d["authorizations"][0]["docket_no"] == "ER24-1234-000"
    assert d["genAssets"][0]["capacity_mw"] == 2090.0
    assert d["totalCapacityMw"] == 2090.0
    assert d["form1"][0]["total_revenue"] == 3.05e10
    assert d["asOf"] == "2026-07-18"


def test_lookup_is_case_insensitive(client, db):
    seed_duke(db)
    assert len(client.get("/api/ferc/duk").json()["entities"]) == 3


def test_disclaimers_always_present(client, db):
    """N-1: automated regulatory data next to a live price, in a public product. The
    disclaimer and the non-GAAP label are load-bearing, not decoration."""
    for path in ("/api/ferc/DUK", "/api/ferc/AAPL"):
        d = client.get(path).json()
        assert "not investment advice" in d["disclaimer"]
        assert "may be stale" in d["disclaimer"]
        assert "not comparable to GAAP" in d["form1Note"]


def test_disabled_flag_short_circuits(client, db, monkeypatch):
    seed_duke(db)
    monkeypatch.setattr(config, "FERC_ENABLED", False)
    assert client.get("/api/ferc/DUK").json()["entities"] == []


def test_missing_database_does_not_500(client, db, monkeypatch, tmp_path):
    """A missing or unmigrated ferc.db must not take down the detail panel -- the SEC and
    quote sections of the same panel are independent of it."""
    monkeypatch.setattr(ferc_store, "FERC_DB_PATH", tmp_path / "does-not-exist.db")
    r = client.get("/api/ferc/DUK")
    assert r.status_code == 200
    assert r.json()["entities"] == []


def test_data_survives_a_restart(client, db):
    """THE success criterion for this whole task.

    Seed, then open a completely fresh connection and read again with no fetch of any kind.
    Before this work every data source in the app lived in an in-memory dict that died with
    the process; that is exactly what a durable archive cannot do.
    """
    seed_duke(db)
    assert len(client.get("/api/ferc/DUK").json()["entities"]) == 3

    with ferc_store.get_ferc_db_readonly(db) as fresh:
        rows = fresh.execute(
            "SELECT legal_name FROM ferc_entities WHERE ticker='DUK'").fetchall()
    assert len(rows) == 3, "data must be on disk, not in a process-lifetime dict"


def test_projection_to_endpoint_roundtrip(client, db):
    """Raw rows -> projections -> HTTP payload, exercising the real path rather than
    hand-seeded curated tables."""
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name) VALUES (?)", (ferc_project.DS_CID,))
        conn.execute(
            """INSERT INTO dataset_rows (dataset_name, row_hash, payload, first_seen_at,
                                         last_seen_at)
               VALUES (?, 'h1', ?, '2026-07-18', '2026-07-18')""",
            (ferc_project.DS_CID,
             json.dumps({"cid": "C9", "company_name": "Georgia Power Company"})),
        )
    ferc_project.project_entities(db)

    d = client.get("/api/ferc/SO").json()
    assert d["entities"][0]["legal_name"] == "Georgia Power Company"
