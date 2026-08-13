"""The copilot HANDLERS still answer when nobody is logged in -- at the handler layer only.

P1-c of the adaptive terminal (CLAUDE.md section 6.2). This step makes identity AVAILABLE in the
two copilot endpoints and changes no answer; consuming it is section 6.4.

**AUTH10 correction.** This file's `app_client` fixture mounts a BARE router
(`FastAPI(); app.include_router(copilot.router)`), the same pattern
`tests/test_auth_authorization.py`'s own docstring warns about: a dependency added at
`include_router()` in `server/main.py` reaches nothing mounted this way. Since A1,
`server/main.py` wires `copilot.router`/`model_copilot.router` through the strict
`AUTHENTICATED` dependency -- so in the REAL, wired app, an anonymous caller gets a 401 before
`ask`/`chat` ever runs, and `tests/test_auth_authorization.py` is what pins that. Everything
below tests a narrower, still-true claim: the handlers THEMSELVES declare the optional
dependency and degrade gracefully to `user=None` if that router-level guard is ever removed or
if this router is ever mounted somewhere it isn't. That is worth pinning on its own -- the
easy mistake inside the handler is still `get_current_user`, which would 401 unconditionally
regardless of what wraps it -- but it is no longer, and should not be read as, a description of
what an anonymous production caller experiences today.
"""

import pytest
from fastapi import Cookie, FastAPI
from fastapi.testclient import TestClient

from server import auth, config, db, llm
from tests.conftest import force_cookie
from server.routers import copilot, model_copilot


@pytest.fixture
def app_client(zlcg_db, monkeypatch):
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
def test_the_handler_itself_still_answers_an_anonymous_question(app_client, path, body):
    """Pins the HANDLER's own fallback, against the bare router this fixture mounts -- not
    what an anonymous caller gets from the real app (that's 401 since A1; see
    tests/test_auth_authorization.py). `get_current_user` here would 401 unconditionally,
    which is the regression this guards against at the handler layer specifically."""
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

    def spy(access_token: str | None = Cookie(default=None, alias=config.ACCESS_COOKIE)):
        user = auth.user_for_access_token(access_token)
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
    """A stale or forged cookie must degrade to 'nobody', not to a 401 or a 500, AT THE HANDLER
    LAYER (again, this fixture's bare router -- the real app's router-level dependency has its
    own, separate handling of an invalid cookie). Sessions expire, and an expired one should
    quietly stop personalising rather than lock the terminal, if this handler is ever reached
    by a caller the router-level guard didn't already refuse."""
    # `force_cookie`, not `cookies.set`: this client happens to have an empty jar today, but the
    # moment someone adds a login above, a second cookie of the same name would coexist with this
    # one and the valid one would win -- and the test would still pass, having proved nothing.
    force_cookie(app_client, config.ACCESS_COOKIE, "not-a-real-token")
    r = app_client.post("/api/copilot", json={"question": "hello"})
    assert r.status_code == 200
    assert r.json().get("answer")


@pytest.mark.parametrize("path,body", _ENDPOINTS)
def test_the_real_wired_app_refuses_an_anonymous_caller(zlcg_db, path, body):
    """AUTH10. The property the rest of this file's docstring used to claim was false --
    proven directly here, not only by cross-reference to test_auth_authorization.py, so this
    file cannot drift back to implying anonymous access works in production."""
    db.init_db()
    from server.main import app as real_app
    r = TestClient(real_app).post(path, json=body)
    assert r.status_code == 401, f"{path} answered an anonymous caller in the real app"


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
