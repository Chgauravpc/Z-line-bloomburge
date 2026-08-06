"""server/middleware.py (A7) and the docs gate (A11).

Against server.main.app where the property is about the real app's wiring (docs gate,
default CSP mode); against server.middleware directly where the property is about the CSP
string itself (script hashes, the exact directives), since server.main.app runs in this
checkout with no built frontend and so never has a shell to hash.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, middleware
from server.middleware import (
    BodySizeLimitMiddleware,
    SecurityHeadersMiddleware,
    build_csp,
    shell_script_hashes,
)

SHELL_HTML = (
    "<!DOCTYPE html><html><head><title>Z</title></head>"
    '<body><script id="$tsr-stream-barrier">self.$_TSR=[];</script></body></html>'
)


@pytest.fixture
def built_shell(tmp_path: Path) -> Path:
    client = tmp_path / config.SPA_CLIENT_DIR
    client.mkdir(parents=True)
    (client / config.SPA_SHELL_NAME).write_text(SHELL_HTML, encoding="utf-8")
    return tmp_path


def _app(base_dir: Path) -> FastAPI:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware, base_dir=base_dir)

    @app.get("/api/probe")
    def probe():
        return {"ok": True}

    @app.get("/api/preset")
    def preset():
        from fastapi.responses import JSONResponse
        return JSONResponse({"ok": True}, headers={"Cache-Control": "public, max-age=60"})

    @app.get("/plain")
    def plain():
        return {"ok": True}

    return app


# --- static headers, against a minimal app -----------------------------------------------

def test_static_headers_present_on_an_api_response(tmp_path):
    res = TestClient(_app(tmp_path)).get("/api/probe")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert "geolocation=()" in res.headers["permissions-policy"]
    assert res.headers["cross-origin-opener-policy"] == "same-origin"


def test_cache_control_no_store_on_api_but_not_clobbering_an_existing_value(tmp_path):
    app_client = TestClient(_app(tmp_path))
    assert app_client.get("/api/probe").headers["cache-control"] == "no-store"
    # setdefault must not override a value the handler already set.
    assert app_client.get("/api/preset").headers["cache-control"] == "public, max-age=60"


def test_no_cache_control_forced_on_non_api_paths(tmp_path):
    res = TestClient(_app(tmp_path)).get("/plain")
    assert "cache-control" not in {k.lower() for k in res.headers.keys()} or \
        res.headers.get("cache-control") != "no-store"


def test_hsts_absent_by_default_and_present_when_enabled(tmp_path, monkeypatch):
    res = TestClient(_app(tmp_path)).get("/api/probe")
    assert "strict-transport-security" not in {k.lower() for k in res.headers}

    monkeypatch.setattr(config, "HSTS_ENABLED", True)
    res = TestClient(_app(tmp_path)).get("/api/probe")
    assert res.headers["strict-transport-security"].startswith("max-age=63072000")


def test_csp_mode_report_emits_report_only_header(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CSP_MODE", "report")
    res = TestClient(_app(tmp_path)).get("/api/probe")
    assert "content-security-policy-report-only" in {k.lower() for k in res.headers}
    assert "content-security-policy" not in {k.lower() for k in res.headers}


def test_csp_mode_enforce_emits_enforcing_header(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CSP_MODE", "enforce")
    res = TestClient(_app(tmp_path)).get("/api/probe")
    assert "content-security-policy" in {k.lower() for k in res.headers}
    assert "content-security-policy-report-only" not in {k.lower() for k in res.headers}


def test_csp_mode_off_emits_neither(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CSP_MODE", "off")
    res = TestClient(_app(tmp_path)).get("/api/probe")
    keys = {k.lower() for k in res.headers}
    assert "content-security-policy" not in keys
    assert "content-security-policy-report-only" not in keys


# --- the CSP string itself -----------------------------------------------------------------

def test_enforced_csp_contains_the_required_directives(built_shell):
    csp = build_csp(built_shell)
    assert "'wasm-unsafe-eval'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert any(tok.startswith("'sha256-") for tok in csp.split())


def test_shell_script_hashes_empty_with_no_built_shell(tmp_path):
    assert shell_script_hashes(tmp_path) == []
    csp = build_csp(tmp_path)
    assert "script-src 'self' 'wasm-unsafe-eval'" in csp
    assert "sha256-" not in csp


def test_shell_script_hashes_ignores_empty_scripts(tmp_path):
    client = tmp_path / config.SPA_CLIENT_DIR
    client.mkdir(parents=True)
    (client / config.SPA_SHELL_NAME).write_text(
        "<html><body><script></script><script>  </script></body></html>", encoding="utf-8")
    assert shell_script_hashes(tmp_path) == []


# --- RL7 layer 1: BodySizeLimitMiddleware ---------------------------------------------------

def _body_limit_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(BodySizeLimitMiddleware)

    @app.post("/api/echo")
    def echo():
        return {"ok": True}

    return app


def test_oversized_content_length_rejected_413(monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BODY_MAX_BYTES", 100)
    client = TestClient(_body_limit_app())
    res = client.post("/api/echo", content=b"x" * 200,
                       headers={"content-length": "200"})
    assert res.status_code == 413


def test_body_within_limit_passes_through(monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BODY_MAX_BYTES", 100)
    client = TestClient(_body_limit_app())
    res = client.post("/api/echo", content=b"x" * 10,
                       headers={"content-length": "10"})
    assert res.status_code == 200


# --- the docs gate (A11), against the real app ---------------------------------------------

def test_docs_are_not_reachable_anonymously():
    from server.main import app
    client = TestClient(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path
