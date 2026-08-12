"""A9/AC7, rewritten for AUTH12: password change, sign-out-everywhere, and revocation.

**What changed and why this file lost four tests.** Before AUTH12 a session was a row: an opaque
token, its SHA-256 in `sessions`, an idle timeout and a `last_seen_at` touch throttle enforced by
`auth.user_for_token`. Supabase Auth owns the credential and its expiry now (AUTH1/AUTH2), so
those four behaviours no longer exist to test -- they were the losing implementation AUTH8 says
to delete rather than keep alongside the real one. The tests that pinned them are deleted here,
in the same change, and replaced by tests for the mechanism that took over:
`users.tokens_valid_after` (migration 10).

Gone, deliberately: the idle-timeout test, the `last_seen_at` touch-throttle test, the
"re-login rotates rather than accumulates a session row" test, and the session-listing test --
that route is deleted, and `test_the_session_listing_route_is_gone` below pins the deletion so
nobody re-adds a listing that could only ever return an empty array.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from tests.conftest import force_cookie

CREDS = {"username": "session_probe", "password": "correct-horse-1"}


@pytest.fixture
def client(zlcg_db, monkeypatch):
    db.init_db()
    # A5: several tests here register a SECOND user (the first is the bootstrap admin);
    # session lifecycle, not registration control, is what this file tests.
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app)


@pytest.fixture
def registered(client):
    assert client.post("/api/auth/register", json=CREDS).status_code == 200
    return client


def test_password_change_signs_out_other_sessions_but_not_the_current_one(registered):
    """The highest-value test in this file, and the one AUTH12 nearly broke.

    Under a session table this was `DELETE ... WHERE token != mine`. A stateless token has no
    per-session granularity, so the equivalent is revoke-everything-then-re-mint -- which only
    works because the cutoff rounds up to the next second and `change_password` waits for that
    boundary before asking for the replacement. Get either half wrong and this test fails in one
    of two opposite ways: the caller is signed out along with everyone else, or the other session
    survives because its token was minted in the same second as the revocation.
    """
    other = TestClient(registered.app)
    other.post("/api/auth/login", json=CREDS)
    assert other.get("/api/auth/me").status_code == 200

    res = registered.post("/api/auth/password", json={
        "currentPassword": CREDS["password"], "newPassword": "a-new-correct-horse-1"})
    assert res.status_code == 200

    assert registered.get("/api/auth/me").status_code == 200, "the CURRENT session still works"
    assert other.get("/api/auth/me").status_code == 401, "the OTHER session was signed out"


def test_the_new_password_is_the_one_that_works_afterwards(registered):
    """The change actually reached the provider, rather than only revoking locally."""
    registered.post("/api/auth/password", json={
        "currentPassword": CREDS["password"], "newPassword": "a-new-correct-horse-1"})

    fresh = TestClient(registered.app)
    assert fresh.post("/api/auth/login", json=CREDS).status_code == 401
    assert fresh.post("/api/auth/login", json={
        "username": CREDS["username"], "password": "a-new-correct-horse-1"}).status_code == 200


def test_wrong_current_password_401s_and_changes_nothing(registered):
    res = registered.post("/api/auth/password", json={
        "currentPassword": "not-the-password", "newPassword": "a-new-correct-horse-1"})
    assert res.status_code == 401

    registered.cookies.clear()
    still_old = registered.post("/api/auth/login", json=CREDS)
    assert still_old.status_code == 200


def test_the_72_byte_rule_applies_to_the_new_password_too(registered):
    res = registered.post("/api/auth/password", json={
        "currentPassword": CREDS["password"], "newPassword": "a" * 73})
    assert res.status_code == 400


def test_logout_all_kills_every_session_including_this_one(registered):
    other = TestClient(registered.app)
    other.post("/api/auth/login", json=CREDS)

    registered.post("/api/auth/logout-all")

    assert registered.get("/api/auth/me").status_code == 401
    assert other.get("/api/auth/me").status_code == 401


def test_logout_all_revokes_the_providers_refresh_tokens_too(registered, gotrue):
    """Both halves of revocation, not just the local one. `tokens_valid_after` refuses the
    access tokens already issued; without the provider-side global sign-out, the browser could
    simply refresh its way back in with a token whose `iat` is past the cutoff."""
    other = TestClient(registered.app)
    other.post("/api/auth/login", json=CREDS)
    assert gotrue.refresh_tokens, "the fake should be holding refresh tokens by now"

    registered.post("/api/auth/logout-all")

    assert gotrue.refresh_tokens == {}, "every refresh token for this account must be revoked"
    assert other.post("/api/auth/refresh").status_code == 401


def test_a_token_minted_before_the_cutoff_is_refused_even_though_it_is_unexpired(
        registered, gotrue):
    """The point of `tokens_valid_after`, isolated from any route that sets it.

    The token here is signed correctly, has an hour left on it, and belongs to a live account --
    the only thing wrong with it is that it predates the revocation. That is the case a stateless
    JWT cannot refuse on its own, and the reason migration 10 added a column instead of relying on
    the provider's global sign-out alone.
    """
    from server.auth import revoke_tokens_for_user

    with db.get_db() as conn:
        user_id = conn.execute(
            "SELECT id FROM users WHERE username = %s", (CREDS["username"],)).fetchone()["id"]

    revoke_tokens_for_user(user_id)

    # Minted a full minute BEFORE the cutoff, so there is no clock-resolution ambiguity.
    import time as _time
    stale = gotrue.mint_access_token(str(user_id), issued_at=int(_time.time()) - 60)
    force_cookie(registered, config.ACCESS_COOKIE, stale)
    assert registered.get("/api/auth/me").status_code == 401


def test_a_token_minted_after_the_cutoff_still_works(registered, gotrue):
    """The positive control for the test above. Without it, an `iat` comparison that refused
    EVERYTHING would look like a passing revocation test."""
    from server.auth import revoke_tokens_for_user, wait_until

    with db.get_db() as conn:
        user_id = conn.execute(
            "SELECT id FROM users WHERE username = %s", (CREDS["username"],)).fetchone()["id"]

    cutoff = revoke_tokens_for_user(user_id)
    wait_until(cutoff)

    fresh = gotrue.mint_access_token(str(user_id))
    force_cookie(registered, config.ACCESS_COOKIE, fresh)
    assert registered.get("/api/auth/me").status_code == 200


def test_the_session_listing_route_is_gone(registered):
    """AUTH12 deleted `GET /api/auth/sessions` rather than leaving it returning `[]`.

    Nothing writes the `sessions` table any more, so the route could only ever have reported an
    empty list -- an interface asserting a state that is not true, which is rule 3.3's
    `withFallback` failure in a new costume. Pinned as a test because "it returns an empty array,
    which is harmless" is exactly the reasoning that would put it back.
    """
    assert registered.get("/api/auth/sessions").status_code == 404


def test_nothing_writes_the_sessions_table_any_more(registered):
    """The losing implementation is really gone, not merely unused by the happy path."""
    registered.post("/api/auth/login", json=CREDS)
    with db.get_db() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
    assert n == 0, "AUTH12 removed the session table from the credential path entirely"
