"""O1: server/state_backend.py's KVBackend seam.

_MemoryKV tests always run (the default backend, and the one every existing cache.py/
modeling/store.py test already exercises indirectly). _RedisKV tests are parametrized
alongside it and skip automatically when REDIS_URL isn't set in the test environment -- CI can
run a redis service container for this job; local dev without Redis running still gets full
coverage of the default path. Set REDIS_URL to run them locally, e.g.:
    REDIS_URL=redis://localhost:6379/15 pytest -q tests/test_state_backend.py
(database 15, not 0, so a local test run never collides with anything else using that Redis.)
"""

import os
import time

import pytest

from server import state_backend


def _memory():
    return state_backend._MemoryKV()


def _redis():
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set -- skipping the Redis-backed parametrization")
    backend = state_backend._RedisKV(url)
    backend._client.flushdb()
    return backend


BACKENDS = [_memory, _redis]
BACKEND_IDS = ["memory", "redis"]


@pytest.fixture(params=BACKENDS, ids=BACKEND_IDS)
def backend(request):
    return request.param()


def test_get_returns_none_for_a_missing_key(backend):
    assert backend.get("nope") is None


def test_set_then_get_round_trips(backend):
    backend.set("k", {"a": 1, "b": [1, 2, 3]})
    assert backend.get("k") == {"a": 1, "b": [1, 2, 3]}


def test_set_overwrites(backend):
    backend.set("k", "first")
    backend.set("k", "second")
    assert backend.get("k") == "second"


def test_delete_removes_the_key(backend):
    backend.set("k", "v")
    backend.delete("k")
    assert backend.get("k") is None


def test_delete_of_a_missing_key_does_not_raise(backend):
    backend.delete("never-existed")


def test_ttl_expiry(backend):
    backend.set("k", "v", ttl=0.05)
    assert backend.get("k") == "v"
    time.sleep(0.2)
    assert backend.get("k") is None


def test_no_ttl_means_no_expiry(backend):
    backend.set("k", "v")
    time.sleep(0.1)
    assert backend.get("k") == "v"


def test_keys_returns_only_matching_prefix(backend):
    backend.set("modeling:upload:aaa", 1)
    backend.set("modeling:upload:bbb", 2)
    backend.set("modeling:workbook:ccc", 3)
    found = set(backend.keys("modeling:upload:"))
    assert found == {"modeling:upload:aaa", "modeling:upload:bbb"}


def test_keys_excludes_expired_entries(backend):
    backend.set("p:live", "v")
    backend.set("p:dead", "v", ttl=0.05)
    time.sleep(0.2)
    assert backend.keys("p:") == ["p:live"]


def test_keys_on_an_empty_prefix_returns_nothing(backend):
    assert backend.keys("no-such-prefix:") == []


# --- kv_backend() factory (memory-only: it reads config.STATE_BACKEND at call time) -------

def test_kv_backend_defaults_to_memory(monkeypatch):
    monkeypatch.setattr(state_backend.config, "STATE_BACKEND", "memory")
    state_backend.reset_backend_for_tests()
    try:
        assert isinstance(state_backend.kv_backend(), state_backend._MemoryKV)
    finally:
        state_backend.reset_backend_for_tests()


def test_kv_backend_returns_the_same_instance_on_repeated_calls(monkeypatch):
    monkeypatch.setattr(state_backend.config, "STATE_BACKEND", "memory")
    state_backend.reset_backend_for_tests()
    try:
        assert state_backend.kv_backend() is state_backend.kv_backend()
    finally:
        state_backend.reset_backend_for_tests()


def test_kv_backend_selects_redis_when_configured(monkeypatch):
    url = os.environ.get("REDIS_URL")
    if not url:
        pytest.skip("REDIS_URL not set")
    monkeypatch.setattr(state_backend.config, "STATE_BACKEND", "redis")
    monkeypatch.setattr(state_backend.config, "REDIS_URL", url)
    state_backend.reset_backend_for_tests()
    try:
        assert isinstance(state_backend.kv_backend(), state_backend._RedisKV)
    finally:
        state_backend.reset_backend_for_tests()
