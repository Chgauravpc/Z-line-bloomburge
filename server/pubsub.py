"""O1 step 3: the fan-out bus behind the two WebSocket registries (server/routers/stream.py's
CLIENTS, server/routers/messages.py's CONNECTIONS).

A live socket is bound to the process holding its TCP connection -- it can never be "moved" to
another process, so `state_backend.KVBackend` (shared storage) is the wrong tool here. The fix
is publish/subscribe as a fan-out bus: each worker keeps its own local registry exactly as
before; this module is only how a tick (or a direct message) observed by ONE worker reaches
sockets held by every OTHER worker.

Two implementations behind one interface, selected the same way `state_backend.kv_backend()`
picks between `_MemoryKV`/`_RedisKV` -- `config.STATE_BACKEND`, so the two seams move together
rather than risking one flipped without the other:

- `_MemoryBus` (default): a single process, so "publish, fan out to every worker" and "call
  the local handler directly" are the same operation. `publish()` calls every subscribed
  handler on THIS channel synchronously, in-process -- no behaviour change from what
  `stream.broadcast_loop` and `messages.send_message` already did before this existed.
- `_RedisBus`: real cross-process fan-out over Redis pub/sub. `publish()` sends to a Redis
  channel; every subscribing worker -- INCLUDING the publisher itself -- receives it back over
  its own subscription and runs the exact same local handler `_MemoryBus` would have called
  directly. That symmetry (the publisher is also a subscriber) is deliberate: it means the
  code path handling a message is identical regardless of which worker happened to publish it,
  so there is only one delivery path to test, not two.

Uses `redis.asyncio`, a separate client from `state_backend._RedisKV`'s synchronous one --
pub/sub is inherently a long-lived listen loop, which belongs on an asyncio task, not a
thread-pool-offloaded blocking call.
"""

import asyncio
import contextlib
import json
import logging
from typing import Any, Awaitable, Callable, Protocol

from server import config

log = logging.getLogger("zlcg.pubsub")

Handler = Callable[[dict], Awaitable[None]]


class Bus(Protocol):
    async def subscribe(self, channel: str, handler: Handler) -> None: ...
    async def unsubscribe(self, channel: str, handler: Handler) -> None: ...
    async def publish(self, channel: str, message: dict) -> None: ...
    async def shutdown(self) -> None:
        """Called once, at process shutdown (server/main.py's lifespan). _MemoryBus has
        nothing to clean up -- no background task, no network connection -- but every Bus
        implementation gets this method so main.py can call it unconditionally rather than
        branching on which backend is active."""
        ...


class _MemoryBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Handler]] = {}

    async def subscribe(self, channel: str, handler: Handler) -> None:
        self._subscribers.setdefault(channel, []).append(handler)

    async def unsubscribe(self, channel: str, handler: Handler) -> None:
        handlers = self._subscribers.get(channel)
        if handlers and handler in handlers:
            handlers.remove(handler)
            if not handlers:
                del self._subscribers[channel]

    async def publish(self, channel: str, message: dict) -> None:
        for handler in list(self._subscribers.get(channel, [])):
            await handler(message)

    async def shutdown(self) -> None:
        pass


class _RedisBus:
    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis  # lazy: only needed when this bus is selected
        self._client = aioredis.from_url(url)
        self._pubsub = self._client.pubsub()
        self._subscribers: dict[str, list[Handler]] = {}
        self._listen_task: asyncio.Task | None = None

    async def _listen(self) -> None:
        # get_message polling (rather than `async for ... in self._pubsub.listen()`) so a
        # channel with zero current subscribers -- entirely possible between an unsubscribe
        # and the next subscribe -- doesn't block this loop waiting on a generator that has
        # nothing to yield; timeout=None would, `listen()`'s own generator does not expose a
        # per-iteration timeout at all.
        while True:
            try:
                message = await self._pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=1.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("pubsub listen loop error -- continuing")
                await asyncio.sleep(1.0)
                continue
            if message is None:
                continue
            channel = message["channel"]
            if isinstance(channel, bytes):
                channel = channel.decode()
            try:
                payload = json.loads(message["data"])
            except Exception:
                log.warning("pubsub: undecodable message on %r", channel)
                continue
            for handler in list(self._subscribers.get(channel, [])):
                try:
                    await handler(payload)
                except Exception:
                    log.exception("pubsub handler raised for channel %r", channel)

    def _ensure_listening(self) -> None:
        if self._listen_task is None or self._listen_task.done():
            self._listen_task = asyncio.create_task(self._listen())

    async def subscribe(self, channel: str, handler: Handler) -> None:
        is_new_channel = channel not in self._subscribers
        self._subscribers.setdefault(channel, []).append(handler)
        if is_new_channel:
            await self._pubsub.subscribe(channel)
        self._ensure_listening()

    async def unsubscribe(self, channel: str, handler: Handler) -> None:
        handlers = self._subscribers.get(channel)
        if not handlers or handler not in handlers:
            return
        handlers.remove(handler)
        if not handlers:
            del self._subscribers[channel]
            await self._pubsub.unsubscribe(channel)

    async def publish(self, channel: str, message: dict) -> None:
        await self._client.publish(channel, json.dumps(message))

    async def shutdown(self) -> None:
        """Cancels the background listen task and closes both the pubsub subscription and
        the underlying client connection. Found missing by direct review, not by a test --
        the task was created (in _ensure_listening) but nothing anywhere ever cancelled it, so
        a `STATE_BACKEND=redis` process leaked one running task (and its open connections)
        every time this bus was torn down, e.g. between test runs reusing the same event loop,
        or on a real process restart racing a still-in-flight get_message() call."""
        if self._listen_task is not None:
            self._listen_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listen_task
            self._listen_task = None
        # aclose(), not the deprecated close() (redis-py 5.0.1+) -- close() still works today
        # but warns, and this is new code with no reason to start already-deprecated.
        with contextlib.suppress(Exception):
            await self._pubsub.aclose()
        with contextlib.suppress(Exception):
            await self._client.aclose()


_bus: Any = None


def bus() -> Bus:
    """Process-wide singleton, same convention as state_backend.kv_backend()."""
    global _bus
    if _bus is None:
        _bus = _RedisBus(config.REDIS_URL) if config.STATE_BACKEND == "redis" else _MemoryBus()
    return _bus


def reset_bus_for_tests() -> None:
    global _bus
    _bus = None
