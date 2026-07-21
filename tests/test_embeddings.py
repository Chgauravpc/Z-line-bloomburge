"""Tests for server/embeddings.py -- the RAG embeddings client.

Offline, like test_llm_loop: embeddings.py keeps a module-level `_session` as the
monkeypatch seam, and the key is read from the environment at call time. No network.
"""

import math

import pytest

from server import config, embeddings


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    """Returns an embeddings-shaped body, echoing input order back with a per-item index."""

    def __init__(self, *, vectors_for=None, status_code=200, body=None):
        # vectors_for maps an input string to its vector; defaults to a length-based stub.
        self._vectors_for = vectors_for or (lambda t: [float(len(t)), 1.0])
        self._status = status_code
        self._body = body
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(json)
        if self._body is not None or self._status != 200:
            return FakeResponse(self._body or {}, status_code=self._status)
        data = [{"index": i, "embedding": self._vectors_for(t)}
                for i, t in enumerate(json["input"])]
        return FakeResponse({"data": data})


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    # Every test starts with a usable key unless it explicitly clears it.
    monkeypatch.setenv("EMBEDDINGS_API_KEY", "test-key")
    monkeypatch.setattr(config, "EMBEDDINGS_ENABLED", True)


def test_available_requires_key_and_flag(monkeypatch):
    assert embeddings.available() is True
    monkeypatch.delenv("EMBEDDINGS_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert embeddings.available() is False


def test_available_false_when_disabled(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDINGS_ENABLED", False)
    assert embeddings.available() is False


def test_key_falls_back_to_openai_var(monkeypatch):
    monkeypatch.delenv("EMBEDDINGS_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    assert embeddings.key() == "openai-key"


def test_cosine_identical_is_one():
    v = [1.0, 2.0, 3.0]
    assert embeddings.cosine(v, v) == pytest.approx(1.0)


def test_cosine_orthogonal_is_zero():
    assert embeddings.cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_cosine_zero_vector_is_zero_not_error():
    assert embeddings.cosine([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_embed_texts_returns_one_vector_per_input_in_order(monkeypatch):
    monkeypatch.setattr(embeddings, "_session", FakeSession())
    out = embeddings.embed_texts(["a", "bbb", "cc"])
    assert out == [[1.0, 1.0], [3.0, 1.0], [2.0, 1.0]]


def test_embed_texts_reorders_by_index(monkeypatch):
    # A provider that returns data out of order must not corrupt the input->vector mapping.
    class Shuffled(FakeSession):
        def post(self, url, headers=None, json=None, timeout=None):
            self.calls.append(json)
            data = [{"index": i, "embedding": [float(i)]}
                    for i in range(len(json["input"]))]
            data.reverse()
            return FakeResponse({"data": data})

    monkeypatch.setattr(embeddings, "_session", Shuffled())
    out = embeddings.embed_texts(["x", "y", "z"])
    assert out == [[0.0], [1.0], [2.0]]


def test_embed_texts_batches(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDINGS_BATCH", 2)
    fake = FakeSession()
    monkeypatch.setattr(embeddings, "_session", fake)
    out = embeddings.embed_texts(["a", "b", "c", "d", "e"])
    assert len(out) == 5
    # 5 inputs at batch size 2 -> 3 round-trips.
    assert len(fake.calls) == 3


def test_embed_texts_none_without_key(monkeypatch):
    monkeypatch.delenv("EMBEDDINGS_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert embeddings.embed_texts(["a"]) is None


def test_embed_texts_empty_is_empty_list():
    assert embeddings.embed_texts([]) == []


def test_embed_texts_none_on_http_error(monkeypatch):
    monkeypatch.setattr(embeddings, "_session", FakeSession(status_code=500))
    assert embeddings.embed_texts(["a"]) is None


def test_embed_texts_none_if_a_later_batch_fails(monkeypatch):
    # A partial corpus is worse than a clean fallback: if any batch fails, the whole call
    # returns None so the caller cannot silently index a subset.
    monkeypatch.setattr(config, "EMBEDDINGS_BATCH", 1)

    class FailSecond(FakeSession):
        def __init__(self):
            super().__init__()
            self._n = 0

        def post(self, url, headers=None, json=None, timeout=None):
            self._n += 1
            if self._n == 2:
                return FakeResponse({}, status_code=500)
            return super().post(url, headers=headers, json=json, timeout=timeout)

    monkeypatch.setattr(embeddings, "_session", FailSecond())
    assert embeddings.embed_texts(["a", "b", "c"]) is None


def test_embed_query_returns_single_vector(monkeypatch):
    monkeypatch.setattr(embeddings, "_session", FakeSession())
    assert embeddings.embed_query("hello") == [5.0, 1.0]


def test_embed_query_none_on_failure(monkeypatch):
    monkeypatch.setattr(embeddings, "_session", FakeSession(status_code=401))
    assert embeddings.embed_query("hello") is None
