"""A variable the container never receives is the quietest deployment bug this repo has.

docker-compose does not pass the operator's shell environment through to a service; only the
keys listed under `environment:` arrive. Everything else is silently unset **inside** the
container while being perfectly set outside it, so the deploy looks healthy and one feature is
simply dead.

That has now happened three times: semantic search (missing `EMBEDDINGS_API_KEY`), an empty SEC
contact (`ZLCG_SEC_USER_AGENT`), and -- caught before it shipped -- AUTH12's three Supabase
variables, without which sign-in answers 503 for everyone while `/api/healthz` still reports
"ok", because liveness deliberately touches no upstream. `docker-compose.yml`'s own comment
describes the trap; this is the check that enforces it.

Two assertions, and the second is what keeps the first from rotting: every name below must be
forwarded, AND every name below must actually be read by `server/config.py`. Without the second,
renaming a setting leaves a list that passes while guarding nothing.
"""

import re
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
_COMPOSE = _REPO_ROOT / "docker-compose.yml"
_CONFIG = _REPO_ROOT / "server" / "config.py"

# Not "every setting" -- that would be noise, since most have defaults a deployment is happy
# with. These are the ones where the container being unable to receive them is either an
# outage or a security posture nobody chose.
REQUIRED_IN_COMPOSE = {
    # Without these three, nobody can log in at all (AUTH12). Hard outage, healthz still green.
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
    # The application database.
    "DATABASE_URL",
    # Both AUTH12 cookies carry bearer credentials; this defaults to False, so a TLS deployment
    # that cannot set it ships them without `Secure`.
    "ZLCG_SESSION_COOKIE_SECURE",
    # Defaults False. Behind a reverse proxy that means every per-IP rate limit keys on the
    # proxy's address and all callers share one bucket (A6).
    "ZLCG_TRUST_PROXY_IP",
    # An operator must be able to close registration on a live deployment (AC5).
    "ZLCG_REGISTRATION_MODE",
    # U4: without it the reset endpoint still answers 200 and mails nothing.
    "RESEND_API_KEY",
}


def _forwarded_env_keys() -> set[str]:
    compose = yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))
    env = compose["services"]["zlcg"]["environment"]
    # Mapping form (`KEY: value`) is what this file uses; list form (`- KEY=value`) is handled
    # so a future reformat does not silently empty this check.
    if isinstance(env, dict):
        return set(env)
    return {str(item).split("=", 1)[0] for item in env}


def _settings_config_reads() -> set[str]:
    return set(re.findall(r'_env_(?:str|int|bool|float)\(\s*"([A-Z0-9_]+)"', _CONFIG.read_text(encoding="utf-8")))


@pytest.mark.parametrize("name", sorted(REQUIRED_IN_COMPOSE))
def test_the_container_can_actually_receive_this_setting(name):
    forwarded = _forwarded_env_keys()
    assert name in forwarded, (
        f"{name} is not forwarded in docker-compose.yml's `zlcg` service, so a compose "
        f"deployment cannot set it -- it will be unset inside the container even when the "
        f"operator has it in their shell. Add `{name}: ${{{name}:-}}` to the environment block."
    )


@pytest.mark.parametrize("name", sorted(REQUIRED_IN_COMPOSE - {"DATABASE_URL", "RESEND_API_KEY"}))
def test_the_required_list_still_matches_what_config_reads(name):
    """The anti-rot half. `DATABASE_URL` and `RESEND_API_KEY` are read by `server/db.py` and
    `server/mailer.py` rather than through config.py's helpers, so they are exempt by name."""
    assert name in _settings_config_reads(), (
        f"{name} is listed as required above but server/config.py no longer reads it. Either it "
        f"was renamed -- in which case this list is now guarding nothing and must be updated -- "
        f"or it moved, in which case add it to the exemption in this test."
    )


def test_an_empty_forwarded_value_falls_through_to_the_code_default():
    """Why `${VAR:-}` is safe to add for a setting that HAS a default.

    Compose substitutes an unset variable as the empty string rather than omitting the key, so
    forwarding a setting means the container always receives it -- possibly as "". That is only
    harmless because every helper in config.py treats "" as absent. If that ever changes,
    forwarding an optional setting would start overriding its default with nothing, and this
    catches it.
    """
    from server.config import _env_bool, _env_int, _env_str

    import os

    os.environ["ZLCG_TEST_EMPTY_PROBE"] = ""
    try:
        assert _env_str("ZLCG_TEST_EMPTY_PROBE", "fallback") == "fallback"
        assert _env_int("ZLCG_TEST_EMPTY_PROBE", 7) == 7
        assert _env_bool("ZLCG_TEST_EMPTY_PROBE", True) is True
    finally:
        del os.environ["ZLCG_TEST_EMPTY_PROBE"]
