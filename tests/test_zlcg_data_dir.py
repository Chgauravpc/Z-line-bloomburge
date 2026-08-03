"""O4/B2: ZLCG_DATA_DIR relocates all five SQLite files, and db.get_db() stops being the one
store that ignores an explicit db_path override.

Reloading config AND the five store modules (in that order) is deliberate: each store's
*_DB_PATH constant is computed once, at ITS OWN import time, from whatever config.ZLCG_DATA_DIR
held then -- reloading config alone updates config.ZLCG_DATA_DIR but not a store module that
already captured the old value into a module-level constant.
"""

import importlib
import sqlite3
from pathlib import Path

import pytest

from server import config, db, eia_store, ferc_store, puc_store, rag_store

_STORE_MODULES = [
    (db, "DB_PATH", "zlcg.db"),
    (eia_store, "EIA_DB_PATH", "eia.db"),
    (ferc_store, "FERC_DB_PATH", "ferc.db"),
    (puc_store, "PUC_DB_PATH", "puc.db"),
    (rag_store, "RAG_DB_PATH", "rag.db"),
]


@pytest.fixture(autouse=True)
def _restore(monkeypatch):
    yield
    monkeypatch.delenv("ZLCG_DATA_DIR", raising=False)
    importlib.reload(config)
    for mod, _attr, _name in _STORE_MODULES:
        importlib.reload(mod)


@pytest.mark.parametrize("mod,attr,filename", _STORE_MODULES,
                          ids=[m.__name__ for m, _, _ in _STORE_MODULES])
def test_zlcg_data_dir_relocates_the_store(monkeypatch, tmp_path, mod, attr, filename):
    monkeypatch.setenv("ZLCG_DATA_DIR", str(tmp_path))
    importlib.reload(config)
    importlib.reload(mod)
    assert getattr(mod, attr) == tmp_path / filename


def test_unset_zlcg_data_dir_leaves_the_store_where_it_was():
    importlib.reload(config)
    importlib.reload(db)
    assert db.DB_PATH == Path(db.__file__).resolve().parent.parent / "zlcg.db"


def test_get_db_respects_an_explicit_override(tmp_path):
    """The bug this closes: get_db() used to always open the module constant DB_PATH,
    ignoring any override, unlike init_db() and every other store's get_*_db()."""
    override = tmp_path / "explicit.db"
    db.init_db(db_path=override)

    with db.get_db(db_path=override) as conn:
        conn.execute("INSERT INTO users (username, password_hash, created_at) "
                     "VALUES ('x', X'00', '2026-01-01')")

    with sqlite3.connect(override) as conn:
        row = conn.execute("SELECT username FROM users").fetchone()
    assert row == ("x",)


def test_get_db_still_defaults_to_the_module_constant(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "default.db")
    db.init_db()

    with db.get_db() as conn:
        conn.execute("INSERT INTO users (username, password_hash, created_at) "
                     "VALUES ('y', X'00', '2026-01-01')")

    with sqlite3.connect(tmp_path / "default.db") as conn:
        row = conn.execute("SELECT username FROM users").fetchone()
    assert row == ("y",)
