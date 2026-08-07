"""Tests for server/routers/keys.py (tracker D3).

One-time keys now carry a signature the publisher makes over its own key material, and there
is a read-only identity endpoint separate from `claim` so viewing a fingerprint never consumes
a one-time key. Both are new surface added for D3 and had no coverage before this file.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth, keys

ALICE = {"username": "alice_d3", "password": "alice-password-123"}
BOB = {"username": "bob_d3", "password": "bob-password-123"}


@pytest.fixture
def app(zlcg_db, monkeypatch):
    # Post-merge with origin/main's A5 (closed registration): the first account on an empty
    # database bootstraps as admin regardless of mode, but every registration after that
    # needs an invite code under the "invite" default -- these tests just want two ordinary
    # accounts, the same way tests/test_user_directory.py opts out of the gate.
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    db.init_db()
    application = FastAPI()
    application.include_router(auth.router)
    application.include_router(keys.router)
    return application


@pytest.fixture
def client(app):
    return TestClient(app)


def _register(client, creds):
    res = client.post("/api/auth/register", json=creds)
    assert res.status_code == 200
    return client


def test_publish_stores_and_claim_returns_the_signature(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    res = alice.post(
        "/api/keys/publish",
        json={
            "identityCurve25519": "alice-curve25519-pub",
            "identityEd25519": "alice-ed25519-pub",
            "oneTimeKeys": [{"keyId": "AAAAAQ", "publicKey": "otk-pub-1", "signature": "sig-1"}],
        },
    )
    assert res.status_code == 200

    bob = TestClient(app)
    _register(bob, BOB)
    claim = bob.get(f"/api/keys/claim/{ALICE['username']}")
    assert claim.status_code == 200
    body = claim.json()
    assert body["identityEd25519"] == "alice-ed25519-pub"
    assert body["oneTimeKey"] == {"keyId": "AAAAAQ", "publicKey": "otk-pub-1", "signature": "sig-1"}


def test_claim_is_exhausted_after_one_use(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    alice.post(
        "/api/keys/publish",
        json={
            "identityCurve25519": "alice-curve25519-pub",
            "identityEd25519": "alice-ed25519-pub",
            "oneTimeKeys": [{"keyId": "AAAAAQ", "publicKey": "otk-pub-1", "signature": "sig-1"}],
        },
    )

    bob = TestClient(app)
    _register(bob, BOB)
    first = bob.get(f"/api/keys/claim/{ALICE['username']}")
    second = bob.get(f"/api/keys/claim/{ALICE['username']}")
    assert first.json()["oneTimeKey"] is not None
    assert second.json()["oneTimeKey"] is None


def test_get_identity_does_not_consume_a_one_time_key(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    alice.post(
        "/api/keys/publish",
        json={
            "identityCurve25519": "alice-curve25519-pub",
            "identityEd25519": "alice-ed25519-pub",
            "oneTimeKeys": [{"keyId": "AAAAAQ", "publicKey": "otk-pub-1", "signature": "sig-1"}],
        },
    )

    bob = TestClient(app)
    _register(bob, BOB)
    identity = bob.get(f"/api/keys/identity/{ALICE['username']}")
    assert identity.status_code == 200
    assert identity.json() == {
        "identityCurve25519": "alice-curve25519-pub",
        "identityEd25519": "alice-ed25519-pub",
    }

    # The one-time key published above must still be unclaimed -- viewing identity keys for a
    # fingerprint check is read-only.
    claim = bob.get(f"/api/keys/claim/{ALICE['username']}")
    assert claim.json()["oneTimeKey"] is not None


def test_get_identity_404s_for_a_user_with_no_keys_published(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    bob = TestClient(app)
    _register(bob, BOB)
    res = bob.get(f"/api/keys/identity/{ALICE['username']}")
    assert res.status_code == 404


def test_get_identity_requires_authentication(app):
    client = TestClient(app)
    res = client.get(f"/api/keys/identity/{ALICE['username']}")
    assert res.status_code == 401


def _publish(client, curve="alice-curve25519-pub", ed="alice-ed25519-pub"):
    return client.post(
        "/api/keys/publish",
        json={"identityCurve25519": curve, "identityEd25519": ed, "oneTimeKeys": []},
    )


def test_republishing_the_same_identity_is_a_no_op(app):
    """messenger.ts calls publish on every login (replenish-on-login), always with the
    account's unchanged identity keys -- this must stay a 200, not start rejecting logins."""
    alice = TestClient(app)
    _register(alice, ALICE)
    assert _publish(alice).status_code == 200
    assert _publish(alice).status_code == 200

    identity = alice.get(f"/api/keys/identity/{ALICE['username']}")
    assert identity.json() == {
        "identityCurve25519": "alice-curve25519-pub",
        "identityEd25519": "alice-ed25519-pub",
    }


def test_publishing_a_different_identity_is_refused(app):
    """First-write-wins (tracker D3): a silent overwrite would let anyone holding a session
    cookie swap the identity key a peer has already pinned or verified without a trace."""
    alice = TestClient(app)
    _register(alice, ALICE)
    assert _publish(alice).status_code == 200

    res = _publish(alice, curve="a-different-curve25519-pub")
    assert res.status_code == 409
    assert "rotate-identity" in res.json()["detail"]

    # And the original key is still what a peer would see.
    identity = alice.get(f"/api/keys/identity/{ALICE['username']}")
    assert identity.json()["identityCurve25519"] == "alice-curve25519-pub"


def test_rotate_identity_changes_the_key_and_records_history(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    assert _publish(alice).status_code == 200

    res = alice.post(
        "/api/keys/rotate-identity",
        json={"identityCurve25519": "alice-curve25519-v2", "identityEd25519": "alice-ed25519-v2"},
    )
    assert res.status_code == 200

    identity = alice.get(f"/api/keys/identity/{ALICE['username']}")
    assert identity.json() == {
        "identityCurve25519": "alice-curve25519-v2",
        "identityEd25519": "alice-ed25519-v2",
    }

    with db.get_db() as conn:
        row = conn.execute(
            "SELECT old_curve25519_key, new_curve25519_key FROM identity_key_history"
        ).fetchone()
    assert row["old_curve25519_key"] == "alice-curve25519-pub"
    assert row["new_curve25519_key"] == "alice-curve25519-v2"


def test_rotate_identity_requires_an_existing_key(app):
    alice = TestClient(app)
    _register(alice, ALICE)
    res = alice.post(
        "/api/keys/rotate-identity",
        json={"identityCurve25519": "x", "identityEd25519": "y"},
    )
    assert res.status_code == 400


def test_rotate_identity_requires_authentication(app):
    client = TestClient(app)
    res = client.post(
        "/api/keys/rotate-identity",
        json={"identityCurve25519": "x", "identityEd25519": "y"},
    )
    assert res.status_code == 401


def test_claim_does_not_distinguish_an_unknown_user_from_an_unenrolled_one(app):
    """AC13: an authenticated caller must not be able to tell 'no such account' from 'account
    exists but has never enrolled in messaging'. Asserts the two responses are byte-identical,
    not merely that both are 404s -- a 404 pair with different bodies is still an oracle."""
    alice = TestClient(app)
    _register(alice, ALICE)
    bob = TestClient(app)
    _register(bob, BOB)

    unknown = alice.get("/api/keys/claim/no-such-username-at-all")
    unenrolled = alice.get(f"/api/keys/claim/{BOB['username']}")

    assert unknown.status_code == 404
    assert unenrolled.status_code == 404
    assert unknown.json() == unenrolled.json()
