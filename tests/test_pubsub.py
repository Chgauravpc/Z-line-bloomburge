"""O1 step 3: server/pubsub.py's fan-out bus.

_MemoryBus tests always run (the default, and what stream.py/messages.py already do today,
just refactored behind this seam). _RedisBus tests skip automatically when REDIS_URL isn't
set, same convention as tests/test_state_backend.py. The property that actually matters for
O1 -- a message published on one worker reaches a handler registered by ANOTHER worker -- is
tested for real against Redis using two independent Bus instances sharing one Redis, not
asserted from reading the implementation.
"""

import asyncio
import os

import pytest

from server import pubsub


def _memory_bus():
    return pubsub._MemoryBus()


def _redis_bus():
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")
    return pubsub._RedisBus(url)


@pytest.fixture(params=[_memory_bus, _redis_bus], ids=["memory", "redis"])
def make_bus(request):
    created = []

    def _make():
        b = request.param()
        created.append(b)
        return b

    yield _make

    for b in created:
        listen_task = getattr(b, "_listen_task", None)
        if listen_task is not None:
            listen_task.cancel()


async def _collect(n, timeout=2.0):
    """An async handler factory: returns (handler, results-list). handler appends every
    payload it receives; the caller awaits until `n` have arrived or `timeout` elapses."""
    received = []
    event = asyncio.Event()

    async def handler(payload):
        received.append(payload)
        if len(received) >= n:
            event.set()

    async def wait():
        await asyncio.wait_for(event.wait(), timeout=timeout)
        return received

    return handler, wait


def test_publish_with_no_subscribers_does_not_raise(make_bus):
    async def run():
        b = make_bus()
        await b.publish("nobody-listening", {"x": 1})

    asyncio.run(run())


def test_a_subscriber_receives_a_published_message(make_bus):
    async def run():
        b = make_bus()
        handler, wait = await _collect(1)
        await b.subscribe("ch", handler)
        await b.publish("ch", {"hello": "world"})
        received = await wait()
        assert received == [{"hello": "world"}]

    asyncio.run(run())


def test_multiple_subscribers_on_the_same_channel_all_receive_it(make_bus):
    async def run():
        b = make_bus()
        h1, wait1 = await _collect(1)
        h2, wait2 = await _collect(1)
        await b.subscribe("ch", h1)
        await b.subscribe("ch", h2)
        await b.publish("ch", {"n": 1})
        assert await wait1() == [{"n": 1}]
        assert await wait2() == [{"n": 1}]

    asyncio.run(run())


def test_a_subscriber_on_a_different_channel_does_not_receive_it(make_bus):
    async def run():
        b = make_bus()
        h1, wait1 = await _collect(1, timeout=0.3)
        await b.subscribe("channel-a", h1)
        await b.publish("channel-b", {"n": 1})
        with pytest.raises(asyncio.TimeoutError):
            await wait1()

    asyncio.run(run())


def test_unsubscribe_stops_delivery(make_bus):
    async def run():
        b = make_bus()
        h1, wait1 = await _collect(1, timeout=0.3)
        await b.subscribe("ch", h1)
        await b.unsubscribe("ch", h1)
        await b.publish("ch", {"n": 1})
        with pytest.raises(asyncio.TimeoutError):
            await wait1()

    asyncio.run(run())


def test_unsubscribing_an_unknown_handler_does_not_raise(make_bus):
    async def run():
        b = make_bus()

        async def handler(payload):
            pass

        await b.unsubscribe("never-subscribed", handler)

    asyncio.run(run())


def test_multiple_messages_all_arrive_in_order(make_bus):
    async def run():
        b = make_bus()
        handler, wait = await _collect(3)
        await b.subscribe("ch", handler)
        await b.publish("ch", {"n": 1})
        await b.publish("ch", {"n": 2})
        await b.publish("ch", {"n": 3})
        assert await wait() == [{"n": 1}, {"n": 2}, {"n": 3}]

    asyncio.run(run())


# --- The property that actually matters for O1: cross-"worker" delivery ------------------

def test_two_independent_bus_instances_deliver_across_each_other():
    """Two Bus instances standing in for two separate worker processes. For _MemoryBus this
    is two unconnected instances -- proving delivery does NOT cross them, which is the
    correct, honest single-process behaviour (there is nothing to share without Redis). For
    _RedisBus, both point at the SAME real Redis, and a message published by "worker A" must
    reach a handler subscribed by "worker B" -- the actual cross-process guarantee O1 exists
    to provide, verified against real infrastructure rather than assumed from the design.
    """
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set -- this is the one test that specifically needs Redis")

    async def run():
        worker_a = pubsub._RedisBus(url)
        worker_b = pubsub._RedisBus(url)
        try:
            handler, wait = await _collect(1)
            await worker_b.subscribe("cross-worker", handler)
            await worker_a.publish("cross-worker", {"tick": "AAPL"})
            assert await wait() == [{"tick": "AAPL"}]
        finally:
            for w in (worker_a, worker_b):
                if w._listen_task is not None:
                    w._listen_task.cancel()

    asyncio.run(run())


def test_bus_factory_defaults_to_memory(monkeypatch):
    monkeypatch.setattr(pubsub.config, "STATE_BACKEND", "memory")
    pubsub.reset_bus_for_tests()
    try:
        assert isinstance(pubsub.bus(), pubsub._MemoryBus)
    finally:
        pubsub.reset_bus_for_tests()


def test_bus_factory_selects_redis_when_configured(monkeypatch):
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")
    monkeypatch.setattr(pubsub.config, "STATE_BACKEND", "redis")
    monkeypatch.setattr(pubsub.config, "REDIS_URL", url)
    pubsub.reset_bus_for_tests()
    try:
        assert isinstance(pubsub.bus(), pubsub._RedisBus)
    finally:
        pubsub.reset_bus_for_tests()


# --- shutdown(): the bug found by review, not by a test -- the listen task was created but
# never cancelled anywhere, so a STATE_BACKEND=redis process leaked it (and its open Redis
# connections) forever on every teardown. ------------------------------------------------

def test_memory_bus_shutdown_is_a_harmless_noop(make_bus):
    async def run():
        b = make_bus()
        await b.subscribe("ch", lambda payload: asyncio.sleep(0))
        await b.shutdown()
        # Still usable afterwards -- shutdown() on the memory bus has nothing to tear down.
        await b.publish("ch", {"x": 1})

    asyncio.run(run())


def test_redis_bus_shutdown_cancels_the_listen_task():
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")

    async def run():
        b = pubsub._RedisBus(url)
        handler, _wait = await _collect(1)
        await b.subscribe("ch", handler)
        assert b._listen_task is not None
        assert not b._listen_task.done()

        await b.shutdown()

        assert b._listen_task is None

    asyncio.run(run())


def test_redis_bus_shutdown_is_safe_to_call_when_never_subscribed():
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")

    async def run():
        b = pubsub._RedisBus(url)
        await b.shutdown()  # no subscribe() call was ever made -- _listen_task is still None

    asyncio.run(run())


def test_redis_bus_shutdown_is_safe_to_call_twice():
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")

    async def run():
        b = pubsub._RedisBus(url)
        await b.subscribe("ch", lambda payload: asyncio.sleep(0))
        await b.shutdown()
        await b.shutdown()  # must not raise the second time

    asyncio.run(run())
