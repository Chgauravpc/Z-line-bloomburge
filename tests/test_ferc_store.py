"""Tests for server/ferc_store.py -- the migration mechanism and the read-only seam.

The migration test matters because this repo's existing schema approach (CREATE TABLE IF
NOT EXISTS in db.py) silently no-ops on any change to an existing table. The whole point
of PRAGMA user_version here is to make schema evolution actually apply, so "running it
twice is safe and running it once is enough" needs pinning.
"""

import contextlib
import sqlite3

import pytest

from server import ferc_store


@pytest.fixture
def db(tmp_path):
    return tmp_path / "ferc.db"


def test_init_creates_schema_at_latest_version(db):
    version = ferc_store.init_ferc_db(db)
    assert version == len(ferc_store.MIGRATIONS)

    with ferc_store.get_ferc_db(db) as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    for expected in ("datasets", "dataset_rows", "ferc_entities", "entity_affiliates",
                     "mbr_authorizations", "gen_assets", "form1_facts", "ingest_state",
                     "schema_docs", "schema_tables"):
        assert expected in names


def test_init_is_idempotent(db):
    """Running twice must not error and must not re-apply migrations. This is the failure
    the user_version mechanism exists to prevent -- a second executescript of migration 1
    would fail on CREATE TABLE (no IF NOT EXISTS, deliberately)."""
    first = ferc_store.init_ferc_db(db)
    second = ferc_store.init_ferc_db(db)
    assert first == second == len(ferc_store.MIGRATIONS)


def test_views_exist_and_are_queryable(db):
    """The v_* views are the text-to-SQL safety net, so a typo in their DDL should fail
    here rather than the first time an agent queries one."""
    ferc_store.init_ferc_db(db)
    with ferc_store.get_ferc_db(db) as conn:
        for view in ("v_company", "v_affiliates", "v_gen_fleet", "v_form1_annual"):
            conn.execute(f"SELECT * FROM {view} LIMIT 1").fetchall()


def test_views_join_correctly(db):
    """Seed one entity with an affiliate and a generator; assert the views roll it up."""
    ferc_store.init_ferc_db(db)
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute(
            "INSERT INTO ferc_entities (cid, legal_name, ticker, map_method, updated_at)"
            " VALUES ('C1', 'Duke Energy Carolinas, LLC', 'DUK', 'manual', '2026-07-18')")
        conn.execute(
            "INSERT INTO entity_affiliates (child_cid, parent_name, updated_at)"
            " VALUES ('C1', 'Duke Energy Corporation', '2026-07-18')")
        conn.execute(
            "INSERT INTO gen_assets (cid, asset_id, asset_name, capacity_mw, updated_at)"
            " VALUES ('C1', 'G1', 'Marshall Steam Station', 2090.0, '2026-07-18')")

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT * FROM v_company WHERE ticker='DUK'").fetchone()
        assert row["affiliate_count"] == 1
        assert row["gen_asset_count"] == 1
        assert row["total_capacity_mw"] == 2090.0

        aff = conn.execute("SELECT * FROM v_affiliates WHERE ticker='DUK'").fetchone()
        assert aff["parent_name"] == "Duke Energy Corporation"


def test_unmapped_entities_are_excluded_from_v_company(db):
    """Most FERC entities are not listed companies. v_company is the terminal-facing view,
    so it filters to mapped tickers -- but the unmapped rows must still be retained, since
    they are the input to entity resolution later."""
    ferc_store.init_ferc_db(db)
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute(
            "INSERT INTO ferc_entities (cid, legal_name, updated_at)"
            " VALUES ('C9', 'Some Co-op Utility', '2026-07-18')")

    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) c FROM v_company").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) c FROM ferc_entities").fetchone()["c"] == 1


def test_readonly_connection_cannot_write(db):
    """The read-only seam is what makes it safe to point a future text-to-SQL agent at
    this database. Enforced by SQLite (mode=ro), not by convention."""
    ferc_store.init_ferc_db(db)
    with ferc_store.get_ferc_db_readonly(db) as conn:
        conn.execute("SELECT * FROM ferc_entities").fetchall()  # reads fine
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO ferc_entities (cid, legal_name, updated_at)"
                " VALUES ('X', 'Nope', '2026-07-18')")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DROP TABLE ferc_entities")


def test_refuses_newer_schema(db):
    """A database written by a newer build must not be run against silently -- the older
    build would not know about columns the newer one added."""
    ferc_store.init_ferc_db(db)
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.execute(f"PRAGMA user_version = {len(ferc_store.MIGRATIONS) + 5}")
        conn.commit()

    with pytest.raises(RuntimeError, match="newer schema"):
        ferc_store.init_ferc_db(db)
