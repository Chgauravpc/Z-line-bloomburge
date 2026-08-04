"""A6/D8: rate limits on the remaining abusable authenticated routes -- keys/publish,
keys/claim, messages/send -- plus D8's real fix on publish (a cap per call and cumulative).

No existing test file covered server/routers/keys.py or messages.py before this; both are
new coverage as well as the regression for the rate limits themselves.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import keys as keys_router
from server.routers import messages as messages_router


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ratelimit_routes.db")
    db.init_db()
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(keys_router.router)
    app.include_router(messages_router.router)
    return TestClient(app)


def _register(client, username):
    client.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})


def _publish(client, n=1):
    # `signature` is required on every OneTimeKeyIn since tracker D3 (server/routers/keys.py) --
    # these tests exercise rate limits and caps, not signature verification (that's client-side,
    # in zentinel-ai's messenger.ts), so a dummy value is fine here.
    return client.post("/api/keys/publish", json={
        "identityCurve25519": "curve", "identityEd25519": "ed25519",
        "oneTimeKeys": [
            {"keyId": f"k{i}", "publicKey": f"pub{i}", "signature": f"sig{i}"} for i in range(n)
        ],
    })


# --- keys/publish -----------------------------------------------------------------------

def test_publish_refuses_past_the_per_call_cap(client, monkeypatch):
    monkeypatch.setattr(config, "KEYS_MAX_PER_PUBLISH", 5)
    _register(client, "alice")
    res = _publish(client, n=6)
    assert res.status_code == 400


def test_publish_refuses_past_the_cumulative_unclaimed_cap(client, monkeypatch):
    monkeypatch.setattr(config, "KEYS_MAX_PER_PUBLISH", 100)
    monkeypatch.setattr(config, "KEYS_MAX_UNCLAIMED_PER_USER", 10)
    monkeypatch.setattr(config, "RL_KEYS_PUBLISH_PER_USER", (100, 3600))
    _register(client, "alice")
    assert _publish(client, n=8).status_code == 200
    # 8 unclaimed already sit there; publishing 3 more would exceed the cap of 10.
    res = _publish(client, n=3)
    assert res.status_code == 400


def test_publish_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(config, "RL_KEYS_PUBLISH_PER_USER", (2, 3600))
    _register(client, "alice")
    assert _publish(client, n=1).status_code == 200
    assert _publish(client, n=1).status_code == 200
    res = _publish(client, n=1)
    assert res.status_code == 429
    assert "retry-after" in {k.lower() for k in res.headers}


# --- keys/claim -------------------------------------------------------------------------

def test_claim_429s_past_its_hourly_limit_and_writes_an_audit_event_per_claim(client, monkeypatch):
    monkeypatch.setattr(config, "RL_KEYS_CLAIM_PER_USER", (2, 3600))
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")  # "alice" is the bootstrap admin
    _register(client, "alice")
    _publish(client, n=5)
    client.cookies.clear()
    _register(client, "bob")

    assert client.get("/api/keys/claim/alice").status_code == 200
    assert client.get("/api/keys/claim/alice").status_code == 200
    res = client.get("/api/keys/claim/alice")
    assert res.status_code == 429

    from server import audit
    events = audit.recent(event="keys_claimed")
    assert len(events) == 2
    assert all(e["detail"] == "target=alice" for e in events)


# --- messages/send ------------------------------------------------------------------------

def test_send_429s_past_its_hourly_limit(client, monkeypatch):
    monkeypatch.setattr(config, "RL_MESSAGE_SEND_PER_USER", (2, 3600))
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")  # "alice" is the bootstrap admin
    _register(client, "alice")
    client.cookies.clear()
    _register(client, "bob")

    def _send():
        return client.post("/api/messages/send", json={
            "recipientUsername": "alice", "msgType": 1, "ciphertext": "opaque-blob",
        })

    assert _send().status_code == 200
    assert _send().status_code == 200
    res = _send()
    assert res.status_code == 429


def test_send_audit_detail_never_contains_the_ciphertext(client, monkeypatch):
    monkeypatch.setattr(config, "RL_MESSAGE_SEND_PER_USER", (100, 3600))
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")  # "alice" is the bootstrap admin
    _register(client, "alice")
    client.cookies.clear()
    _register(client, "bob")

    secret_marker = "TOTALLY-SECRET-CIPHERTEXT-MARKER"
    res = client.post("/api/messages/send", json={
        "recipientUsername": "alice", "msgType": 1, "ciphertext": secret_marker,
    })
    assert res.status_code == 200, "the send itself must succeed, or this test proves nothing"

    with db.get_db() as conn:
        rows = conn.execute("SELECT detail FROM auth_events").fetchall()
    assert all(secret_marker not in (r["detail"] or "") for r in rows), (
        "the ciphertext must never reach the audit trail")
