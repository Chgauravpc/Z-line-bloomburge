"""The four things a review of AUTH12 found, each pinned by the case that proved it.

Every one of these passed a green suite before it was fixed, so each test below is written to
fail against the pre-fix code rather than merely to describe the post-fix code:

1. `logout-all` and `change_password` reported success while the session they were asked to end
   stayed fully alive, whenever the provider's `/logout` leg failed. Measured: `/api/auth/me`
   answered 200 two seconds later.
2. `POST /api/auth/refresh` consulted no local state, so a suspended account refreshed forever --
   which turned both sockets' `4401 -> refresh -> reconnect` into an unbounded loop with no
   backoff. (The client half is `zentinel-ai/src/lib/ws-close.test.ts`'s `RefreshGate` suite.)
3. A missing `SUPABASE_ANON_KEY` reached `routers/auth.login` as a `SupabaseAuthError`, i.e. as a
   wrong password -- 401 plus an increment of the per-username lockout counter.
4. Migration 10's own comment described the `tokens_valid_after` cutoff as truncated DOWN, which
   is the vulnerability, not the design. Pinned here as an executable claim about the SQL rather
   than left to a reader to notice.

The two-second sleeps are load-bearing, not slack: `tokens_valid_after` is the start of the next
second, so a token minted inside that second is refused for a reason that has nothing to do with
what is under test, and a same-second assertion passes against the broken code too. That is
exactly how the original bug hid.
"""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import auth as auth_mod
from server import config, db, supabase_client
from server.db import get_db
from server.routers import auth as auth_router

CREDS = {"username": "revfix_user", "password": "correct-horse-2"}

# Long enough to pass the start-of-next-second cutoff with room for clock jitter.
PAST_THE_CUTOFF_SEC = 2.0


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    application = FastAPI()
    application.include_router(auth_router.router)
    return application


@pytest.fixture
def client(app):
    c = TestClient(app)
    assert c.post("/api/auth/register", json=CREDS).status_code == 200
    return c


class _LogoutFails:
    """Fail ONLY GoTrue's `/logout`, passing every other call through to the fake.

    Deliberately narrow. Making the whole provider unavailable would also break the sign-in that
    `change_password` uses to verify the current password, so the test would stop reaching the
    revocation at all -- and would pass for the wrong reason.
    """

    def __init__(self, gotrue):
        self._inner = gotrue.transport
        self.attempts = 0

    def __call__(self, method, path, **kw):
        if path == "/logout":
            self.attempts += 1
            raise supabase_client.SupabaseUnavailable("provider unreachable for /logout")
        return self._inner(method, path, **kw)

    def __enter__(self):
        supabase_client.set_transport(self)
        return self

    def __exit__(self, *exc):
        supabase_client.set_transport(self._inner)
        return False


def _pending_signout_at(username: str):
    with get_db() as conn:
        return conn.execute(
            "SELECT pending_signout_at FROM users WHERE username = %s", (username,)
        ).fetchone()["pending_signout_at"]


def _replay(app, refresh_cookie: str) -> TestClient:
    """A second client holding nothing but the refresh cookie -- what an attacker who copied it
    has, and nothing more."""
    thief = TestClient(app)
    thief.cookies.set(config.REFRESH_COOKIE, refresh_cookie, path=config.REFRESH_COOKIE_PATH)
    return thief


# --- 1. revocation is durable even when the provider cannot be reached -------------------

def test_logout_all_reports_the_failure_instead_of_reporting_success(client, gotrue):
    with _LogoutFails(gotrue) as failing:
        r = client.post("/api/auth/logout-all")
    assert failing.attempts == 1
    # 502, not 200: the only thing this route promises is the part that did not happen.
    assert r.status_code == 502
    assert r.json()["ok"] is False
    assert _pending_signout_at(CREDS["username"]) is not None


def test_a_refresh_token_held_across_a_failed_logout_all_is_refused(app, client, gotrue):
    """The measured bug, inverted into a regression test.

    Before the fix this sequence returned 204 and then 200 -- the session survived "sign out
    everywhere" entirely, because the re-minted token's `iat` is newer than the
    `tokens_valid_after` cutoff and so is not refusable by it.
    """
    stolen = client.cookies.get(config.REFRESH_COOKIE)
    with _LogoutFails(gotrue):
        client.post("/api/auth/logout-all")

    time.sleep(PAST_THE_CUTOFF_SEC)

    thief = _replay(app, stolen)
    assert thief.post("/api/auth/refresh").status_code == 401
    assert thief.get("/api/auth/me").status_code == 401


