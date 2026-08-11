"""AUTH2: local verification of a Supabase-issued access token.

Not wired into auth.get_current_user / get_current_user_optional yet -- by design, per the
scoping decision recorded on the AUTH2 branch. This module is a standalone, tested primitive:
give it a bearer token, get back verified claims or a SupabaseJWTError. Nothing here reads a
cookie, nothing here is called by any router yet. The cutover -- swapping auth.py's session-
cookie lookup for a call into verify_supabase_jwt -- waits on AUTH12 (how the token reaches a
request or a WebSocket) and a frontend sign-in flow, neither of which exist yet. Building the
verifier first, in isolation, means AUTH12's own work is "call this," not "invent this and
decide how the token travels in the same change."

AUTH11's requirement -- the test suite must never reach Supabase's real JWKS endpoint -- is
why every JWKS fetch is a replaceable dependency (`fetch_jwks`) rather than a hardcoded
`requests.get`. Tests inject a fake one; production code doesn't pass the argument and gets
the real fetch.
"""

import time
from typing import Callable, Optional

import jwt
import requests

from server import config


class SupabaseJWTError(Exception):
    """Every reason a caller-presented token is not accepted -- expired, wrong issuer or
    audience, bad signature, an algorithm this deployment does not pin to, alg=none, an
    unparseable token, or a kid no known key matches even after one refresh. Deliberately not
    an HTTPException: this module has no opinion on status codes, that is the caller's job."""


# Process-wide, not per-request: a JWKS fetch is a network call, and this cache is exactly
# what keeps verifying a token from costing one on every request. Keyed by nothing because
# there is exactly one Supabase project per deployment (SUPABASE_URL), matching how
# config.py already treats it.
_jwks_cache: dict = {"keys": None, "fetched_at": 0.0}


def _default_fetch_jwks() -> dict:
    if not config.SUPABASE_URL:
        raise SupabaseJWTError("SUPABASE_URL is not configured")
    resp = requests.get(f"{config.SUPABASE_URL}/auth/v1/.well-known/jwks.json", timeout=5)
    resp.raise_for_status()
    return resp.json()


# AUTH12 seam. `verify_supabase_jwt`'s `fetch_jwks` keyword still exists and still wins when
# passed -- test_supabase_auth.py calls it that way and must stay green unchanged. What is new
# is that the DEFAULT is resolved at call time from this module attribute rather than bound to
# `_default_fetch_jwks` in the function signature. A default argument captures its value at
# `def` time, so a caller that omits the keyword -- which is every caller inside a request
# path, including `auth.user_for_access_token` -- could not be redirected by
# `monkeypatch.setattr(supabase_auth, "_default_fetch_jwks", fake)`. It would still call the
# original and reach the network, which is exactly the offline guarantee AUTH11 exists to
# protect. Tests patch THIS name.
_fetch_jwks = _default_fetch_jwks


def set_jwks_fetcher(fetcher: Callable[[], dict]) -> None:
    """Replace the process-wide JWKS fetcher and drop the cache. For tests and for nothing
    else -- production never calls this, it just uses the default."""
    global _fetch_jwks
    _fetch_jwks = fetcher
    reset_jwks_cache_for_tests()


def reset_jwks_cache_for_tests() -> None:
    _jwks_cache["keys"] = None
    _jwks_cache["fetched_at"] = 0.0


def _find_key(jwk_set: dict, kid: str) -> Optional[dict]:
    return next((k for k in jwk_set.get("keys", []) if k.get("kid") == kid), None)


def _get_signing_key(kid: str, *, fetch_jwks: Callable[[], dict]) -> jwt.PyJWK:
    now = time.monotonic()
    stale = (_jwks_cache["keys"] is None
             or now - _jwks_cache["fetched_at"] > config.SUPABASE_JWKS_CACHE_TTL_SEC)
    if stale:
        _jwks_cache["keys"] = fetch_jwks()
        _jwks_cache["fetched_at"] = now

    match = _find_key(_jwks_cache["keys"], kid)
    if match is None and not stale:
        # A kid the cache has never seen, on a cache that wasn't already due for a refresh --
        # this is exactly what Supabase rotating its signing key looks like from here. Refresh
        # once before refusing outright, so a rotation recovers on its own rather than needing
        # a restart to clear a cache that has no other way to invalidate itself early.
        _jwks_cache["keys"] = fetch_jwks()
        _jwks_cache["fetched_at"] = time.monotonic()
        match = _find_key(_jwks_cache["keys"], kid)

    if match is None:
        raise SupabaseJWTError(f"no signing key found for kid={kid!r}")
    return jwt.PyJWK.from_dict(match)


def verify_supabase_jwt(token: str, *, fetch_jwks: Callable[[], dict] | None = None) -> dict:
    """Verify a Supabase access token and return its claims.

    Checks: signature against a key fetched from Supabase's own JWKS (never a caller-supplied
    key -- `jwt.decode` is given the resolved key object, so nothing about the token itself
    can pick which key verifies it), algorithm restricted to config.SUPABASE_JWT_ALGORITHMS
    (alg=none is refused structurally: it is never in that list, so PyJWT never considers it),
    issuer, audience, expiry and not-before with a stated clock-skew allowance.

    `fetch_jwks` defaults to the module-level `_fetch_jwks` -- resolved here, at call time, not
    captured in the signature. See that name's comment for why the difference matters.
    """
    fetch = fetch_jwks or _fetch_jwks
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise SupabaseJWTError(f"unparseable token header: {exc}") from exc

    kid = header.get("kid")
    if not kid:
        raise SupabaseJWTError("token header carries no kid")

    signing_key = _get_signing_key(kid, fetch_jwks=fetch)

    try:
        claims = jwt.decode(
            token,
            key=signing_key.key,
            algorithms=config.SUPABASE_JWT_ALGORITHMS,
            audience=config.SUPABASE_JWT_AUD,
            issuer=config.SUPABASE_JWT_ISSUER,
            leeway=config.SUPABASE_JWT_CLOCK_SKEW_SEC,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise SupabaseJWTError("token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise SupabaseJWTError(f"token rejected: {exc}") from exc

    return claims
