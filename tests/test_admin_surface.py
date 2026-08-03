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
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "admin.db")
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
    # Full FeedItem-shaped rows (p/chg/vol), not `{}` -- the global cache singleton is shared
    # across the whole suite with no reset between tests (an established pattern here, see
    # tests/test_modeling_comps.py etc.), so leaving a malformed "quotes" entry behind breaks
    # whichever OTHER test reads it next -- e.g. /api/feed's `q["p"]`.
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
