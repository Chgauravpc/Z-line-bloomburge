"""AUTH2/AUTH11: server.supabase_auth.verify_supabase_jwt, exercised entirely offline.

Every test signs its own token with a locally generated EC key pair and hands the verifier a
fake `fetch_jwks` -- nothing here reaches Supabase's real JWKS endpoint or a network of any
kind, which is AUTH11's own requirement, satisfied from day one rather than retrofitted once
AUTH11 itself is picked up. This file also does not touch auth.py, zlcg_db, or any router --
the verifier is not wired into the request path yet (see supabase_auth.py's docstring).
"""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from server import config, supabase_auth

ISSUER = "https://test-project.supabase.co/auth/v1"
AUDIENCE = "authenticated"


def _new_ec_keypair():
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, private_key.public_key()


def _jwk(public_key, kid: str) -> dict:
    jwk = ECAlgorithm.to_jwk(public_key, as_dict=True)
    jwk["kid"] = kid
    jwk["alg"] = "ES256"
    jwk["use"] = "sig"
    return jwk


def _sign(private_key, kid: str, *, claims: dict) -> str:
    return jwt.encode(claims, private_key, algorithm="ES256", headers={"kid": kid})


def _claims(**overrides) -> dict:
    now = int(time.time())
    base = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "0a11ce00-0000-4000-8000-000000000001",
        "iat": now,
        "exp": now + 3600,
    }
    base.update(overrides)
    return base


@pytest.fixture(autouse=True)
def _isolated_jwks_cache(monkeypatch):
    monkeypatch.setattr(config, "SUPABASE_JWT_ISSUER", ISSUER)
    monkeypatch.setattr(config, "SUPABASE_JWT_AUD", AUDIENCE)
    monkeypatch.setattr(config, "SUPABASE_JWT_ALGORITHMS", ["ES256"])
    monkeypatch.setattr(config, "SUPABASE_JWKS_CACHE_TTL_SEC", 3600)
    monkeypatch.setattr(config, "SUPABASE_JWT_CLOCK_SKEW_SEC", 60)
    supabase_auth.reset_jwks_cache_for_tests()
    yield
    supabase_auth.reset_jwks_cache_for_tests()


def _counting_fetcher(responses):
    """Returns one item from `responses` per call (repeats the last one once exhausted) and
    records how many times it was actually invoked, so a test can assert the refresh count."""
    state = {"calls": 0}

    def fetch():
        state["calls"] += 1
        return responses[min(state["calls"], len(responses)) - 1]

    return fetch, state


def test_a_validly_signed_token_verifies_and_returns_its_claims():
    private_key, public_key = _new_ec_keypair()
    token = _sign(private_key, "key-1", claims=_claims())
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    claims = supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)

    assert claims["sub"] == "0a11ce00-0000-4000-8000-000000000001"
    assert claims["iss"] == ISSUER


def test_a_token_signed_by_a_foreign_key_is_refused():
    real_private, real_public = _new_ec_keypair()
    foreign_private, _foreign_public = _new_ec_keypair()
    # Signed by the FOREIGN key, but claims the real key's kid -- so the verifier resolves the
    # real public key from the JWKS and the signature check against it must fail.
    token = _sign(foreign_private, "key-1", claims=_claims())
    fetch, _ = _counting_fetcher([{"keys": [_jwk(real_public, "key-1")]}])

    with pytest.raises(supabase_auth.SupabaseJWTError):
        supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)


def test_an_expired_token_is_refused():
    private_key, public_key = _new_ec_keypair()
    now = int(time.time())
    token = _sign(private_key, "key-1", claims=_claims(iat=now - 7200, exp=now - 3600))
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    with pytest.raises(supabase_auth.SupabaseJWTError, match="expired"):
        supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)


def test_alg_none_is_refused():
    import base64
    import json

    private_key, public_key = _new_ec_keypair()

    def b64url(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = {"alg": "none", "typ": "JWT", "kid": "key-1"}
    payload = _claims()
    forged = f"{b64url(json.dumps(header).encode())}.{b64url(json.dumps(payload).encode())}."
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    with pytest.raises(supabase_auth.SupabaseJWTError):
        supabase_auth.verify_supabase_jwt(forged, fetch_jwks=fetch)


def test_wrong_issuer_is_refused():
    private_key, public_key = _new_ec_keypair()
    token = _sign(private_key, "key-1", claims=_claims(iss="https://someone-elses-project.supabase.co/auth/v1"))
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    with pytest.raises(supabase_auth.SupabaseJWTError):
        supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)


