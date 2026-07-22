"""Tests for server/rag_store.py -- the rag.db embedding cache.

Offline: every test runs against a temp SQLite file, mirroring test_ferc_store's approach.
"""

import json

import pytest

from server import rag_store


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "rag.db"


def test_init_reaches_current_version_from_fresh(db_path):
    assert rag_store.init_rag_db(db_path) == len(rag_store.MIGRATIONS)


def test_init_is_idempotent(db_path):
    first = rag_store.init_rag_db(db_path)
    second = rag_store.init_rag_db(db_path)
    assert first == second == len(rag_store.MIGRATIONS)


def test_init_refuses_a_newer_schema(db_path):
    rag_store.init_rag_db(db_path)
    with rag_store.get_rag_db(db_path) as conn:
        conn.execute(f"PRAGMA user_version = {len(rag_store.MIGRATIONS) + 5}")
    with pytest.raises(RuntimeError, match="refusing to run against a newer schema"):
        rag_store.init_rag_db(db_path)


def _insert(conn, **over):
    row = {
        "kind": "doc", "source": "A.md#x", "ticker": None, "accession": None,
        "content_hash": "h1", "body": "hello", "embedding": json.dumps([1.0, 2.0]),
        "model": "text-embedding-3-small", "updated_at": "2026-07-21T00:00:00Z",
    }
    row.update(over)
    conn.execute(
        "INSERT INTO chunk (kind, source, ticker, accession, content_hash, body, "
        "embedding, model, updated_at) VALUES (:kind, :source, :ticker, :accession, "
        ":content_hash, :body, :embedding, :model, :updated_at)", row)


def test_insert_and_read_back(db_path):
    rag_store.init_rag_db(db_path)
    with rag_store.get_rag_db(db_path) as conn:
        _insert(conn)
    with rag_store.get_rag_db_readonly(db_path) as conn:
        rows = conn.execute("SELECT * FROM chunk").fetchall()
    assert len(rows) == 1
    assert rows[0]["source"] == "A.md#x"
    assert json.loads(rows[0]["embedding"]) == [1.0, 2.0]


def test_content_hash_is_unique(db_path):
    import sqlite3
    rag_store.init_rag_db(db_path)
    with rag_store.get_rag_db(db_path) as conn:
        _insert(conn, content_hash="dup")
    with pytest.raises(sqlite3.IntegrityError):
        with rag_store.get_rag_db(db_path) as conn:
            _insert(conn, content_hash="dup", source="B.md#y")


def test_readonly_cannot_write(db_path):
    import sqlite3
    rag_store.init_rag_db(db_path)
    with pytest.raises(sqlite3.OperationalError):
        with rag_store.get_rag_db_readonly(db_path) as conn:
            _insert(conn)


def test_readonly_fails_loudly_on_missing_file(tmp_path):
    import sqlite3
    missing = tmp_path / "nope.db"
    with pytest.raises(sqlite3.OperationalError):
        with rag_store.get_rag_db_readonly(missing) as conn:
            conn.execute("SELECT 1")
