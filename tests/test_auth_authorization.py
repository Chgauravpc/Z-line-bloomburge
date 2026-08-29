"""O8: does every route that reads live data actually require a session?

This is the only test file in the repo that imports `server.main.app` -- everything else in
`tests/` mounts a bare router (`app = FastAPI(); app.include_router(x.router)`), which is why a
dependency added at `include_router()` in server/main.py reaches nothing else. Importing the
real app is what pins production wiring rather than a router in isolation.

Shaped as a table, not one test per route, so a newly added router that forgets the auth
dependency fails loudly here -- the same device tests/test_modeling_no_fabrication.py uses for
`test_the_audit_covers_every_model_type`.

Two traps, both worth naming because they make the test lie if missed:
  - **422 is not 401.** Every POST/PUT below gets a body that would pass Pydantic validation,
    so a 422 can never be mistaken for "the auth dependency didn't run yet, but this would
    have been refused anyway." A test that let a 422 through would prove nothing.
  - **200 is not the property being pinned.** Several protected routes legitimately answer
    with a 404 (unknown ticker), an in-band "OFFLINE"/"BUSY" string, or an empty list once a
    session exists -- the property here is "not refused for lack of a session", not "succeeds".
"""

import pytest
from fastapi.testclient import TestClient

from server import db


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    db.init_db()


@pytest.fixture
def app():
    # Imported here, after DATABASE_URL is pointed at the test database, so nothing in
    # server.main's import-time code touches the real zlcg.db.
    from server.main import app as real_app
    return real_app


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def authed_client(app):
    c = TestClient(app)
    c.post("/api/auth/register", json={"username": "authztest", "password": "correct-horse-1"})
    return c


# (method, path) -> every anonymously-reachable route the terminal serves. These are the
# templated paths as FastAPI's own schema reports them (e.g. "/api/history/{ticker}"), which
# is the form needed to compare against app.openapi() below. PROTECTED further down carries a
# SECOND, concrete path (AAPL, not {ticker}) for making actual requests -- conflating the two
# was the first version of this file's own bug: the coverage test needs the template, the
# request tests need something a route can actually match.
PUBLIC = [
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    # A frontend crash can happen before login (e.g. on the login page itself); the sink
    # must not require a session to reach it.
    ("POST", "/api/errors/frontend"),
    # U4. Public by necessity -- someone who has forgotten their password has no session to
    # authenticate with. Both answer identically for a known and an unknown address, so being
    # reachable without a session leaks nothing about who has an account.
    ("POST", "/api/auth/forgot-password"),
    ("POST", "/api/auth/reset-password"),
]

