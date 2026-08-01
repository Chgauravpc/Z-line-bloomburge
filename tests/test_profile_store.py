"""Storing and reading a user profile.

Sub-plan 6.3 of the adaptive terminal: the store, and the endpoint that reads and replaces it.
The guard that once asserted NOTHING consumed the profile has been inverted now that 6.4 landed
-- it existed so the step which changes what users see could not arrive quietly, and it fired.

This is also the first use of the migration ladder from P1-a, so it doubles as proof that the
ladder actually carries a second migration rather than merely existing.
"""

import json
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db
from server.routers import auth as auth_router
from server.routers import profile as profile_router


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "profiles.db")
    db.init_db()
    # A5: test_one_users_profile_is_not_another_users registers a SECOND user ("ada" is the
    # bootstrap admin here); this file is about profile isolation, not registration control.
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(profile_router.router)
    return TestClient(app)


@pytest.fixture
def authed(client):
    client.post("/api/auth/register", json={"username": "ada", "password": "correct-horse-1"})
    return client


def test_the_ladder_carries_the_second_migration(tmp_path):
    """P1-a existed so that this moment would be ordinary. It is the first append -- later
    appends (auth hardening) are covered by their own tests in test_db_migrations.py, so this
    one only pins that migration 2 specifically still lands `user_profiles`."""
    path = tmp_path / "ladder.db"
    assert db.init_db(path) == len(db.MIGRATIONS)
    with sqlite3.connect(path) as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "user_profiles" in tables


def test_an_existing_v1_database_gains_the_table_without_losing_accounts(tmp_path):
    """The upgrade path for a database that has already shipped: it is at version 1 with real
    users in it, and migration 2 must add a table beside them rather than disturb them."""
    path = tmp_path / "upgrade.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(db.MIGRATIONS[0])
        conn.execute("PRAGMA user_version = 1")
        conn.execute("INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)",
                     ("ada", b"hash", "2026-01-01T00:00:00Z"))
        conn.commit()

    assert db.init_db(path) == len(db.MIGRATIONS)

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT username FROM users").fetchall() == [("ada",)]
        assert conn.execute("SELECT COUNT(*) FROM user_profiles").fetchone()[0] == 0


def test_a_user_who_has_said_nothing_reads_as_empty_rather_than_missing(authed):
    """No profile is a supported state, not a 404. The terminal is the default one for them."""
    r = authed.get("/api/profile")
    assert r.status_code == 200
    assert r.json()["profile"] == {"role": None, "intent": None, "industries": []}


def test_a_profile_survives_being_written_and_read_back(authed):
    put = authed.put("/api/profile", json={
        "role": "credit", "intent": "diligence_filings", "industries": ["Utilities", "Energy"]})
    assert put.status_code == 200
    got = authed.get("/api/profile").json()["profile"]
    assert got["role"] == "credit"
    assert got["intent"] == "diligence_filings"
    assert sorted(got["industries"]) == ["Energy", "Utilities"]


def test_writing_twice_replaces_rather_than_accumulates(authed):
    authed.put("/api/profile", json={"role": "credit", "industries": ["Utilities"]})
    authed.put("/api/profile", json={"role": "trading", "industries": ["Energy"]})
    got = authed.get("/api/profile").json()["profile"]
    assert got["role"] == "trading"
    assert got["industries"] == ["Energy"]


def test_an_empty_body_clears_the_profile(authed):
    authed.put("/api/profile", json={"role": "credit", "industries": ["Utilities"]})
    authed.put("/api/profile", json={})
    assert authed.get("/api/profile").json()["profile"] == {
        "role": None, "intent": None, "industries": []}


def test_an_invalid_profile_is_refused_with_every_problem_at_once(authed):
    """One round trip per form submission, not one per mistake."""
    r = authed.put("/api/profile", json={"role": "wizard", "industries": ["Atlantis"]})
    assert r.status_code == 400
    problems = r.json()["detail"]["problems"]
    assert len(problems) == 2
    assert any("role must be one of" in p for p in problems)
    assert any("Atlantis" in p for p in problems)
    # And nothing was written on the way to being refused.
    assert authed.get("/api/profile").json()["profile"]["role"] is None


def test_the_options_ship_with_the_profile_so_no_client_hardcodes_them(authed):
    """Industries especially: derived from the universe, so a list typed into the frontend
    would be a copy free to drift from what the backend actually tags."""
    options = authed.get("/api/profile").json()["options"]
    assert "credit" in options["roles"]
    assert len(options["industries"]) == 11
    assert "Utilities" in options["industries"]


def test_a_profile_belongs_to_somebody_so_anonymous_is_refused(client):
    """The strict dependency here, unlike the copilots.

    Not an inconsistency: a copilot serves anybody who asks, and there is no such thing as an
    anonymous person's profile. The consequence -- personalisation requires an account, and a
    logged-out visitor keeps today's terminal -- is P1-d, decided and written down rather than
    discovered when someone wonders why the setting will not save.
    """
    assert client.get("/api/profile").status_code == 401
    assert client.put("/api/profile", json={"role": "credit"}).status_code == 401


