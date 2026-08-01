"""O3 items 3/5: /api/errors/frontend, the real sink lovable-error-reporting.ts posts to.

Reachable without a session -- a crash can happen on the login page itself, before any
cookie exists -- so this is a bare-router mount like the rest of tests/, not the real app.
"""

import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers import errors as errors_router


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(errors_router.router)
    return app


def test_reports_without_a_session(caplog):
    client = TestClient(_app())
    with caplog.at_level(logging.ERROR, logger="zlcg.frontend"):
        res = client.post("/api/errors/frontend", json={
            "message": "TypeError: cannot read properties of undefined",
            "stack": "at Component (bundle.js:1:1)",
            "route": "/terminal",
            "mechanism": "react_error_boundary",
            "severity": "error",
        })
    assert res.status_code == 204
    assert len(caplog.records) == 1
    payload = json.loads(caplog.records[0].getMessage().removeprefix("frontend crash: "))
    assert payload["message"] == "TypeError: cannot read properties of undefined"
    assert payload["route"] == "/terminal"
    assert payload["userId"] is None


def test_requires_only_a_message():
    client = TestClient(_app())
    res = client.post("/api/errors/frontend", json={"message": "boom"})
    assert res.status_code == 204


def test_rejects_a_missing_message():
    client = TestClient(_app())
    res = client.post("/api/errors/frontend", json={})
    assert res.status_code == 422


def test_truncates_an_oversized_stack():
    client = TestClient(_app())
    res = client.post("/api/errors/frontend", json={
        "message": "boom", "stack": "x" * 10_000,
    })
    assert res.status_code == 422  # Pydantic's max_length refuses rather than silently truncating