def test_wrong_audience_is_refused():
    private_key, public_key = _new_ec_keypair()
    token = _sign(private_key, "key-1", claims=_claims(aud="some-other-audience"))
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    with pytest.raises(supabase_auth.SupabaseJWTError):
        supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)


def test_jwks_rotation_recovers_with_exactly_one_extra_fetch():
    old_private, old_public = _new_ec_keypair()
    new_private, new_public = _new_ec_keypair()

    old_jwks = {"keys": [_jwk(old_public, "key-1")]}
    rotated_jwks = {"keys": [_jwk(old_public, "key-1"), _jwk(new_public, "key-2")]}
    fetch, state = _counting_fetcher([old_jwks, rotated_jwks])

    old_token = _sign(old_private, "key-1", claims=_claims())
    supabase_auth.verify_supabase_jwt(old_token, fetch_jwks=fetch)
    assert state["calls"] == 1  # cold cache: one fetch

    # Supabase rotates -- a token signed by a kid the cache has never seen.
    new_token = _sign(new_private, "key-2", claims=_claims())
    claims = supabase_auth.verify_supabase_jwt(new_token, fetch_jwks=fetch)

    assert claims["sub"] == "0a11ce00-0000-4000-8000-000000000001"
    assert state["calls"] == 2  # exactly one extra fetch, not a refetch on every call since


def test_an_unknown_kid_after_a_refresh_is_refused_not_retried_forever():
    private_key, public_key = _new_ec_keypair()
    fetch, state = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    # Warm the cache first (one fetch) so the ghost-kid lookup below hits the "not stale, but
    # kid unseen" rotation-recovery path -- exercised on its own by the cold-cache case, where
    # a single fetch already reflects the current world and a second one would be pointless.
    supabase_auth.verify_supabase_jwt(
        _sign(private_key, "key-1", claims=_claims()), fetch_jwks=fetch)
    assert state["calls"] == 1

    ghost_token = _sign(private_key, "ghost-key", claims=_claims())
    with pytest.raises(supabase_auth.SupabaseJWTError, match="no signing key"):
        supabase_auth.verify_supabase_jwt(ghost_token, fetch_jwks=fetch)
    assert state["calls"] == 2  # exactly one rotation-recovery attempt, then give up


def test_a_missing_kid_is_refused_before_any_network_call():
    token = jwt.encode(_claims(), "irrelevant-hs256-secret-at-least-32-bytes-long", algorithm="HS256")

    def fetch():
        raise AssertionError("must not fetch the JWKS for a token with no kid")

    with pytest.raises(supabase_auth.SupabaseJWTError, match="no kid"):
        supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)


def test_default_fetch_jwks_refuses_when_supabase_url_is_unconfigured(monkeypatch):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    with pytest.raises(supabase_auth.SupabaseJWTError, match="SUPABASE_URL"):
        supabase_auth._default_fetch_jwks()


def test_verification_never_touches_the_network_when_a_fetcher_is_supplied(monkeypatch):
    """AUTH11. A full, successful verification, with `requests.get` replaced by something
    that fails the test outright if it is ever called -- not merely unmocked (which could
    pass by accident if a real network happened to be reachable), but provably unreachable.
    This is the guarantee CI7 depends on: JWT verification must not turn the offline suite
    into one that needs a live Supabase project."""
    import server.supabase_auth as sa_module

    def _must_not_be_called(*args, **kwargs):
        raise AssertionError("verify_supabase_jwt must not reach the network when a "
                              "fetch_jwks override is supplied")

    monkeypatch.setattr(sa_module.requests, "get", _must_not_be_called)

    private_key, public_key = _new_ec_keypair()
    token = _sign(private_key, "key-1", claims=_claims())
    fetch, _ = _counting_fetcher([{"keys": [_jwk(public_key, "key-1")]}])

    claims = supabase_auth.verify_supabase_jwt(token, fetch_jwks=fetch)
    assert claims["sub"] == "0a11ce00-0000-4000-8000-000000000001"
