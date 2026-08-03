"""O1: server/modeling/store.py's TTLStore against both KVBackend implementations.

Existing tests (tests/test_model_copilot.py, tests/test_model_artifact_ownership.py) already
pin TTLStore's *behaviour* (expiry, eviction, ownership) against the default memory backend --
this file adds the same properties parametrized against a real Redis instance too, guarded to
skip automatically when REDIS_URL isn't set (same convention as tests/test_state_backend.py).
It also pins the property those existing tests don't: that two TTLStore instances sharing one
KVBackend never see each other's tokens.
"""

import os
import time

import pytest

from server import state_backend
from server.modeling.store import TTLStore


@pytest.fixture(params=["memory", "redis"])
def kv(request, monkeypatch):
    if request.param == "redis":
        url = os.environ.get("REDIS_URL")
        if not url:
            pytest.skip("REDIS_URL not set")
        monkeypatch.setattr(state_backend.config, "STATE_BACKEND", "redis")
        monkeypatch.setattr(state_backend.config, "REDIS_URL", url)
    else:
        monkeypatch.setattr(state_backend.config, "STATE_BACKEND", "memory")
    state_backend.reset_backend_for_tests()
    if request.param == "redis":
        state_backend.kv_backend()._client.flushdb()
    yield request.param
    state_backend.reset_backend_for_tests()


def test_put_then_get_round_trips(kv):
    s = TTLStore(ttl=60, max_entries=10, name="t1")
    token = s.put({"a": 1}, owner=7)
    assert s.get(token, owner=7) == {"a": 1}


def test_expired_entries_return_none(kv):
    s = TTLStore(ttl=0.0, max_entries=10, name="t2")
    token = s.put("x", owner=1)
    assert s.get(token, owner=1) is None


def test_evicts_oldest_first_beyond_max_entries(kv):
    s = TTLStore(ttl=60, max_entries=2, name="t3")
    tokens = [s.put(i, owner=1) for i in range(4)]
    alive = [t for t in tokens if s.get(t, owner=1) is not None]
    assert len(alive) == 2
    assert tokens[-1] in alive
    assert tokens[0] not in alive


def test_wrong_owner_is_indistinguishable_from_expired(kv):
    s = TTLStore(ttl=60, max_entries=10, name="t4")
    token = s.put("secret", owner=1)
    assert s.get(token, owner=2) is None


def test_two_stores_sharing_one_backend_do_not_collide(kv):
    """The property that motivates giving each TTLStore its own prefix -- uploads.put()
    minting a token and workbooks.get() somehow resolving it would be a real cross-store
    leak, not just a naming nicety."""
    a = TTLStore(ttl=60, max_entries=10, name="storeA")
    b = TTLStore(ttl=60, max_entries=10, name="storeB")
    token = a.put("only in A", owner=1)
    assert b.get(token, owner=1) is None
    assert a.get(token, owner=1) == "only in A"


def test_clear_empties_only_this_stores_namespace(kv):
    a = TTLStore(ttl=60, max_entries=10, name="storeC")
    b = TTLStore(ttl=60, max_entries=10, name="storeD")
    token_a = a.put("a", owner=1)
    token_b = b.put("b", owner=1)
    a.clear()
    assert a.get(token_a, owner=1) is None
    assert b.get(token_b, owner=1) == "b"


def test_unnamed_stores_still_get_distinct_namespaces(kv):
    a = TTLStore(ttl=60, max_entries=10)
    b = TTLStore(ttl=60, max_entries=10)
    token = a.put("x", owner=1)
    assert b.get(token, owner=1) is None


def test_a_store_survives_being_reconstructed_against_the_same_backend(kv):
    """The whole point of the redis backend: a second TTLStore instance with the SAME name
    (standing in for a second worker process) sees what the first one wrote."""
    first = TTLStore(ttl=60, max_entries=10, name="shared")
    token = first.put("cross-process", owner=1)
    second = TTLStore(ttl=60, max_entries=10, name="shared")
    assert second.get(token, owner=1) == "cross-process"


def test_natural_ttl_expiry_over_real_time(kv):
    s = TTLStore(ttl=0.05, max_entries=10, name="t5")
    token = s.put("v", owner=1)
    assert s.get(token, owner=1) == "v"
    time.sleep(0.2)
    assert s.get(token, owner=1) is None
