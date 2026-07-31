"""The profile reaches the two system prompts -- and nothing else changes.

Sub-plan 6.4. This is the first step of the adaptive terminal that alters what a user actually
gets back, and it was sequenced before any UI work for one reason: it is the cheapest way to find
out whether the profile data is worth anything at all, and the easiest to revert if it is not.

Two properties carry it:

  * **A user who set nothing sees no change.** Not "roughly the same" -- the prompt is asserted
    byte-identical to the one the endpoint sent before profiles existed. Anonymous visitors are
    the majority case here, since personalisation requires an account (P1-d).
  * **A preference never outranks a ground rule.** The data caveats are the four wrong answers
    this system has produced; "the user works in credit" must not soften one. Profile context is
    appended last AND framed as being about emphasis, because ordering alone is a convention and
    the framing is the instruction.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db, llm
from server.routers import auth as auth_router
from server.routers import copilot, model_copilot
from server.routers import profile as profile_router


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "prompts.db")
    db.init_db()
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(config, "MODELING_ENABLED", True)
    # A5: several tests here register a SECOND user ("ada" is the bootstrap admin; "grace"
    # would otherwise need an invite code). Personalisation, not registration control, is
    # what this file tests.
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")

    app = FastAPI()
    for r in (auth_router.router, profile_router.router, copilot.router, model_copilot.router):
        app.include_router(r)
    return TestClient(app)


@pytest.fixture
def prompts(monkeypatch):
    """Capture the system prompt each copilot actually sends."""
    seen: list[str] = []

    def spy(messages, *a, **k):
        seen.append(messages[0]["content"])
        return "an answer"

    monkeypatch.setattr(llm, "run_tools", spy)
    return seen


def _register(client, username):
    client.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})


_ASKS = [("/api/copilot", {"question": "how is it looking"}),
         ("/api/model/chat", {"question": "what can you build"})]


@pytest.mark.parametrize("path,body", _ASKS)
def test_an_anonymous_question_gets_exactly_the_prompt_it_always_did(client, prompts, path, body):
    client.post(path, json=body)
    assert len(prompts) == 1
    assert "ABOUT THIS USER" not in prompts[0]


@pytest.mark.parametrize("path,body", _ASKS)
def test_a_user_who_set_no_profile_gets_the_identical_prompt(client, prompts, path, body):
    """Byte-identical, not merely similar. Having an account must not personalise anything on
    its own -- the terminal changes when a user asks it to and not before."""
    client.post(path, json=body)
    anonymous = prompts[0]

    _register(client, "ada")
    client.post(path, json=body)
    assert prompts[1] == anonymous


@pytest.mark.parametrize("path,body", _ASKS)
def test_setting_a_profile_changes_the_prompt(client, prompts, path, body):
    _register(client, "ada")
    client.post(path, json=body)
    before = prompts[-1]

    client.put("/api/profile", json={"role": "credit", "industries": ["Utilities"]})
    client.post(path, json=body)
    after = prompts[-1]

    assert after != before
    assert "ABOUT THIS USER" in after
    assert "leverage" in after.lower(), "the credit role's own sentence is missing"
    assert "Utilities" in after


@pytest.mark.parametrize("path,body", _ASKS)
def test_two_users_get_materially_different_prompts(client, prompts, path, body):
    """The point of the whole feature, reduced to one assertion."""
    _register(client, "ada")
    client.put("/api/profile", json={"role": "credit"})
    client.post(path, json=body)
    credit = prompts[-1]
    client.post("/api/auth/logout")

    _register(client, "grace")
    client.put("/api/profile", json={"role": "trading"})
    client.post(path, json=body)
    trading = prompts[-1]

    assert credit != trading
    assert "leverage" in credit.lower()
    assert "options" in trading.lower()


def test_the_profile_is_appended_after_the_ground_rules_and_says_they_win():
    """Ordering AND framing. Ordering alone is a convention a later edit can reverse without
    noticing; the framing is an instruction the model reads."""
    lines = ["The user works in credit."]
    built = copilot._build_system_prompt(lines)
    assert built.index("GROUND RULES") < built.index("ABOUT THIS USER")
    assert "the caveat wins" in built
    assert built.index(copilot.DATA_CAVEATS) < built.index(lines[0])


def test_the_unpersonalised_prompt_is_unchanged_by_the_new_parameter():
    """`_build_system_prompt()` with no argument must still return what it always returned."""
    assert copilot._build_system_prompt() == copilot._build_system_prompt(None)
    assert copilot._build_system_prompt() == copilot._build_system_prompt([])
    assert "ABOUT THIS USER" not in copilot._build_system_prompt()


def test_the_modelling_prompt_refuses_to_licence_invented_figures():
    """This copilot's whole job is not supplying numbers nobody gave it. A profile must read as
    'suggest these models', never as 'assume a leverage ratio for them'."""
    built = model_copilot._system_prompt_for(None)
    assert built == model_copilot.SYSTEM_PROMPT

    preface = model_copilot._PROFILE_PREFACE.lower()
    assert "never licenses you to supply a number" in preface


def test_a_broken_profile_table_answers_unpersonalised_rather_than_failing(
        client, prompts, monkeypatch):
    """A copilot answering questions about live market data must not go down because a
    preferences table would not open. The honest degradation is yesterday's answer."""
    _register(client, "ada")
    client.put("/api/profile", json={"role": "credit"})

    import sqlite3

    def boom(_user_id):
        raise sqlite3.OperationalError("no such table: user_profiles")

    monkeypatch.setattr(profile_router, "_read", boom)
    r = client.post("/api/copilot", json={"question": "how is it looking"})

    assert r.status_code == 200
    assert r.json()["answer"]
    assert "ABOUT THIS USER" not in prompts[-1]


def test_an_unresolved_dependency_is_treated_as_anonymous():
    """Some existing tests call the handlers directly rather than over HTTP, so `user` arrives
    as an unresolved `Depends` sentinel. That has to read as 'nobody', not raise -- and it is
    also why this reads `user["id"]` rather than `.get`, since a real user is a sqlite3.Row and
    sqlite3.Row has no `.get` at all."""
    from fastapi import Depends
    assert profile_router.prompt_lines_for(Depends(lambda: None)) == []
    assert profile_router.prompt_lines_for(None) == []
    assert profile_router.prompt_lines_for({}) == []
