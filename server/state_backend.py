"""O1: the seam between call sites (server/cache.py, server/modeling/store.py) and where their
data actually lives.

The design goal, stated once here rather than at every call site: `cache.get(...)`,
`store.put(...)`, etc. do not change AT ALL. Only what is behind them can be swapped from a
single-process dict to Redis via `STATE_BACKEND=redis` + `REDIS_URL`, so a `cache.set()` on one
worker becomes visible to a `cache.get()` on another -- the root cause `docs/RUNBOOK.md` §9
documents under "`--workers 1` is not a placeholder".

Two backends behind one interface:
  - `_MemoryKV` (default): byte-for-byte what `cache.py`/`modeling/store.py` already did before
    this existed -- a plain process-local dict with lazy TTL expiry on read. Nothing changes
    for local dev or a genuinely single-instance deployment.
  - `_RedisKV`: real cross-process storage. A deliberate, separate decision to turn on -- see
    `config.STATE_BACKEND`'s own comment.

Not a database: four operations (`get`/`set`/`delete`/`keys`), matching exactly what
`TTLCache` and `TTLStore` already needed between them -- `keys(prefix)` is what lets
`TTLStore`'s oldest-first eviction (a dynamic, per-token key set, unlike `cache.py`'s handful of
fixed keys) find every live entry to compare, on either backend.

**A measured limitation, stated rather than hidden:** `server/main.py`'s background sweep
loops (`refresh_quotes`, `_sweep`, ...) are `async def` functions that call `cache.get`/`set`
directly, un-wrapped in `asyncio.to_thread` -- fine when the backend is an in-process dict
(near-instant), but a `_RedisKV` call from inside one of those coroutines blocks the event loop
for that network round-trip rather than yielding it. Every *route handler* that reads the cache
is a plain `def`, which FastAPI already runs in a thread pool (the same reason `get_db()`'s
synchronous SQLite calls are safe there), so this only matters for the background loops. Left
as-is deliberately: wrapping the network calls in the async loops in `asyncio.to_thread` would
touch every one of those call sites, which is exactly the blast radius this module exists to
avoid, and a same-network Redis round-trip is sub-millisecond in practice. Revisit if a real
multi-instance deployment measures otherwise -- don't pre-emptively refactor an unmeasured cost.
"""

import pickle
import time
from typing import Any, Protocol

from server import config


class KVBackend(Protocol):
    def get(self, key: str) -> Any: ...
    def set(self, key: str, value: Any, ttl: float | None = None) -> None: ...
    def delete(self, key: str) -> None: ...
    def keys(self, prefix: str) -> list[str]:
        """Every live (non-expired) key starting with `prefix`. Used only by TTLStore's
        oldest-first eviction, which has no fixed key set to check directly, unlike
        TTLCache's small handful of sweep keys."""
        ...


class _MemoryKV:
    """The default. Byte-for-byte what cache.py/modeling/store.py's own dicts did before this
    module existed: TTL enforced lazily on read, never a background sweep -- the call sites
    already did their own reaping (TTLStore._reap) or never needed to (TTLCache's fixed keys
    are simply overwritten on the next sweep, not expired)."""

    def __init__(self):
        self._data: dict[str, tuple[float | None, Any]] = {}  # key -> (expires_at, value)

    def _live(self, key: str) -> Any:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at is not None and expires_at <= time.time():
            self._data.pop(key, None)
            return None
        return value

    def get(self, key: str) -> Any:
        return self._live(key)

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        expires_at = time.time() + ttl if ttl is not None else None
        self._data[key] = (expires_at, value)

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def keys(self, prefix: str) -> list[str]:
        return [k for k in list(self._data) if k.startswith(prefix) and self._live(k) is not None]


class _RedisKV:
    """STATE_BACKEND=redis. Values are pickled rather than JSON-encoded: TTLStore's values
    today are arbitrary Python objects (parsed uploads, openpyxl workbooks-in-progress), not
    just JSON-safe types. Pickling here is safe because REDIS_URL points at operator-controlled
    infrastructure, not user input -- the same trust boundary this codebase already draws
    around zlcg.db itself; nothing here ever pickles or unpickles a value that originated
    from an untrusted caller without first passing through this codebase's own validation."""

    def __init__(self, url: str):
        import redis  # imported lazily: only needed when this backend is actually selected,
                      # so a `memory`-backend dev checkout never has to have it running.
        # decode_responses=False (also the client default) -- pickle needs the raw bytes
        # back, not a decoded str, and a client that decoded a pickle payload as UTF-8 would
        # corrupt it.
        self._client = redis.Redis.from_url(url, decode_responses=False)

    def get(self, key: str) -> Any:
        raw = self._client.get(key)
        if raw is None:
            return None
        # redis-py's return type is a broad union across all its overloads; this client is
        # always constructed with decode_responses=False, so a real response here is always
        # bytes -- stated as an assert rather than silenced, since a str would mean something
        # is genuinely wrong (a differently-configured client), not a type-checker false
        # positive to suppress.
        assert isinstance(raw, (bytes, bytearray))
        return pickle.loads(raw)

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        raw = pickle.dumps(value)
        if ttl is not None:
            # px (milliseconds), not ex (whole seconds) -- Redis's second-granularity EX
            # floors any sub-second ttl up to a full second, which is wrong regardless of
            # whether a real caller ever passes one: found live by tests/test_state_backend.py
            # exercising this against a real Redis instance, not assumed correct from reading
            # the client's docstring.
            self._client.set(key, raw, px=max(1, int(ttl * 1000)))
        else:
            self._client.set(key, raw)

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def keys(self, prefix: str) -> list[str]:
        # SCAN, not KEYS -- KEYS blocks the whole Redis instance on a large keyspace; SCAN
        # walks it incrementally. Fine at the scale these stores are bounded to (tens to a
        # few hundred entries, config.MODELING_STORE_MAX_ENTRIES / ANALYSIS_STORE_MAX_ENTRIES).
        prefix_bytes = (prefix + "*").encode()
        return [k.decode() for k in self._client.scan_iter(match=prefix_bytes)]


_backend: KVBackend | None = None


def kv_backend() -> KVBackend:
    """Process-wide singleton, resolved once and reused -- a fresh Redis connection per call
    would defeat the point of a connection pool `redis.Redis` already keeps internally."""
    global _backend
    if _backend is None:
        if config.STATE_BACKEND == "redis":
            _backend = _RedisKV(config.REDIS_URL)
        else:
            _backend = _MemoryKV()
    return _backend


def reset_backend_for_tests() -> None:
    """Test-only: drop the singleton so the next kv_backend() call re-reads config.STATE_BACKEND
    (e.g. after a test monkeypatches it) instead of returning whatever backend an earlier test
    already resolved and cached."""
    global _backend
    _backend = None
