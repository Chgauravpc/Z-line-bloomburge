"""Tests for server/spa.py -- FastAPI serving the built React client.

The point of serving the frontend from the API process is that there is one origin, so the
session cookie and the `/ws` upgrade need no CORS. The risk that buys is a catch-all route:
it must claim every *client* path without ever answering for the API, or a misspelled
endpoint comes back as a 200 page and the frontend has no way to tell it failed.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, spa

SHELL_HTML = "<!DOCTYPE html><html><head><title>Z Terminal</title></head><body></body></html>"


@pytest.fixture
def built(tmp_path: Path) -> Path:
    """A base dir containing a client build, laid out the way `npm run build` emits one."""
    client = tmp_path / config.SPA_CLIENT_DIR
    (client / "assets").mkdir(parents=True)
    (client / config.SPA_SHELL_NAME).write_text(SHELL_HTML, encoding="utf-8")
    (client / "assets" / "index-abc123.js").write_text("export default 1;\n", encoding="utf-8")
    (client / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    return tmp_path


def make_app(base_dir: Path) -> tuple[FastAPI, bool]:
    app = FastAPI()

    @app.get("/api/econ")
    def econ():
        return {"yields": []}

    mounted = spa.mount(app, base_dir)
    return app, mounted


# --- no build present -------------------------------------------------------------------

def test_no_build_means_no_mount(tmp_path):
    _, mounted = make_app(tmp_path)
    assert mounted is False
    assert spa.available(tmp_path) is False


def test_api_still_serves_without_a_frontend(tmp_path):
    app, _ = make_app(tmp_path)
    assert TestClient(app).get("/api/econ").status_code == 200


# --- build present ----------------------------------------------------------------------

def test_root_serves_the_shell(built):
    app, mounted = make_app(built)
    assert mounted is True
    res = TestClient(app).get("/")
    assert res.status_code == 200
    assert "Z Terminal" in res.text
    assert res.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("path", ["/model", "/company/AAPL", "/econ", "/deep/unknown/route"])
def test_client_routes_all_get_the_shell(built, path):
    """The router runs in the browser, so the server cannot know which paths are real."""
    res = TestClient(app=make_app(built)[0]).get(path)
    assert res.status_code == 200
    assert "Z Terminal" in res.text


def test_the_shell_is_never_cached(built):
    """It names the hashed bundles; a cached copy points at files the next build deleted."""
    res = TestClient(make_app(built)[0]).get("/")
    assert res.headers["cache-control"] == "no-cache"


def test_assets_are_served_and_cached_hard(built):
    client = TestClient(make_app(built)[0])
    res = client.get("/assets/index-abc123.js")
    assert res.status_code == 200
    assert "export default 1;" in res.text

    # Reached through the catch-all rather than the /assets mount, the same file still
    # answers -- and either way a hashed name is safe to pin.
    assert client.get("/favicon.ico").headers["cache-control"] == spa.IMMUTABLE


def test_the_api_keeps_its_own_routes(built):
    assert TestClient(make_app(built)[0]).get("/api/econ").json() == {"yields": []}


@pytest.mark.parametrize("path", ["/api/nope", "/api/model/typo", "/ws/quotes", "/vendor/olm.js"])
def test_unknown_api_paths_404_rather_than_returning_the_page(built, path):
    """A 200 page here would read to the frontend as success and parse as JSON garbage."""
    res = TestClient(make_app(built)[0]).get(path)
    assert res.status_code == 404
    assert "Z Terminal" not in res.text


@pytest.mark.parametrize("path", [
    "../outside.txt",
    "assets/../../outside.txt",
    "assets/../../../outside.txt",
    "..%2Foutside.txt",
])
def test_paths_cannot_escape_the_client_directory(built, path):
    """Tested against _resolve directly: an HTTP client normalises `..` out of the URL
    before it is sent, so going through TestClient would prove nothing about the guard."""
    (built / "outside.txt").write_text("SECRET", encoding="utf-8")
    assert spa._resolve(built / config.SPA_CLIENT_DIR, path) is None


def test_a_path_that_only_looks_like_an_escape_still_resolves(built):
    root = built / config.SPA_CLIENT_DIR
    assert spa._resolve(root, "assets/../favicon.ico") == (root / "favicon.ico").resolve()


def test_a_directory_is_not_mistaken_for_a_file(built):
    """`/assets` names a directory; it is not a file to stream, so it falls to the shell."""
    res = TestClient(make_app(built)[0]).get("/assets")
    assert res.status_code == 200
    assert "Z Terminal" in res.text


def test_the_shell_is_not_reachable_by_its_own_filename_as_an_asset(built):
    """Reaching it directly should still be the page, with the page's no-cache headers."""
    res = TestClient(make_app(built)[0]).get(f"/{config.SPA_SHELL_NAME}")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-cache"
