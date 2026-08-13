"""AUTH12: the token transport, and the three clauses of its "Done when".

> both sockets connect after a fresh login and after a token refresh; the token appears in no
> log line; AC11's Origin check is enforced on the upgrade

Each of those is a test below, plus the cases the row does not name but the implementation forced:
mid-socket expiry (the 4402 close), a forged token on a socket, and the refusal paths.

Everything here runs offline. `tests/conftest.py`'s autouse `gotrue` fixture installs an
in-process GoTrue and an in-process JWKS, so a real Supabase project is never reached -- AUTH11's
requirement, and `test_no_socket_authentication_reaches_the_network` proves it rather than assuming
it.
"""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server import config, db, supabase_client
from server.routers import auth as auth_router
from server.routers import messages as messages_router
from server.routers import stream as stream_router
from server.ws_close import (
    WS_FORBIDDEN_ORIGIN,
    WS_TOKEN_EXPIRED,
    WS_UNAUTHENTICATED,
)
from tests.conftest import force_cookie

CREDS = {"username": "socket_probe", "password": "correct-horse-1"}


@pytest.fixture
def app(zlcg_db, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    application = FastAPI()
    application.include_router(auth_router.router)
    application.include_router(stream_router.router)
    application.include_router(messages_router.router)
    return application


@pytest.fixture
def client(app):
    """Registered, so the cookie jar holds a real access token from a real (fake) provider."""
    c = TestClient(app)
    assert c.post("/api/auth/register", json=CREDS).status_code == 200
    return c


@pytest.fixture(autouse=True)
def _clean_socket_registries():
    """Both routers keep process-global registries. A test that leaves one populated changes the
    next test's client cap and connection map."""
    yield
    stream_router.CLIENTS.clear()
    messages_router.CONNECTIONS.clear()


# --- "both sockets connect after a fresh login" -----------------------------------------

def test_both_sockets_connect_after_a_fresh_login(client):
    """The cookie the login set is enough for both handshakes -- which is the entire reason
    AUTH12 chose a cookie over a token in JS memory. A browser WebSocket cannot send an
    Authorization header, and the ticking grid is the product."""
    with client.websocket_connect("/ws/quotes") as ws:
        assert ws.receive_json()["type"] == "snapshot"
    with client.websocket_connect("/ws/messages"):
        pass  # accepted; this socket is push-only and sends nothing on connect


def test_both_sockets_connect_after_a_token_refresh(client):
    """The second half of the clause, and the half a naive implementation breaks: Supabase
    rotates the refresh token on every use, so a refresh that failed to write the NEW value back
    leaves the browser holding a spent one and the next reconnect signs the user out."""
    assert client.post("/api/auth/refresh").status_code == 204

    with client.websocket_connect("/ws/quotes") as ws:
        assert ws.receive_json()["type"] == "snapshot"
    with client.websocket_connect("/ws/messages"):
        pass

    # And the rotation really rotated -- a second refresh works off the newly stored token.
    assert client.post("/api/auth/refresh").status_code == 204


def test_refresh_without_the_cookie_is_401_not_500(app):
    assert TestClient(app).post("/api/auth/refresh").status_code == 401


def test_a_spent_refresh_token_is_401_and_clears_both_cookies(client):
    """Terminal, and it must present as signed-out rather than as a retryable error: the frontend
    keys its "stop reconnecting and show the login screen" branch off exactly this."""
    stale = client.cookies.get(config.REFRESH_COOKIE)
    assert client.post("/api/auth/refresh").status_code == 204     # rotates, spending `stale`

    force_cookie(client, config.REFRESH_COOKIE, stale, path=config.REFRESH_COOKIE_PATH)
    res = client.post("/api/auth/refresh")
    assert res.status_code == 401
    set_cookies = " ".join(res.headers.get_list("set-cookie"))
    assert config.ACCESS_COOKIE in set_cookies and config.REFRESH_COOKIE in set_cookies


# --- "the token appears in no log line" -------------------------------------------------

def test_the_access_token_appears_in_no_log_line(client, caplog):
    """The one mistake in this row that cannot be undone by a later commit: once a token is in a
    log file, a proxy log or a browser history, it is somewhere nobody here controls.

    Drives a full cycle -- login, both sockets, a refresh, a logout -- with logging captured at
    DEBUG, then asserts neither token appears anywhere in it.
    """
    with caplog.at_level(logging.DEBUG):
        client.post("/api/auth/login", json=CREDS)
        access = client.cookies.get(config.ACCESS_COOKIE)
        refresh = client.cookies.get(config.REFRESH_COOKIE)
        with client.websocket_connect("/ws/quotes") as ws:
            ws.receive_json()
        with client.websocket_connect("/ws/messages"):
            pass
        client.post("/api/auth/refresh")
        client.post("/api/auth/logout")

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert access not in logged, "the ACCESS token reached a log line"
    assert refresh not in logged, "the REFRESH token reached a log line"


def test_the_access_token_appears_in_no_audit_row(client):
    """`auth_events.detail` is free text, and audit.record's own docstring forbids credentials in
    it. Login and logout both write rows on the path that has the token in hand."""
    access = client.cookies.get(config.ACCESS_COOKIE)
    client.post("/api/auth/logout")

    with db.get_db() as conn:
        rows = conn.execute("SELECT event, detail, username FROM auth_events").fetchall()
    assert rows, "the cycle should have written audit rows at all"
    assert not any(access in (r["detail"] or "") for r in rows)


def test_a_token_in_the_query_string_does_not_authenticate(app, client):
    """The register's own named failure: "the obvious fix -- putting the token in a query string
    -- writes it into every access log". uvicorn logs method, path and query, so this must never
    become a supported way in, even as a convenience for a non-browser client.
    """
    token = client.cookies.get(config.ACCESS_COOKIE)
    naked = TestClient(app)
    for param in ("token", "access_token", "jwt"):
        with pytest.raises(WebSocketDisconnect) as caught:
            with naked.websocket_connect(f"/ws/quotes?{param}={token}"):
                pass
        assert caught.value.code == WS_UNAUTHENTICATED


# --- "AC11's Origin check is enforced on the upgrade" -----------------------------------

@pytest.mark.parametrize("path", ["/ws/quotes", "/ws/messages"])
def test_a_cross_origin_upgrade_is_refused_even_with_a_valid_cookie(client, path, monkeypatch):
    """AC11, and the "even with a valid cookie" is the whole point -- a confused-deputy handshake
    from a third-party page carries the victim's cookies by definition, so a check that only fires
    for unauthenticated callers would protect nobody.

    Also pins the ORDER: refused before the credential is looked at. The register lists AC11 as
    "Part done" with the evidence line "the WS-upgrade check is not confirmed for /ws/quotes";
    it is confirmed, on both sockets, and AUTH12 must not regress it.
    """
    monkeypatch.setattr(config, "WS_ALLOWED_ORIGINS", "")
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(path, headers={"origin": "https://evil.example"}):
            pass
    assert caught.value.code == WS_FORBIDDEN_ORIGIN


# --- the HTTP counterpart of AC11 -------------------------------------------------------

def test_a_cross_origin_write_is_refused_on_the_real_wired_app(zlcg_db):
    """AUTH12's `CrossOriginWriteGuard`, against `server.main.app` rather than a bare router --
    a middleware that is not wired in protects nothing, and only the real app proves it is.

    Exercised on `/api/auth/login`, which needs no session, so a 403 here cannot be confused with
    an ordinary auth refusal.
    """
    from server.main import app as real_app

    db.init_db()
    res = TestClient(real_app).post(
        "/api/auth/login",
        json={"username": "someone", "password": "correct-horse-1"},
        headers={"origin": "https://evil.example"},
    )
    assert res.status_code == 403


def test_a_same_origin_write_is_allowed(zlcg_db):
    """The positive control. Without it, a guard that refused EVERY write would pass the test
    above -- and the whole application would be broken in a way that test could not see."""
    from server.main import app as real_app

    db.init_db()
    c = TestClient(real_app, base_url="http://testserver")
    res = c.post(
        "/api/auth/login",
        json={"username": "someone", "password": "correct-horse-1"},
        headers={"origin": "http://testserver"},
    )
    # 401 (no such user), NOT 403 -- it reached the handler, which is the point.
    assert res.status_code == 401


def test_a_request_with_no_origin_is_allowed(zlcg_db):
    """Deliberate, and the same call `websocket_origin_allowed` already makes: every browser sends
    Origin on a cross-origin write, so a request without one is not a browser and cannot be the
    confused deputy this guards against. Refusing it would break non-browser clients and every
    existing test, since starlette's TestClient sends no Origin."""
    from server.main import app as real_app

    db.init_db()
    res = TestClient(real_app).post(
        "/api/auth/login", json={"username": "someone", "password": "correct-horse-1"})
    assert res.status_code == 401


def test_a_cross_origin_GET_is_not_refused(zlcg_db):
    """Safe methods are untouched. The same-origin policy already stops a third-party page reading
    the response, and gating GETs would break the SPA's own prerendered fetches."""
    from server.main import app as real_app

    db.init_db()
    res = TestClient(real_app).get(
        "/api/auth/me", headers={"origin": "https://evil.example"})
    assert res.status_code == 401, "refused for having no session, not for its Origin"


# --- mid-socket expiry: the case the row does not name ----------------------------------

@pytest.mark.parametrize("path", ["/ws/quotes", "/ws/messages"])
def test_a_socket_closes_with_4402_when_its_token_reaches_exp(app, gotrue, path):
    """A cookie is read once, at the handshake; the socket then outlives the token.

    4402 rather than 4401 is load-bearing: the frontend refreshes and reconnects silently on
    4402, where 4401 means stop and show the login screen. Conflating them turns the routine
    hourly rotation into a logout.
    """
    gotrue.access_token_ttl_sec = 2
    client = TestClient(app)
    assert client.post("/api/auth/register", json=CREDS).status_code == 200

    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(path) as ws:
            if path == "/ws/quotes":
                ws.receive_json()          # the snapshot, sent immediately on accept
            ws.receive_text()              # blocks until the server closes at exp
    assert caught.value.code == WS_TOKEN_EXPIRED


def test_a_socket_whose_token_already_expired_is_refused_at_the_handshake(app, gotrue):
    """Not accepted-then-closed: refused before accept(), with the DB never consulted."""
    client = TestClient(app)
    client.post("/api/auth/register", json=CREDS)
    user_id = gotrue.id_for(supabase_client.email_for_username(CREDS["username"]))
    # An hour past expiry, not ten seconds: SUPABASE_JWT_CLOCK_SKEW_SEC is 60 by default, so a
    # token that expired moments ago is still accepted ON PURPOSE (clock drift between this box
    # and Supabase's). Testing at -10s would have been testing the leeway, not the expiry.
    force_cookie(client, config.ACCESS_COOKIE,
                 gotrue.mint_access_token(user_id, ttl_sec=-3600))

    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect("/ws/quotes"):
            pass
    assert caught.value.code == WS_UNAUTHENTICATED


# --- the verifier is genuinely in the socket path ---------------------------------------

@pytest.mark.parametrize("path", ["/ws/quotes", "/ws/messages"])
def test_a_foreign_signed_token_is_refused_on_both_sockets(app, gotrue, path):
    """Every claim perfect, signed by a key that is not the project's. If a socket ever accepted
    this, it would mean the handshake was reading the token rather than verifying it -- the
    "anyone can mint one" failure AUTH2 exists to prevent, reachable through a door AUTH2's own
    tests do not cover because they never touch a router."""
    client = TestClient(app)
    client.post("/api/auth/register", json=CREDS)
    user_id = gotrue.id_for(supabase_client.email_for_username(CREDS["username"]))
    force_cookie(client, config.ACCESS_COOKIE, gotrue.foreign_access_token(user_id))

    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(path):
            pass
    assert caught.value.code == WS_UNAUTHENTICATED


@pytest.mark.parametrize("path", ["/ws/quotes", "/ws/messages"])
def test_a_suspended_account_cannot_open_a_socket_with_a_still_valid_token(client, path):
    """AC6's guarantee, carried through the cutover. The token is unexpired and correctly signed;
    the account is suspended. The local `users` read in `user_and_claims_for_access_token` is what
    catches this, which is why that read is not a leftover from the session era."""
    with db.get_db() as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE username = %s", (CREDS["username"],))

    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(path):
            pass
    assert caught.value.code == WS_UNAUTHENTICATED


def test_no_socket_authentication_reaches_the_network(client, monkeypatch):
    """AUTH11, extended from AUTH2's verifier to the request path AUTH12 added.

    Replaces `requests.get`/`requests.request` with something that fails the test outright if
    called, then runs a login and both handshakes. Proves offline rather than assuming it: the
    JWKS fetch and the GoTrue calls are the two places a network dependency could have crept in.
    """
    import requests

    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached the network: {args!r}")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests, "request", refuse)

    assert client.post("/api/auth/login", json=CREDS).status_code == 200
    with client.websocket_connect("/ws/quotes") as ws:
        assert ws.receive_json()["type"] == "snapshot"
    with client.websocket_connect("/ws/messages"):
        pass


# --- AUTH13: the outage posture, at the HTTP boundary -----------------------------------

def test_a_login_during_a_provider_outage_is_503_not_401(client, gotrue):
    """The status the frontend's explicit "sign-in unavailable" state keys off. A 401 here would
    render as "your password is wrong" during an outage, with a login form that cannot succeed --
    RUNBOOK section 4.10's decision, at the one place it becomes a status code."""
    gotrue.unavailable = True
    client.cookies.clear()
    assert client.post("/api/auth/login", json=CREDS).status_code == 503


def test_an_outage_does_not_count_as_a_failed_login_attempt(client, gotrue):
    """Locking someone out of their own account because the provider was unreachable would turn
    the outage into a second, longer-lasting problem -- one that outlives the incident by the
    lockout window. The password was never judged, so no counter may advance.

    Asserted behaviourally: hammer the login through the outage well past the per-username
    lockout limit, then let the provider come back. If outage attempts counted, this account
    would now be locked and the correct password would return 401.
    """
    gotrue.unavailable = True
    client.cookies.clear()
    fail_limit, _ = config.RL_LOGIN_FAILS_PER_USERNAME
    for _ in range(fail_limit + 2):
        assert client.post("/api/auth/login", json=CREDS).status_code == 503

    gotrue.unavailable = False
    assert client.post("/api/auth/login", json=CREDS).status_code == 200


def test_an_already_signed_in_caller_keeps_working_during_an_outage(client, gotrue):
    """AUTH13, stated verbatim: "an already-signed-in session keeps working until its access token
    actually expires, outage or not". Nothing in the request path calls the provider -- the
    verifier works off a cached JWKS -- so this is a property of the transport rather than a
    fallback that could rot."""
    gotrue.unavailable = True
    assert client.get("/api/auth/me").status_code == 200
    with client.websocket_connect("/ws/quotes") as ws:
        assert ws.receive_json()["type"] == "snapshot"


# --- registration across the identity boundary ------------------------------------------

def test_a_refused_registration_leaves_no_orphaned_identity(app, gotrue, monkeypatch):
    """The ordering hazard in `register`. If the identity were created before the local checks
    ran, every refused registration would leave an account at the provider that has no local row
    and permanently blocks its own username (admin_create_user 422s on a duplicate email)."""
    monkeypatch.setattr(config, "REGISTRATION_MODE", "closed")
    client = TestClient(app)
    # The first account bootstraps regardless of mode, so make the database non-virgin first.
    TestClient(app).post("/api/auth/register", json={"username": "first_one",
                                                     "password": "correct-horse-1"})

    assert client.post("/api/auth/register", json=CREDS).status_code == 403
    assert supabase_client.email_for_username(CREDS["username"]) not in gotrue.users


def test_the_local_row_is_keyed_on_the_providers_sub(client, gotrue):
    """AUTH5's carried-by-hand join. `users.id` must BE the provider's `sub`, not a locally
    minted UUID that happens to look like one -- the column still carries
    `DEFAULT gen_random_uuid()`, so an INSERT that forgot to pass the id would silently produce a
    row that authenticates nobody."""
    with db.get_db() as conn:
        local_id = conn.execute(
            "SELECT id FROM users WHERE username = %s", (CREDS["username"],)).fetchone()["id"]
    provider_id = gotrue.id_for(supabase_client.email_for_username(CREDS["username"]))
    assert str(local_id) == provider_id


def test_no_password_hash_is_stored_for_a_new_account(client):
    """Supabase holds the credential. A hash kept here "just in case" would be a second copy of
    the one secret this cutover exists to stop storing -- and a second thing to keep in sync."""
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE username = %s", (CREDS["username"],)).fetchone()
    assert row["password_hash"] is None