def test_the_deferred_sign_out_completes_once_the_provider_is_reachable(app, client, gotrue):
    """It defers the revocation rather than losing it, so this asserts convergence.

    The refusing refresh is the one moment a valid access token for the account is back in our
    hands, which is what the provider's global sign-out needs. Succeeding there kills every
    refresh chain for the account, so the flag comes off only then.
    """
    stolen = client.cookies.get(config.REFRESH_COOKIE)
    with _LogoutFails(gotrue):
        client.post("/api/auth/logout-all")
    assert _pending_signout_at(CREDS["username"]) is not None

    time.sleep(PAST_THE_CUTOFF_SEC)

    # The provider is back. The refresh is still refused -- we cannot tell this caller from the
    # thief -- but the revocation it was carrying now lands.
    thief = _replay(app, stolen)
    assert thief.post("/api/auth/refresh").status_code == 401
    assert _pending_signout_at(CREDS["username"]) is None
    # And the chain is genuinely dead at the provider now, not merely refused by us.
    assert stolen not in gotrue.refresh_tokens


def test_a_password_change_still_succeeds_but_says_the_revocation_is_deferred(client, gotrue):
    """The password really did change, so this is not a failed request -- but the caller has to be
    told that the sessions they were trying to evict are not confirmed gone."""
    with _LogoutFails(gotrue):
        r = client.post("/api/auth/password", json={
            "currentPassword": CREDS["password"], "newPassword": "brand-new-pw-9"})
    assert r.status_code == 200
    assert r.json()["otherSessionsRevoked"] is False
    assert _pending_signout_at(CREDS["username"]) is not None


def test_a_session_held_across_a_password_change_is_refused(app, client, gotrue):
    """Password change is the canonical remedy for a stolen session. The thief cannot sign in with
    the old password -- but the refresh grant never asks for a password at all, which is why
    swallowing the sign-out failure left them with full access."""
    stolen = client.cookies.get(config.REFRESH_COOKIE)
    with _LogoutFails(gotrue):
        client.post("/api/auth/password", json={
            "currentPassword": CREDS["password"], "newPassword": "brand-new-pw-9"})

    time.sleep(PAST_THE_CUTOFF_SEC)

    thief = _replay(app, stolen)
    assert thief.post("/api/auth/refresh").status_code == 401
    assert thief.get("/api/auth/me").status_code == 401


def test_plain_logout_still_swallows_a_provider_failure(client, gotrue):
    """The counter-case, and the reason `strict` is a parameter rather than the new default.
    Signing THIS browser out must not fail because a remote call did -- refusing to clear the
    cookies would leave the user looking at a logged-in shell they asked to leave."""
    with _LogoutFails(gotrue):
        r = client.post("/api/auth/logout")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    # And no revocation was intended here, so nothing is deferred.
    assert _pending_signout_at(CREDS["username"]) is None


def test_an_ordinary_logout_all_still_returns_200_and_revokes(client, gotrue):
    """The positive control. Without it, a route that returned 502 unconditionally would pass
    every assertion above."""
    r = client.post("/api/auth/logout-all")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert _pending_signout_at(CREDS["username"]) is None
    assert gotrue.refresh_tokens == {}


def test_an_emailed_password_reset_kills_the_provider_side_refresh_chain(app, gotrue, monkeypatch):
    """U4's reset is the recovery path for a COMPROMISED account, so the thief's refresh token has
    to die with it -- and the local cutoff cannot do that on its own, because a refresh mints a
    token whose `iat` is newer than the cutoff.

    Merged from main, `reset_password` revoked locally and stopped there. This pins the other half.
    """
    from server import mailer

    box: list[tuple[str, str]] = []
    monkeypatch.setattr(mailer, "send",
                        lambda *, to, subject, text: box.append((to, text)) or True)
    monkeypatch.setattr(mailer, "configured", lambda: True)

    c = TestClient(app)
    assert c.post("/api/auth/register", json=CREDS).status_code == 200
    assert c.put("/api/auth/email", json={"email": "rev@example.com",
                                          "currentPassword": CREDS["password"]}).status_code == 200
    stolen = c.cookies.get(config.REFRESH_COOKIE)
    assert stolen

    assert c.post("/api/auth/forgot-password", json={"email": "rev@example.com"}).status_code == 200
    code = next(w for w in box[-1][1].split() if w.isdigit())
    r = c.post("/api/auth/reset-password", json={
        "email": "rev@example.com", "code": code, "newPassword": "reset-password-9"})
    assert r.status_code == 200, r.text
    # AUTH4, surfaced rather than silently true.
    assert r.json()["encryptedMessagesLost"] is True

    # The chain is gone at the provider, not merely refused by us.
    assert stolen not in gotrue.refresh_tokens

    time.sleep(PAST_THE_CUTOFF_SEC)
    thief = _replay(app, stolen)
    assert thief.post("/api/auth/refresh").status_code == 401
    assert thief.get("/api/auth/me").status_code == 401