# (method, template_path, concrete_path, kwargs-for-requests). `template_path` is the form
# FastAPI's schema reports ("/api/history/{ticker}"), used only by the coverage test below;
# `concrete_path` is what an actual request is made against. kwargs supply a body/files that
# would pass Pydantic validation, so a 401 can never be masked by a 422.
PROTECTED = [
    ("GET", "/api/alerts", "/api/alerts", {}),
    ("GET", "/api/analysis/{ticker}", "/api/analysis/AAPL",
     {"params": {"capital": 1000, "horizonMonths": 12}}),
    ("GET", "/api/auth/me", "/api/auth/me", {}),
    ("GET", "/api/compliance/export", "/api/compliance/export", {}),
    ("GET", "/api/econ", "/api/econ", {}),
    ("GET", "/api/eia/state/{state}", "/api/eia/state/TX", {}),
    ("GET", "/api/ferc/{ticker}", "/api/ferc/AAPL", {}),
    ("GET", "/api/history/{ticker}", "/api/history/AAPL", {}),
    ("GET", "/api/keys/claim/{username}", "/api/keys/claim/someone", {}),
    ("GET", "/api/keys/count", "/api/keys/count", {}),
    ("GET", "/api/keys/identity/{username}", "/api/keys/identity/someone", {}),
    ("GET", "/api/market-state", "/api/market-state", {}),
    ("GET", "/api/messages/history/{username}", "/api/messages/history/someone", {}),
    ("GET", "/api/model/download/{token}", "/api/model/download/whatever", {}),
    ("GET", "/api/news", "/api/news", {}),
    ("GET", "/api/options/inputs/{ticker}", "/api/options/inputs/AAPL", {}),
    ("GET", "/api/profile", "/api/profile", {}),
    ("GET", "/api/puc/states", "/api/puc/states", {}),
    ("GET", "/api/puc/{state}/search", "/api/puc/CA/search", {}),
    ("GET", "/api/puc/{state}/{docket_id}", "/api/puc/CA/DOCKET-1", {}),
    ("GET", "/api/sec/{ticker}", "/api/sec/AAPL", {}),
    ("GET", "/api/sec/{ticker}/diff", "/api/sec/AAPL/diff", {}),
    ("GET", "/api/stream/health", "/api/stream/health", {}),
    ("GET", "/api/universe", "/api/universe", {}),
    ("GET", "/api/users", "/api/users", {}),
    ("GET", "/api/world", "/api/world", {}),
    ("POST", "/api/analysis/{ticker}/ask", "/api/analysis/AAPL/ask",
     {"json": {"capital": 1000, "horizonMonths": 12, "question": "why"}}),
    ("POST", "/api/copilot", "/api/copilot", {"json": {"question": "why"}}),
    ("POST", "/api/keys/publish", "/api/keys/publish",
     {"json": {"identityCurve25519": "x", "identityEd25519": "y", "oneTimeKeys": []}}),
    ("POST", "/api/keys/rotate-identity", "/api/keys/rotate-identity",
     {"json": {"identityCurve25519": "x2", "identityEd25519": "y2"}}),
    ("POST", "/api/messages/send", "/api/messages/send",
     {"json": {"recipientUsername": "someone", "msgType": 0, "ciphertext": "x"}}),
    ("POST", "/api/model/chat", "/api/model/chat", {"json": {"question": "why"}}),
    ("POST", "/api/model/upload", "/api/model/upload",
     {"files": {"file": ("x.csv", b"a,b\n1,2\n", "text/csv")}}),
    ("POST", "/api/options/price", "/api/options/price",
     {"json": {"strike": 100, "expiry": "2030-01-01", "volatility": 0.2}}),
    ("POST", "/api/profile/suggestions", "/api/profile/suggestions", {"json": {}}),
    ("PUT", "/api/profile", "/api/profile", {"json": {}}),
    ("POST", "/api/admin/invites", "/api/admin/invites", {"json": {}}),
    ("GET", "/api/admin/invites", "/api/admin/invites", {}),
    ("GET", "/api/admin/audit", "/api/admin/audit", {}),
    ("GET", "/api/admin/metrics", "/api/admin/metrics", {}),
    ("PUT", "/api/admin/users/{username}/role", "/api/admin/users/someone/role",
     {"json": {"appRole": "user"}}),
    ("GET", "/api/admin/users", "/api/admin/users", {}),
    ("PUT", "/api/admin/users/{username}/active", "/api/admin/users/someone/active",
     {"json": {"isActive": False}}),
    # currentPassword matches authed_client's real registered password (see that fixture) --
    # a wrong one would 401 for a business reason, indistinguishable here from "no session".
    ("POST", "/api/auth/password", "/api/auth/password",
     {"json": {"currentPassword": "correct-horse-1", "newPassword": "correct-horse-2"}}),
    ("POST", "/api/auth/logout-all", "/api/auth/logout-all", {}),
    # AUTH12. GET /api/auth/sessions used to be here and is deleted -- nothing writes the
    # `sessions` table now that Supabase owns the credential, so the route could only ever have
    # returned an empty array (see tests/test_session_lifecycle.py, which pins the deletion).
    # POST /api/auth/refresh replaces it in this table. It is not behind the router-level
    # AUTHENTICATED dependency (the `auth` router never is -- login has to be reachable), so its
    # 401-without-a-credential comes from its own missing-refresh-cookie check. That is exactly
    # what makes it worth listing here rather than in PUBLIC: it must never be an open endpoint.
    ("POST", "/api/auth/refresh", "/api/auth/refresh", {}),
    # U4. Setting the recovery address is the one part of the flow that MUST have a session --
    # it is what an attacker holding a stolen one would point at their own mailbox.
    ("PUT", "/api/auth/email", "/api/auth/email",
     {"json": {"email": "someone@example.com", "currentPassword": "correct-horse-1"}}),
        # D4 (2.7): export/delete-for-me-or-everyone/erasure, added after this table existed --
    # same append-at-the-bottom pattern as the admin/password/sessions block just above.
    ("GET", "/api/account/export", "/api/account/export", {}),
    ("DELETE", "/api/messages/{message_id}", "/api/messages/999999", {}),
    # password matches authed_client's real registered password (see that fixture), same
    # reason /api/auth/password above does -- a wrong one would 401 for a business reason,
    # indistinguishable here from "no session".
    ("DELETE", "/api/account", "/api/account", {"json": {"password": "correct-horse-1"}}),
    # D6: watchlist, positions and demo_orders, moved from browser localStorage to the server.
    ("GET", "/api/watchlist", "/api/watchlist", {}),
    ("POST", "/api/watchlist", "/api/watchlist", {"json": {"symbol": "AAPL"}}),
    ("DELETE", "/api/watchlist/{symbol}", "/api/watchlist/AAPL", {}),
    ("GET", "/api/positions", "/api/positions", {}),
    ("POST", "/api/positions", "/api/positions",
     {"json": {"symbol": "AAPL", "shares": 10, "avgCost": 150}}),
    ("DELETE", "/api/positions/{position_id}", "/api/positions/999999", {}),
    ("GET", "/api/demo-orders", "/api/demo-orders", {}),
    ("POST", "/api/demo-orders", "/api/demo-orders",
     {"json": {"symbol": "AAPL", "side": "BUY", "qty": 10, "orderType": "MKT", "price": 150}}),
    ("DELETE", "/api/demo-orders", "/api/demo-orders", {}),
]


