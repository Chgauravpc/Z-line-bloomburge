"""O3: /api/healthz (liveness) and /api/readyz (readiness) answer different questions.

Bare-router mounts, same convention as the rest of tests/ -- these two routes need no auth
dependency to reach (see server/main.py's exclusion comment), so nothing here needs the real
app or a session cookie.
"""

import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import db
from server.routers import health as health_router


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "health.db")
    app = FastAPI()
    app.include_router(health_router.router)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def test_healthz_is_always_200_and_touches_no_database(client, monkeypatch):
    # A liveness probe that fails when the database (or any upstream) is down converts an
    # outage into a restart loop -- the property under test is that it can't even try.
    def _boom(*a, **k):
        raise RuntimeError("the database is on fire")

    monkeypatch.setattr(sqlite3, "connect", _boom)
    res = client.get("/api/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_readyz_503s_before_the_database_is_migrated(client):
    # db.init_db() was never called by this fixture -- the file doesn't exist yet.
    res = client.get("/api/readyz")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "not ready"
    assert body["db"]["schemaCurrent"] is False


def test_readyz_200s_once_the_database_is_migrated(client):
    db.init_db()
    res = client.get("/api/readyz")
    assert res.status_code == 200
    assert res.json()["status"] == "ready"
    assert res.json()["db"]["reachable"] is True
    assert res.json()["db"]["schemaCurrent"] is True


def test_readyz_503s_if_the_database_is_unreachable(client, monkeypatch):
    db.init_db()

    def _boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(sqlite3, "connect", _boom)
    res = client.get("/api/readyz")
    assert res.status_code == 503
    assert res.json()["db"]["reachable"] is False


def test_readyz_does_not_gate_on_the_spa_being_built(client):
    """An API-only dev checkout (no `npm run build` yet) is a supported working state, not a
    readiness failure -- server/main.py's own fallback `/` route says so."""
    db.init_db()
    res = client.get("/api/readyz")
    assert res.status_code == 200
    assert res.json()["spaBuilt"] is False


def test_neither_route_is_in_the_openapi_schema(app):
    """include_in_schema=False, same device /docs and /openapi.json already use -- these don't
    need an entry in tests/test_auth_authorization.py's exhaustive route table."""
    schema = app.openapi()
    assert "/api/healthz" not in schema["paths"]
    assert "/api/readyz" not in schema["paths"]