# --- 2. the refresh route consults the local projection ---------------------------------

def test_a_suspended_account_cannot_refresh(client):
    """The server half of the socket loop. The handshake filters on `is_active`, which no token
    rotation changes -- so a refresh that keeps succeeding is an invitation to reconnect forever.
    """
    with get_db() as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE username = %s", (CREDS["username"],))

    r = client.post("/api/auth/refresh")
    assert r.status_code == 401
    # Cookies cleared, so the client stops holding a credential it will never be able to use.
    assert client.cookies.get(config.REFRESH_COOKIE) is None


def test_an_ordinary_refresh_still_works(client):
    """The positive control for the check above: the routine hourly rotation, which everything
    else in AUTH12 depends on, must be untouched."""
    before = client.cookies.get(config.ACCESS_COOKIE)
    r = client.post("/api/auth/refresh")
    assert r.status_code == 204
    assert client.cookies.get(config.ACCESS_COOKIE) != before
    assert client.get("/api/auth/me").json()["username"] == CREDS["username"]


# --- 3. a missing key is an outage, not a wrong password ---------------------------------

def test_an_empty_anon_key_is_unavailable_not_a_refused_credential(monkeypatch):
    """Asserted against the REAL transport, because the fake never looks at the apikey header --
    which is precisely why nothing caught this.

    The failure it prevents: an empty `apikey` comes back 401 from the API gateway, which becomes a
    `SupabaseAuthError`, which `login` answers with `_refusal()` -- the indistinguishable 401 *plus*
    an increment of the per-username lockout counter. One unset variable told every user their
    password was wrong and then locked their username.
    """
    monkeypatch.setattr(config, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(config, "SUPABASE_ANON_KEY", "")

    with pytest.raises(supabase_client.SupabaseUnavailable):
        supabase_client._default_transport(
            "POST", "/token", params={"grant_type": "password"},
            json={"email": "a@b.invalid", "password": "x"},
            headers=supabase_client._anon_headers(),
        )


def test_an_empty_service_role_key_is_unavailable_too(monkeypatch):
    monkeypatch.setattr(config, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(config, "SUPABASE_SERVICE_ROLE_KEY", "")

    with pytest.raises(supabase_client.SupabaseUnavailable):
        supabase_client._default_transport(
            "POST", "/admin/users", json={"email": "a@b.invalid", "password": "x"},
            headers=supabase_client._service_headers(),
        )


def test_a_missing_url_is_still_reported_first(monkeypatch):
    """Unchanged behaviour, kept under test because the guard was rewritten around it."""
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    with pytest.raises(supabase_client.SupabaseUnavailable, match="SUPABASE_URL"):
        supabase_client._default_transport("POST", "/token", headers={"apikey": "present"})


# --- 4. the migration says what the code does -------------------------------------------

def test_migration_11_does_not_describe_the_cutoff_as_truncated_down(zlcg_db):
    """A comment asserting the opposite of the code is what the next reviewer trusts instead of
    checking -- and here it would send them to 'fix' the `+ interval '1 second'` as an off-by-one,
    reopening the same-second window `wait_until` exists to close.

    Pinned as an assertion rather than a doc fix so it cannot silently drift back.
    """
    # Index 10, not 9: U4's `_ACCOUNT_EMAIL` reached main first and keeps index 9 (migration 10),
    # so the token work is migration 11. Asserted by content rather than trusted by position --
    # picking the wrong index is exactly how this test would start passing vacuously.
    migration = db.MIGRATIONS[10]
    assert "tokens_valid_after" in migration, "MIGRATIONS[10] is not the token-revocation migration"
    assert "TRUNCATED TO THE SECOND" not in migration
    assert "START OF THE NEXT SECOND" in migration

    # And the claim is checked against the code, not just against itself: every writer of the
    # column must round UP. Two writers, and a third appearing without the `+ interval` is the
    # drift this asserts against.
    import inspect

    from server.routers import admin as admin_router

    writers = [
        inspect.getsource(auth_mod.revoke_tokens_for_user),
        inspect.getsource(admin_router.set_active),
    ]
    for src in writers:
        assert "tokens_valid_after" in src
        assert "date_trunc('second', now()) + interval '1 second'" in " ".join(src.split())


def test_migration_12_added_the_column_it_documents(zlcg_db):
    db.init_db()
    with get_db() as conn:
        row = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'users' AND column_name = 'pending_signout_at'").fetchone()
    assert row is not None
