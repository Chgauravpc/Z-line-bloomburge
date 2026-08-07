"""D7 (2.8): server/middleware.py's BodySizeLimitMiddleware, and the ciphertext length cap
on server/routers/messages.py's SendRequest. Two layers of one fix -- see that file's
docstring for why neither alone is enough.
"""

import asyncio

import pytest
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.testclient import TestClient

from server import config, db
from server.middleware import BodySizeLimitMiddleware
from server.routers import auth as auth_router
from server.routers import messages as messages_router


# --- the middleware, against a minimal app (same style as test_security_headers.py) ------

def _probe_app(max_bytes, reached=None):
    app = FastAPI()
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_bytes)

    @app.post("/api/probe")
    async def probe(request: Request):
        if reached is not None:
            reached.append(True)
        body = await request.body()
        return {"received": len(body)}

    @app.websocket("/ws/probe")
    async def ws_probe(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_json({"ok": True})
        

    return app


def test_a_body_within_the_cap_passes_through():
    res = TestClient(_probe_app(max_bytes=1024)).post("/api/probe", content=b"hello")
    assert res.status_code == 200
    assert res.json() == {"received": 5}


def test_an_oversized_body_is_refused_before_the_route_ever_runs():
    reached = []
    res = TestClient(_probe_app(max_bytes=10, reached=reached)).post(
        "/api/probe", content=b"x" * 20)
    assert res.status_code == 413
    assert reached == [], "the route must never execute once Content-Length exceeds the cap"


def test_websocket_scopes_pass_through_untouched():
    with TestClient(_probe_app(max_bytes=10)).websocket_connect("/ws/probe") as ws:
        assert ws.receive_json() == {"ok": True}


# --- the rarer path: no Content-Length at all, driven at the ASGI level directly ---------
# httpx (what TestClient uses) always sets Content-Length for a plain bytes body, so there's
# no reliable way to exercise the chunked/no-Content-Length backstop through TestClient --
# driving the middleware's __call__ by hand is what actually proves this path works.

class _EchoApp:
    """Drains `receive()` the way a real route eventually would -- this is what lets the
    wrapped receive's own running-total check fire."""

    async def __call__(self, scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body", False):
                break


def _drive(chunks, max_bytes):
    middleware = BodySizeLimitMiddleware(_EchoApp(), max_bytes=max_bytes)
    remaining = list(chunks)

    async def receive():
        if remaining:
            body = remaining.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(remaining)}
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    scope = {"type": "http", "headers": []}  # no content-length, on purpose
    return middleware(scope, receive, send)


def test_no_content_length_header_is_still_capped_by_the_running_total():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_drive([b"a" * 8, b"a" * 8], max_bytes=10))  # 16 bytes, cap is 10
    assert exc.value.status_code == 413


def test_no_content_length_header_under_the_cap_is_never_flagged():
    # Should complete without raising -- two 4-byte chunks, well under a 10-byte cap.
    asyncio.run(_drive([b"a" * 4, b"a" * 4], max_bytes=10))


# --- the ciphertext field cap, against the real routers -----------------------------------

@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(messages_router.router)
    return app


def _register(app, username):
    c = TestClient(app)
    res = c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    assert res.status_code == 200
    return dict(c.cookies)


def test_ciphertext_over_the_cap_is_refused(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    _register(app, "bob")
    oversized = "x" * (config.MAX_MESSAGE_CIPHERTEXT_BYTES + 1)
    res = alice.post("/api/messages/send", json={
        "recipientUsername": "bob", "msgType": 0, "ciphertext": oversized})
    assert res.status_code == 422


def test_ciphertext_exactly_at_the_cap_is_accepted(app):
    alice = TestClient(app, cookies=_register(app, "alice"))
    _register(app, "bob")
    at_cap = "x" * config.MAX_MESSAGE_CIPHERTEXT_BYTES
    res = alice.post("/api/messages/send", json={
        "recipientUsername": "bob", "msgType": 0, "ciphertext": at_cap})
    assert res.status_code == 200