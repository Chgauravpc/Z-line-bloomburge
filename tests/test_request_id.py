"""O3 items 1/2: RequestIDMiddleware and the JSON log formatter it feeds."""

import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.logging_config import JSONFormatter, RequestIDMiddleware, request_id_var


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)

    @app.get("/whoami")
    def whoami():
        return {"seen": request_id_var.get()}

    return app


def test_request_id_is_set_during_the_request_and_echoed_as_a_header():
    client = TestClient(_app())
    res = client.get("/whoami")
    assert res.status_code == 200
    header_id = res.headers["X-Request-ID"]
    assert header_id
    assert res.json()["seen"] == header_id


def test_two_requests_get_two_different_ids():
    client = TestClient(_app())
    a = client.get("/whoami").headers["X-Request-ID"]
    b = client.get("/whoami").headers["X-Request-ID"]
    assert a != b


def test_request_id_var_is_reset_after_the_request():
    client = TestClient(_app())
    client.get("/whoami")
    assert request_id_var.get() is None


def test_json_formatter_carries_the_current_request_id():
    record = logging.LogRecord("zlcg.test", logging.INFO, __file__, 1, "hello", None, None)
    token = request_id_var.set("abc123")
    try:
        line = JSONFormatter().format(record)
    finally:
        request_id_var.reset(token)
    payload = json.loads(line)
    assert payload["request_id"] == "abc123"
    assert payload["message"] == "hello"
    assert payload["logger"] == "zlcg.test"


def test_json_formatter_omits_request_id_outside_a_request():
    record = logging.LogRecord("zlcg.test", logging.INFO, __file__, 1, "background", None, None)
    line = JSONFormatter().format(record)
    assert json.loads(line)["request_id"] is None


def test_json_formatter_redacts_common_secret_keys():
    record = logging.LogRecord(
        "zlcg.test", logging.INFO, __file__, 1,
        '{"username": "bob", "password": "hunter2", "token": "abc.def.ghi"}', None, None)
    payload = json.loads(JSONFormatter().format(record))
    assert "hunter2" not in payload["message"]
    assert "abc.def.ghi" not in payload["message"]
    assert '"username": "bob"' in payload["message"]
