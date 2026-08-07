"""O1 step 3: server/routers/messages.py's live push, now via server/pubsub.py instead of
looking CONNECTIONS up and sending directly.

test_a_live_recipient_receives_a_pushed_message exercises the real thing end-to-end (two
TestClient WebSocket connections, one HTTP send) against the default memory bus -- proof the
refactor is behaviour-preserving for the path every real user takes today. The unit tests
below pin _deliver_if_still_connected's specific guard (a second connection replacing the
first) without needing two real sockets. The last test proves the actual point of this step
against real Redis: a message "sent" by one worker reaches a socket a DIFFERENT worker holds.
"""

import asyncio
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db, pubsub
from server.routers import auth as auth_router
from server.routers import messages as messages_router


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(messages_router.router)
    return app


@pytest.fixture(autouse=True)
def _reset_pubsub():
    pubsub.reset_bus_for_tests()
    yield
    pubsub.reset_bus_for_tests()


def _register(app, username):
    c = TestClient(app)
    c.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    return dict(c.cookies)


def test_a_live_recipient_receives_a_pushed_message(app):
    alice_cookies = _register(app, "alice")
    bob_cookies = _register(app, "bob")

    bob_client = TestClient(app, cookies=bob_cookies)
    with bob_client.websocket_connect("/ws/messages") as bob_ws:
        alice_client = TestClient(app, cookies=alice_cookies)
        res = alice_client.post("/api/messages/send", json={
            "recipientUsername": "bob", "msgType": 0, "ciphertext": "hi bob"})
        assert res.status_code == 200

        frame = bob_ws.receive_json()
        assert frame["type"] == "message"
        assert frame["ciphertext"] == "hi bob"
        assert frame["senderUsername"] == "alice"


def test_sending_to_a_recipient_with_no_live_connection_does_not_raise(app):
    _register(app, "alice")
    alice_cookies = _register(app, "carol")
    _register(app, "dave")  # never connects
    client = TestClient(app, cookies=alice_cookies)
    res = client.post("/api/messages/send", json={
        "recipientUsername": "dave", "msgType": 0, "ciphertext": "hello"})
    assert res.status_code == 200


# --- RL7 layer 2: Pydantic bounds on SendRequest (ciphertext's own bound is D7's;
# tests/test_body_size_limit.py already covers it) ------------------------------------------

def test_oversized_recipient_username_is_rejected_422(app):
    alice_cookies = _register(app, "alice")
    _register(app, "bob")
    client = TestClient(app, cookies=alice_cookies)
    res = client.post("/api/messages/send", json={
        "recipientUsername": "b" * 25, "msgType": 0, "ciphertext": "hi"})
    assert res.status_code == 422


def test_out_of_range_msg_type_is_rejected_422(app):
    alice_cookies = _register(app, "alice")
    _register(app, "bob")
    client = TestClient(app, cookies=alice_cookies)
    res = client.post("/api/messages/send", json={
        "recipientUsername": "bob", "msgType": 2, "ciphertext": "hi"})
    assert res.status_code == 422


# --- RL8: inbound WS frame cap (app-level belt-and-suspenders check) ----------------------

def test_oversized_inbound_ws_frame_closes_the_connection(app):
    from starlette.websockets import WebSocketDisconnect
    bob_cookies = _register(app, "bob")
    client = TestClient(app, cookies=bob_cookies)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/messages") as ws:
            ws.send_text("x" * (config.MAX_WS_INBOUND_FRAME_BYTES + 1))
            ws.receive_text()
    assert exc_info.value.code == 1009


def test_ws_max_size_flag_is_wired_in_the_docker_and_bare_run_recipes():
    from pathlib import Path
    dockerfile = Path(__file__).resolve().parent.parent / "Dockerfile"
    runbook = Path(__file__).resolve().parent.parent / "docs" / "RUNBOOK.md"
    assert "--ws-max-size" in dockerfile.read_text(encoding="utf-8")
    assert "--ws-max-size" in runbook.read_text(encoding="utf-8")


# --- _deliver_if_still_connected's own guard, without needing two real sockets -----------

class _FakeWebSocket:
    def __init__(self):
        self.sent = []

    async def send_json(self, payload):
        self.sent.append(payload)


def test_deliver_sends_to_the_currently_registered_connection(monkeypatch):
    ws = _FakeWebSocket()
    monkeypatch.setitem(messages_router.CONNECTIONS, 42, ws)
    asyncio.run(messages_router._deliver_if_still_connected(ws, 42, {"x": 1}))
    assert ws.sent == [{"x": 1}]


def test_deliver_skips_a_connection_that_has_been_replaced(monkeypatch):
    stale_ws = _FakeWebSocket()
    new_ws = _FakeWebSocket()
    monkeypatch.setitem(messages_router.CONNECTIONS, 42, new_ws)  # a second tab took over
    asyncio.run(messages_router._deliver_if_still_connected(stale_ws, 42, {"x": 1}))
    assert stale_ws.sent == []


def test_deliver_swallows_a_send_failure(monkeypatch):
    class _Boom:
        async def send_json(self, payload):
            raise RuntimeError("socket closed")

    ws = _Boom()
    monkeypatch.setitem(messages_router.CONNECTIONS, 42, ws)
    asyncio.run(messages_router._deliver_if_still_connected(ws, 42, {"x": 1}))  # must not raise


# --- The actual point of O1 step 3: cross-worker delivery over real Redis ----------------

def test_a_message_published_by_another_worker_reaches_this_workers_connection(monkeypatch):
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")
    monkeypatch.setattr(pubsub.config, "STATE_BACKEND", "redis")
    monkeypatch.setattr(pubsub.config, "REDIS_URL", url)

    async def run():
        ws = _FakeWebSocket()
        messages_router.CONNECTIONS[99] = ws
        channel = "messages:99"

        async def _deliver(payload):
            await messages_router._deliver_if_still_connected(ws, 99, payload)

        # "worker B" (this process) subscribes via the real code path.
        await pubsub.bus().subscribe(channel, _deliver)

        # "worker A": independent Bus instance on the same Redis, standing in for the
        # process that actually handled the sender's POST /api/messages/send.
        worker_a = pubsub._RedisBus(url)
        try:
            await worker_a.publish(channel, {"type": "message", "ciphertext": "cross-worker"})
            for _ in range(50):
                if ws.sent:
                    break
                await asyncio.sleep(0.05)
        finally:
            if worker_a._listen_task is not None:
                worker_a._listen_task.cancel()
            del messages_router.CONNECTIONS[99]

        assert ws.sent == [{"type": "message", "ciphertext": "cross-worker"}]

    asyncio.run(run())
