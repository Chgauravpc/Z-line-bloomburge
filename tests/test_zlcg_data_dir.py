"""O4/B2: ZLCG_DATA_DIR relocates the four remaining SQLite caches.

`zlcg.db` (server/db.py) is no longer one of them: it moved to Postgres/Supabase, addressed by
`DATABASE_URL` rather than a path under a data directory (see server/db.py's module docstring).
This file used to cover five stores and a get_db() path-override bug specific to the SQLite
implementation -- both moot now that there is no path to relocate or override.

Reloading config AND the four store modules (in that order) is deliberate: each store's
*_DB_PATH constant is computed once, at ITS OWN import time, from whatever config.ZLCG_DATA_DIR
held then -- reloading config alone updates config.ZLCG_DATA_DIR but not a store module that
already captured the old value into a module-level constant.
"""

import importlib

import pytest

from server import config, eia_store, ferc_store, puc_store, rag_store

_STORE_MODULES = [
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