def test_one_users_profile_is_not_another_users(client):
    client.post("/api/auth/register", json={"username": "ada", "password": "correct-horse-1"})
    client.put("/api/profile", json={"role": "credit"})
    client.post("/api/auth/logout")

    client.post("/api/auth/register", json={"username": "grace", "password": "correct-horse-2"})
    assert client.get("/api/profile").json()["profile"]["role"] is None


def test_a_corrupt_industries_column_reads_as_absent_rather_than_crashing(authed, tmp_path):
    """The row could predate a vocabulary change or have been edited by hand. This database
    cannot be rebuilt, so a bad value must degrade rather than take the endpoint down."""
    authed.put("/api/profile", json={"role": "credit", "industries": ["Utilities"]})
    with sqlite3.connect(db.DB_PATH) as conn:
        conn.execute("UPDATE user_profiles SET industries = ?", ("not json at all",))
        conn.commit()
    got = authed.get("/api/profile")
    assert got.status_code == 200
    assert got.json()["profile"]["industries"] == []
    assert got.json()["profile"]["role"] == "credit", "the rest of the row still reads"


def test_the_copilots_read_the_profile_through_the_shared_seam():
    """This test used to assert NOTHING read the profile. It fired when 6.4 landed, which was
    the point of writing it -- the guard existed so that the step which changes what users see
    could not arrive quietly.

    Inverted rather than deleted, and pinned to the shared reader: each copilot growing its own
    query is how two subtly different notions of "this user's profile" appear.
    """
    import inspect
    from server.routers import copilot, model_copilot
    for module in (copilot, model_copilot):
        src = inspect.getsource(module)
        assert "prompt_lines_for" in src, f"{module.__name__} stopped reading the profile"
        assert "user_profiles" not in src, (
            f"{module.__name__} queries the table directly -- go through prompt_lines_for so "
            f"there is one definition of what a profile means to a prompt")


def test_the_industries_column_is_json_so_it_can_be_read_back_as_a_list(authed):
    """SQLite has no array type; the choice is JSON in TEXT. Pinned so a future change to a
    delimited string does not silently break every profile already stored."""
    authed.put("/api/profile", json={"industries": ["Utilities", "Energy"]})
    with sqlite3.connect(db.DB_PATH) as conn:
        raw = conn.execute("SELECT industries FROM user_profiles").fetchone()[0]
    assert json.loads(raw) == ["Utilities", "Energy"]


def test_the_layout_ships_with_the_profile(authed):
    """So a client renders the order the server derived rather than deriving its own -- one
    definition of what a role means, not one per surface that cares."""
    plain = authed.get("/api/profile").json()["layout"]
    assert plain["personalised"] is False
    assert plain["order"] == plain["default"]

    authed.put("/api/profile", json={"role": "credit"})
    tuned = authed.get("/api/profile").json()["layout"]
    assert tuned["personalised"] is True
    assert tuned["order"][0] == "model"
    assert set(tuned["order"]) == set(plain["default"]), "reordered, not shortened"
    assert tuned["default"] == plain["default"], "the way back is still offered"


def test_the_defaults_ship_with_the_profile(authed):
    plain = authed.get("/api/profile").json()["defaults"]
    assert plain["screener"] == {}
    assert plain["alertThresholdPct"] == 3.0

    authed.put("/api/profile", json={"role": "trading", "industries": ["Utilities"]})
    tuned = authed.get("/api/profile").json()["defaults"]
    assert tuned["screener"] == {"sector": "Utilities"}
    assert tuned["alertThresholdPct"] == 1.5


def test_the_alerts_endpoint_applies_and_reports_the_users_threshold(tmp_path, monkeypatch):
    """The header has to name the cut that was actually used, or the UI shows one number while
    the endpoint applied another -- which is worse than not personalising at all.

    And the direction is the assertion worth having: a finer tripwire shows MORE rows. If
    personalisation ever starts removing alerts, this goes red.
    """
    from server import stream_client
    from server.routers import news as news_router

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "alerts.db")
    db.init_db()
    monkeypatch.setattr(stream_client, "merged_quotes",
                        lambda: {"AAA": {"p": 10.0, "chg": 2.0}, "BBB": {"p": 20.0, "chg": 5.0}})

    app = FastAPI()
    for r in (auth_router.router, profile_router.router, news_router.router):
        app.include_router(r)
    c = TestClient(app)

    anon = c.get("/api/alerts")
    assert anon.headers["X-Alert-Threshold-Pct"] == "3.0"
    assert {a["t"] for a in anon.json()} == {"BBB"}, "the 2% move is below the house default"

    c.post("/api/auth/register", json={"username": "ada", "password": "correct-horse-1"})
    c.put("/api/profile", json={"role": "trading"})
    tuned = c.get("/api/alerts")
    assert tuned.headers["X-Alert-Threshold-Pct"] == "1.5"
    assert {a["t"] for a in tuned.json()} == {"AAA", "BBB"}, "a finer tripwire shows MORE"