@pytest.mark.parametrize("method,path", PUBLIC)
def test_public_routes_do_not_require_a_cookie(client, method, path):
    """logout with no cookie and register both answer without a 401 today; login is exercised
    against real, just-registered credentials, since a made-up username legitimately 401s on
    its own (wrong password) regardless of whether any auth GATE exists."""
    if path == "/api/auth/login":
        client.post("/api/auth/register", json={"username": "publictest", "password": "correct-horse-1"})
        res = client.post(path, json={"username": "publictest", "password": "correct-horse-1"})
    elif path == "/api/auth/register":
        res = client.post(path, json={"username": "publictest2", "password": "correct-horse-1"})
    else:
        res = client.request(method, path)
    assert res.status_code != 401


@pytest.mark.parametrize("method,_t,path,kwargs", PROTECTED, ids=[p for _, p, _, _ in PROTECTED])
def test_every_protected_route_401s_without_a_cookie(client, method, _t, path, kwargs):
    res = client.request(method, path, **kwargs)
    assert res.status_code != 422, (
        f"{method} {path} returned 422 -- the test body does not pass validation, so this "
        "proves nothing about whether the auth dependency ran")
    assert res.status_code == 401


@pytest.mark.parametrize("method,_t,path,kwargs", PROTECTED, ids=[p for _, p, _, _ in PROTECTED])
def test_every_protected_route_answers_with_a_cookie(authed_client, method, _t, path, kwargs):
    res = authed_client.request(method, path, **kwargs)
    assert res.status_code != 401, f"{method} {path} refused a signed-in caller"


def test_the_route_table_covers_every_route_the_app_serves(app):
    """Walks the OpenAPI schema (every APIRoute the app builds, regardless of which router it
    came from) and asserts the result is EXACTLY PUBLIC | PROTECTED. A new router that forgets
    `dependencies=AUTHENTICATED` fails here, naming the path -- it does not slip through.

    WebSocket routes (/ws/quotes, /ws/messages) never appear in an OpenAPI schema and are
    pinned by their own dedicated tests below instead.
    """
    schema = app.openapi()
    found = {
        (method.upper(), path)
        for path, methods in schema["paths"].items()
        for method in methods
        if method.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH")
    }
    expected = {(m, p) for m, p in PUBLIC} | {(m, t) for m, t, _, _ in PROTECTED}
    assert found == expected


# --- /ws/quotes (O2) -------------------------------------------------------------------

def test_ws_quotes_refuses_an_anonymous_client(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/quotes"):
            pass


def test_ws_quotes_accepts_a_signed_in_client_and_sends_a_snapshot(authed_client):
    with authed_client.websocket_connect("/ws/quotes") as ws:
        frame = ws.receive_json()
        assert frame["type"] == "snapshot"


def test_ws_quotes_refuses_past_the_client_cap(authed_client, monkeypatch):
    from server.routers import stream as stream_router
    monkeypatch.setattr(stream_router.config, "STREAM_MAX_CLIENTS", 0)
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with authed_client.websocket_connect("/ws/quotes"):
            pass


# --- AC11: Origin validation on both WebSocket upgrades --------------------------------
#
# The threat is cross-site WebSocket hijacking: SameSite=Lax does not stop a top-level
# cross-site page from opening a socket, so the browser still attaches the session cookie.
# Every test below that connects with a signed-in client and a hostile Origin is the actual
# threat model -- a valid session must not save a cross-origin handshake.

def test_ws_quotes_refuses_a_cross_origin_handshake(authed_client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with authed_client.websocket_connect(
            "/ws/quotes", headers={"origin": "https://evil.example"}
        ):
            pass


def test_ws_messages_refuses_a_cross_origin_handshake(authed_client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with authed_client.websocket_connect(
            "/ws/messages", headers={"origin": "https://evil.example"}
        ):
            pass


def test_ws_quotes_accepts_a_matching_origin(authed_client):
    with authed_client.websocket_connect(
        "/ws/quotes", headers={"origin": "http://testserver"}
    ) as ws:
        frame = ws.receive_json()
        assert frame["type"] == "snapshot"


def test_ws_quotes_accepts_a_handshake_with_no_origin_header(authed_client):
    # Pins the deliberate decision in websocket_origin_allowed: a missing Origin is allowed
    # because every browser sends one, and starlette's TestClient (used by every other
    # WebSocket test in this suite) sends none. "Hardening" this to refuse would silently
    # break every other test here with no explanation of why the rule was the way it was.
    with authed_client.websocket_connect("/ws/quotes") as ws:
        frame = ws.receive_json()
        assert frame["type"] == "snapshot"


def test_an_explicit_allowlist_entry_is_accepted(authed_client, monkeypatch):
    from server.routers import stream as stream_router
    monkeypatch.setattr(stream_router.config, "WS_ALLOWED_ORIGINS", "https://terminal.example")
    with authed_client.websocket_connect(
        "/ws/quotes", headers={"origin": "https://terminal.example"}
    ) as ws:
        frame = ws.receive_json()
        assert frame["type"] == "snapshot"


# --- the docs gate (A11), belt and braces with test_security_headers.py ----------------

def test_docs_are_not_reachable_anonymously(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path
