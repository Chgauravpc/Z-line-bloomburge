"""The copilots know who is asking -- and still answer when nobody is.

P1-c of the adaptive terminal (CLAUDE.md section 6.2). This step makes identity AVAILABLE in the
two copilot endpoints and changes no answer; consuming it is section 6.4.

The assertion that matters is the anonymous one. Everything except the MSG tab works logged-out
today, and the easy mistake here is `get_current_user`, which turns the AI console into a 401 for
every anonymous visitor -- a worse product than no personalisation at all. So `None` is an
ordinary supported state rather than a failure, and these tests pin the behaviour (a real answer
comes back) rather than the wiring (a dependency is declared), because only the first of those is
what anyone actually cares about.
"""

import pytest
from fastapi import Cookie, FastAPI
from fastapi.testclient import TestClient

from server import auth, config, db, llm
from server.routers import copilot, model_copilot


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "identity.db")
    db.init_db()
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "run_tools", lambda *a, **k: "an answer")
    monkeypatch.setattr(config, "MODELING_ENABLED", True)

    app = FastAPI()
    app.include_router(copilot.router)
    app.include_router(model_copilot.router)
    return TestClient(app)


def _login(client, username="ada"):
    client.post("/api/auth/register", json={"username": username, "password": "correct-horse-1"})
    return client


@pytest.fixture
def authed_client(app_client):
    app = app_client.app
    from server.routers import auth as auth_router
    app.include_router(auth_router.router)
    _login(app_client)
    return app_client


_ENDPOINTS = [
    ("/api/copilot", {"question": "what is the 10 year yield"}),
    ("/api/model/chat", {"question": "build me a dcf"}),
]


@pytest.mark.parametrize("path,body", _ENDPOINTS)
def test_an_anonymous_question_still_gets_a_real_answer(app_client, path, body):
    """The regression that matters. `get_current_user` here would 401 every logged-out visitor."""
    r = app_client.post(path, json=body)
    assert r.status_code == 200, f"{path} refused an anonymous question"
    assert r.json().get("answer"), "an anonymous question came back with no answer"


@pytest.mark.parametrize("path,body", _ENDPOINTS)
def test_an_authenticated_question_gets_the_same_kind_of_answer(authed_client, path, body):
    r = authed_client.post(path, json=body)
    assert r.status_code == 200
    assert r.json().get("answer")


@pytest.mark.parametrize("path,body", _ENDPOINTS)
def test_a_logged_in_user_actually_arrives_in_the_handler(authed_client, path, body):
    """Identity has to ARRIVE, or section 6.4 has nothing to consume.

    Through `dependency_overrides` rather than monkeypatching the module attribute: FastAPI
    captures the dependency when the route is declared, so patching the name afterwards changes
    nothing and the test would pass against an endpoint that never asked for a user at all.

    Asserts the resolved value is a real user, not merely that something was resolved -- the
    weaker version stays green if the cookie stops being read and everyone becomes anonymous.
    """
    seen = []
    app = authed_client.app

    def spy(zlcg_session: str | None = Cookie(default=None)):
        user = auth.user_for_token(zlcg_session)
        seen.append(user)
        return user

    app.dependency_overrides[auth.get_current_user_optional] = spy
    try:
        r = authed_client.post(path, json=body)
    finally:
        app.dependency_overrides.clear()

    assert r.status_code == 200
    assert seen, f"{path} never resolved a user at all"
    assert seen[0] is not None, "a logged-in request resolved to anonymous"
    assert seen[0]["username"] == "ada"


def test_an_invalid_session_cookie_is_anonymous_rather_than_an_error(app_client):
    """A stale or forged cookie must degrade to 'nobody', not to a 401 or a 500. Sessions
    expire, and an expired one should quietly stop personalising rather than lock the terminal."""
    app_client.cookies.set(auth.SESSION_COOKIE, "not-a-real-token")
    r = app_client.post("/api/copilot", json={"question": "hello"})
    assert r.status_code == 200
    assert r.json().get("answer")


def test_neither_ask_endpoint_uses_the_strict_dependency():
    """Pinned by name, because this is the one substitution that looks harmless in review and
    logs every anonymous user out of the AI console.

    Scoped to the two ask/chat handlers specifically, not the whole module: A3 gave
    model_copilot's upload/download endpoints their OWN, correct use of the strict
    dependency (an artifact belongs to somebody), which is a different property from "can an
    anonymous user still ask a question" and must not make this test fail."""
    import inspect
    for fn in (copilot.ask, model_copilot.chat):
        src = inspect.getsource(fn)
        assert "Depends(get_current_user_optional)" in src
        assert "Depends(get_current_user)" not in src, (
            f"{fn.__qualname__} uses the strict dependency -- anonymous users would get a 401")
