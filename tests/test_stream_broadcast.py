"""O1 step 3: server/routers/stream.py's broadcast_loop, now publishing through
server/pubsub.py instead of delivering to CLIENTS directly.

Against the default memory bus this must be an exact behaviour-preserving refactor: a tick
observed by stream_client.LIVE/DIRTY still reaches every open /ws/quotes socket, one
broadcast_loop iteration after it lands. A second test proves the actual point of this step --
against a real Redis bus, a tick "published" from one Bus instance (standing in for another
worker) reaches a socket THIS process holds, via stream.broadcast_loop's own subscription.
"""

import asyncio
import os

import pytest

from server import pubsub, stream_client
from server.routers import stream


class _FakeWebSocket:
    """Just enough of Starlette's WebSocket surface for _send_or_drop/_deliver_to_local_clients:
    records every JSON payload sent to it."""

    def __init__(self):
        self.sent: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch):
    """CLIENTS, LIVE and DIRTY are all process-global singletons shared with the rest of the
    suite -- swap in fresh ones for the duration of each test here, and reset the pubsub
    singleton too so this file's STATE_BACKEND monkeypatching (see the redis test below)
    never leaks into another test module."""
    monkeypatch.setattr(stream, "CLIENTS", set())
    monkeypatch.setattr(stream_client, "LIVE", {})
    monkeypatch.setattr(stream_client, "DIRTY", set())
    pubsub.reset_bus_for_tests()
    yield
    pubsub.reset_bus_for_tests()


async def _one_broadcast_cycle():
    """Runs exactly the body of broadcast_loop's while-loop once, without the infinite loop
    or the sleep -- subscribes, then does one publish if DIRTY is non-empty."""
    await pubsub.bus().subscribe(stream.BROADCAST_CHANNEL, stream._deliver_to_local_clients)
    if not stream_client.DIRTY:
        return
    syms = list(stream_client.DIRTY)
    stream_client.DIRTY.clear()
    live = stream_client.LIVE
    payload = {"type": "q", "d": {s: [live[s]["p"], live[s].get("chg", 0.0)] for s in syms if s in live}}
    if not payload["d"]:
        return
    await pubsub.bus().publish(stream.BROADCAST_CHANNEL, payload)


def test_a_dirty_tick_reaches_every_local_client_via_the_memory_bus():
    async def run():
        ws1, ws2 = _FakeWebSocket(), _FakeWebSocket()
        stream.CLIENTS.add(ws1)
        stream.CLIENTS.add(ws2)
        stream_client.LIVE["AAPL"] = {"p": 150.0, "chg": 1.5}
        stream_client.DIRTY.add("AAPL")

        await _one_broadcast_cycle()

        for ws in (ws1, ws2):
            assert ws.sent == [{"type": "q", "d": {"AAPL": [150.0, 1.5]}}]

    asyncio.run(run())


def test_no_dirty_symbols_means_no_publish():
    async def run():
        ws = _FakeWebSocket()
        stream.CLIENTS.add(ws)
        # DIRTY left empty.
        await _one_broadcast_cycle()
        assert ws.sent == []

    asyncio.run(run())


def test_no_local_clients_does_not_raise_and_still_clears_dirty():
    async def run():
        stream_client.LIVE["AAPL"] = {"p": 1.0, "chg": 0.0}
        stream_client.DIRTY.add("AAPL")
        await _one_broadcast_cycle()  # no CLIENTS at all -- must not raise
        assert stream_client.DIRTY == set()

    asyncio.run(run())


def test_a_symbol_missing_from_live_is_silently_skipped():
    async def run():
        ws = _FakeWebSocket()
        stream.CLIENTS.add(ws)
        stream_client.DIRTY.add("GHOST")  # never landed in LIVE
        await _one_broadcast_cycle()
        assert ws.sent == []

    asyncio.run(run())


def test_a_tick_published_by_another_worker_reaches_this_workers_local_clients(monkeypatch):
    """The actual point of O1 step 3, against real Redis: "worker B" (this process)
    subscribes via broadcast_loop's own channel/handler; "worker A" is an independent Bus
    instance that never touches this process's CLIENTS directly. A tick worker A publishes
    must still land on the socket worker B is holding.
    """
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")
    monkeypatch.setattr(pubsub.config, "STATE_BACKEND", "redis")
    monkeypatch.setattr(pubsub.config, "REDIS_URL", url)

    async def run():
        ws = _FakeWebSocket()
        stream.CLIENTS.add(ws)
        # "worker B" subscribes via the real code path.
        await pubsub.bus().subscribe(stream.BROADCAST_CHANNEL, stream._deliver_to_local_clients)

        # "worker A": an independent Bus instance pointed at the same Redis, never touching
        # this process's CLIENTS -- standing in for a tick observed on another process.
        worker_a = pubsub._RedisBus(url)
        try:
            await worker_a.publish(stream.BROADCAST_CHANNEL, {"type": "q", "d": {"MSFT": [400.0, 2.0]}})
            for _ in range(50):
                if ws.sent:
                    break
                await asyncio.sleep(0.05)
        finally:
            if worker_a._listen_task is not None:
                worker_a._listen_task.cancel()

        assert ws.sent == [{"type": "q", "d": {"MSFT": [400.0, 2.0]}}]

    asyncio.run(run())
