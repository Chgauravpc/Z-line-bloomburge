"""O3/OBS5: an unhandled exception is logged through the app's own structured JSON logger
(with a request id) rather than wherever uvicorn's separate default logging happens to send
it, and the caller still gets a clean 500 rather than a raw traceback.

Against the real app (like test_auth_authorization.py) since the handler is registered on
`server.main.app` itself, not on a bare router.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from server import db


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "unhandled.db")
    db.init_db()


@pytest.fixture
def app():
    from server.main import app as real_app
    return real_app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)


def test_an_unhandled_exception_is_logged_and_answers_with_a_clean_500(client, monkeypatch, caplog):
    from server.routers import stream as stream_router

    def _boom():
        raise RuntimeError("simulated unexpected failure")

    monkeypatch.setattr(stream_router.stream_client, "stats", _boom)

    client.post("/api/auth/register", json={"username": "crashtest", "password": "correct-horse-1"})

    with caplog.at_level(logging.ERROR, logger="zlcg.main"):
        res = client.get("/api/stream/health")

    assert res.status_code == 500
    assert res.json() == {"detail": "internal server error"}
    assert any("unhandled exception" in r.getMessage() for r in caplog.records)


def test_a_normal_401_is_unaffected_by_the_catch_all_handler(client):
    res = client.get("/api/feed")
    assert res.status_code == 401
