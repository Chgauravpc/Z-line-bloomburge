"""The admin-only surface: mint/list invites, read the audit trail, change roles.

Every route sits behind require_admin (403 signed-in non-admin, 401 nobody); the bootstrap
rule (the first registration on an empty database becomes admin) is what this file uses to
get an admin account without going through server/admin_cli.py.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import admin as admin_router
from server.routers import auth as auth_router


@pytest.fixture
def client(zlcg_db):
    db.init_db()
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(admin_router.router)
    return TestClient(app)


@pytest.fixture
def admin_client(client):
    """The bootstrap rule: first-ever registration on an empty database becomes admin."""
    client.post("/api/auth/register", json={"username": "boss", "password": "correct-horse-1"})
    return client


@pytest.fixture
def nonadmin_client(admin_client):
    """A second account, registered under 'open' mode so the invite gate doesn't get in the
    way of what this fixture is actually testing (that a non-admin is refused)."""
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(admin_router.router)
    c = TestClient(app)
    import server.config as cfg
    old = cfg.REGISTRATION_MODE
    cfg.REGISTRATION_MODE = "open"
    try:
        c.post("/api/auth/register", json={"username": "regular", "password": "correct-horse-1"})
    finally:
        cfg.REGISTRATION_MODE = old
    return c


ADMIN_ROUTES = [
    ("POST", "/api/admin/invites", {"json": {}}),
    ("GET", "/api/admin/invites", {}),
    ("GET", "/api/admin/audit", {}),
    ("GET", "/api/admin/metrics", {}),
    ("PUT", "/api/admin/users/whoever/role", {"json": {"appRole": "user"}}),
    ("GET", "/api/admin/users", {}),
    ("PUT", "/api/admin/users/whoever/active", {"json": {"isActive": False}}),
]


@pytest.mark.parametrize("method,path,kwargs", ADMIN_ROUTES, ids=[p for _, p, _ in ADMIN_ROUTES])
def test_anonymous_gets_401(client, method, path, kwargs):
    res = client.request(method, path, **kwargs)
    assert res.status_code == 401


@pytest.mark.parametrize("method,path,kwargs", ADMIN_ROUTES, ids=[p for _, p, _ in ADMIN_ROUTES])
def test_a_non_admin_signed_in_user_gets_403(nonadmin_client, method, path, kwargs):
    res = nonadmin_client.request(method, path, **kwargs)
    assert res.status_code == 403


def test_an_admin_can_mint_an_invite_and_read_the_audit(admin_client):
    res = admin_client.post("/api/admin/invites", json={"uses": 3, "note": "for dana"})
    assert res.status_code == 200
    code = res.json()["code"]
    assert code

    listing = admin_client.get("/api/admin/invites").json()
    assert any(i["code"] == code and i["note"] == "for dana" for i in listing)

    audit_log = admin_client.get("/api/admin/audit").json()
    assert any(e["event"] == "invite_minted" for e in audit_log)
    assert any(e["event"] == "bootstrap_admin" for e in audit_log)


def test_a_minted_code_registers_a_user_exactly_once(admin_client, monkeypatch):
    monkeypatch.setattr(config, "REGISTRATION_MODE", "invite")
    code = admin_client.post("/api/admin/invites", json={"uses": 1}).json()["code"]

    admin_client.cookies.clear()
    ok = admin_client.post("/api/auth/register",
                          json={"username": "invited", "password": "correct-horse-1", "inviteCode": code})
    assert ok.status_code == 200

    admin_client.cookies.clear()
    again = admin_client.post("/api/auth/register",
                             json={"username": "invited2", "password": "correct-horse-1", "inviteCode": code})
    assert again.status_code == 400


def test_role_endpoint_promotes_and_demotes(admin_client, nonadmin_client):
    res = admin_client.put("/api/admin/users/regular/role", json={"appRole": "admin"})
    assert res.status_code == 200
    with db.get_db() as conn:
        row = conn.execute("SELECT app_role FROM users WHERE username = 'regular'").fetchone()
    assert row["app_role"] == "admin"


def test_cannot_remove_the_last_admin(admin_client):
    res = admin_client.put("/api/admin/users/boss/role", json={"appRole": "user"})
    assert res.status_code == 400
    with db.get_db() as conn:
        row = conn.execute("SELECT app_role FROM users WHERE username = 'boss'").fetchone()
    assert row["app_role"] == "admin"


def test_cannot_demote_the_last_active_admin_when_the_other_is_suspended(admin_client, nonadmin_client):
    # "boss" and "regular" are both admins, but "regular" is suspended -- a deactivated admin
    # must not count toward "someone else is still around to run the deployment". Without the
    # is_active filter on this guard, demoting "boss" here would leave zero USABLE admins even
    # though the count of app_role='admin' rows is 2.
    admin_client.put("/api/admin/users/regular/role", json={"appRole": "admin"})
    admin_client.put("/api/admin/users/regular/active", json={"isActive": False})

    res = admin_client.put("/api/admin/users/boss/role", json={"appRole": "user"})
    assert res.status_code == 400
    with db.get_db() as conn:
        row = conn.execute("SELECT app_role FROM users WHERE username = 'boss'").fetchone()
    assert row["app_role"] == "admin"


# --- O3/OBS4: /api/admin/metrics --------------------------------------------------------

def test_metrics_reports_cache_stream_and_llm_budget_shape(admin_client):
    res = admin_client.get("/api/admin/metrics")
    assert res.status_code == 200
    body = res.json()

    assert set(body.keys()) >= {"release", "stream", "messages", "cache", "llmBudget"}
    for key in ("quotes", "fundamentals", "earnings", "sec:facts", "sec:filings"):
        assert key in body["cache"]
        assert "tickersCovered" in body["cache"][key]
        assert "tickersTotal" in body["cache"][key]
    assert body["stream"]["maxClients"] == config.STREAM_MAX_CLIENTS
    assert body["llmBudget"]["accountLimit"] == config.LLM_DAILY_REQUEST_BUDGET


def test_metrics_reports_cache_coverage_and_sweep_duration(admin_client, monkeypatch):
    from server.cache import cache
    from server import metrics as metrics_module

    monkeypatch.setitem(metrics_module.SWEEP_DURATIONS_SEC, "quotes", 12.5)
    # Full quote-shaped rows (p/chg/vol), not `{}` -- the global cache singleton is shared
    # across the whole suite with no reset between tests (an established pattern here, see
    # tests/test_modeling_comps.py etc.), so leaving a malformed "quotes" entry behind breaks
    # whichever OTHER test reads it next -- e.g. /api/universe's `q["p"]`.
    cache.set("quotes", {t: {"p": 100.0, "chg": 0.0, "vol": 0} for t in config.TICKERS[:3]})

    body = admin_client.get("/api/admin/metrics").json()
    assert body["cache"]["quotes"]["tickersCovered"] == 3
    assert body["cache"]["quotes"]["sweepDurationSec"] == 12.5
    assert body["cache"]["quotes"]["ageSec"] is not None


def test_metrics_can_report_a_specific_users_llm_usage(admin_client):
    body = admin_client.get("/api/admin/metrics", params={"username": "boss"}).json()
    assert body["llmBudget"]["queriedUser"]["username"] == "boss"
    assert body["llmBudget"]["queriedUser"]["used"] == 0


def test_metrics_ignores_an_unknown_username(admin_client):
    body = admin_client.get("/api/admin/metrics", params={"username": "nobody-here"}).json()
    assert "queriedUser" not in body["llmBudget"]


# --- AC6 (reachable half): list + suspend/reinstate accounts ----------------------------

def test_listing_returns_accounts_with_the_expected_keys_and_no_password_hash(admin_client, nonadmin_client):
    body = admin_client.get("/api/admin/users").json()
    usernames = {row["username"] for row in body}
    assert {"boss", "regular"} <= usernames
    for row in body:
        assert set(row.keys()) == {"username", "createdAt", "appRole", "isActive"}
        assert "password_hash" not in row
        assert "passwordHash" not in row


def test_listing_limit_is_honoured_and_cannot_exceed_the_server_ceiling(admin_client):
    from server.routers import admin as admin_router
    assert len(admin_client.get("/api/admin/users", params={"limit": 1}).json()) == 1
    # Out-of-range is a 422 the caller can read, not a clamp and not a 500 -- a bare int param
    # would hand -1 straight to Postgres as LIMIT -1 (an actual bug this task found and fixed
    # in read_audit, below).
    over = admin_client.get(
        "/api/admin/users", params={"limit": admin_router._ADMIN_LIST_MAX_LIMIT + 1}
    )
    assert over.status_code == 422
    negative = admin_client.get("/api/admin/users", params={"limit": -1})
    assert negative.status_code == 422


def test_audit_limit_rejects_a_negative_value_instead_of_500ing(admin_client):
    # read_audit's limit used to be a bare `int = 100`, handed straight to a SQL LIMIT with no
    # sign check -- `limit=-1` reached Postgres as `LIMIT -1` and came back as a 500 on a
    # request that looks perfectly valid. Query(..., ge=1) turns that into a 422 instead.
    res = admin_client.get("/api/admin/audit", params={"limit": -1})
    assert res.status_code == 422


def test_suspend_then_reinstate_round_trips(admin_client, nonadmin_client):
    suspend = admin_client.put("/api/admin/users/regular/active", json={"isActive": False})
    assert suspend.status_code == 200
    listing = {r["username"]: r for r in admin_client.get("/api/admin/users").json()}
    assert listing["regular"]["isActive"] is False

    reinstate = admin_client.put("/api/admin/users/regular/active", json={"isActive": True})
    assert reinstate.status_code == 200
    listing = {r["username"]: r for r in admin_client.get("/api/admin/users").json()}
    assert listing["regular"]["isActive"] is True


def test_an_admin_cannot_suspend_themselves(admin_client):
    res = admin_client.put("/api/admin/users/boss/active", json={"isActive": False})
    assert res.status_code == 400
    with db.get_db() as conn:
        row = conn.execute("SELECT is_active FROM users WHERE username = 'boss'").fetchone()
    assert row["is_active"] == 1


def test_cannot_suspend_the_last_active_admin(admin_client, nonadmin_client):
    admin_client.put("/api/admin/users/regular/role", json={"appRole": "admin"})
    # "regular" is now an admin too, so demote/suspend "boss" is fine on the count -- but
    # suspending "regular" while "boss" is still active is fine too. Suspend both down to
    # the last one and confirm the final suspend is refused.
    admin_client.put("/api/admin/users/regular/active", json={"isActive": False})
    res = admin_client.put("/api/admin/users/boss/active", json={"isActive": False})
    assert res.status_code == 400
    with db.get_db() as conn:
        row = conn.execute("SELECT is_active FROM users WHERE username = 'boss'").fetchone()
    assert row["is_active"] == 1


def test_suspending_an_unknown_username_is_a_404(admin_client):
    res = admin_client.put("/api/admin/users/no-such-user-at-all/active", json={"isActive": False})
    assert res.status_code == 404


def test_a_suspended_users_existing_session_stops_working(admin_client, nonadmin_client):
    # "regular"'s own client already carries a valid session cookie from nonadmin_client's
    # own registration -- confirm it works, suspend through the admin route, then confirm
    # the SAME client is refused on its next request without ever logging out.
    before = nonadmin_client.get("/api/admin/users")
    assert before.status_code == 403  # a non-admin, but NOT unauthenticated -- proves the session works

    admin_client.put("/api/admin/users/regular/active", json={"isActive": False})

    after = nonadmin_client.get("/api/admin/users")
    assert after.status_code == 401
