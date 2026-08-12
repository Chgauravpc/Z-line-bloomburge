"""server/config.py reads exactly five environment variables at import time (plus the ones
later phases add to this same block). Before this, config.py had zero `os.environ` reads --
every constant was hardcoded. This pins that the defaults reproduce today's behaviour exactly,
and that each env var actually takes effect on reload.

Config is a module-level singleton read by many other modules at THEIR import time, so a test
that reloads it must put it back the way it found it, or every later test in this session sees
the monkeypatched values.
"""

import importlib
import re
from pathlib import Path

import pytest

from server import config, db


@pytest.fixture(autouse=True)
def _restore_config():
    yield
    importlib.reload(config)


def test_defaults_match_todays_hardcoded_values():
    assert config.LLM_MODEL == "openai/gpt-oss-20b:free"
    assert config.LLM_MODEL_FALLBACK == "nvidia/nemotron-3-super-120b-a12b:free"
    assert config.LLM_MAX_TOKENS == 4000
    assert config.LLM_DAILY_REQUEST_BUDGET == 50
    assert config.LLM_DAILY_REQUEST_BUDGET_PER_USER == 12
    assert config.SESSION_COOKIE_SECURE is False
    assert config.DOCS_ENABLED is False
    assert config.CSP_MODE == "report"
    assert config.HSTS_ENABLED is False
    assert config.REGISTRATION_MODE == "invite"
    assert config.TRUST_PROXY_IP is False


# --- O4/B1: the remaining deployment settings -------------------------------------------

def test_o4_deployment_defaults_match_todays_hardcoded_values():
    assert config.ZLCG_ENV == "development"
    assert config.ZLCG_DATA_DIR == ""
    assert config.SEC_USER_AGENT == ""
    assert config.SPA_CLIENT_DIR == "zentinel-ai/dist/client"
    assert config.LOG_LEVEL == "INFO"
    assert config.STATE_BACKEND == "memory"
    assert config.REDIS_URL == ""
    assert config.GIT_SHA == "dev"
    for flag in ("STREAM_ENABLED", "SEC_ENABLED", "FERC_ENABLED", "EIA_ENABLED", "PUC_ENABLED",
                 "LLM_ENABLED", "EMBEDDINGS_ENABLED", "ANALYSIS_ENABLED", "MODELING_ENABLED"):
        assert getattr(config, flag) is True, flag


@pytest.mark.parametrize("env_name,attr,value,expected", [
    ("ZLCG_ENV", "ZLCG_ENV", "production", "production"),
    ("ZLCG_DATA_DIR", "ZLCG_DATA_DIR", "/var/lib/zlcg", "/var/lib/zlcg"),
    ("ZLCG_SEC_USER_AGENT", "SEC_USER_AGENT", "Someone Else someone@example.com",
     "Someone Else someone@example.com"),
    ("ZLCG_SPA_CLIENT_DIR", "SPA_CLIENT_DIR", "dist/client", "dist/client"),
    ("ZLCG_LOG_LEVEL", "LOG_LEVEL", "DEBUG", "DEBUG"),
    ("ZLCG_STATE_BACKEND", "STATE_BACKEND", "redis", "redis"),
    ("ZLCG_REDIS_URL", "REDIS_URL", "redis://localhost:6379/0", "redis://localhost:6379/0"),
    ("ZLCG_GIT_SHA", "GIT_SHA", "abc1234", "abc1234"),
])
def test_o4_env_var_takes_effect(monkeypatch, env_name, attr, value, expected):
    monkeypatch.setenv(env_name, value)
    importlib.reload(config)
    assert getattr(config, attr) == expected


@pytest.mark.parametrize("env_name,attr", [
    ("ZLCG_STREAM_ENABLED", "STREAM_ENABLED"),
    ("ZLCG_SEC_ENABLED", "SEC_ENABLED"),
    ("ZLCG_FERC_ENABLED", "FERC_ENABLED"),
    ("ZLCG_EIA_ENABLED", "EIA_ENABLED"),
    ("ZLCG_PUC_ENABLED", "PUC_ENABLED"),
    ("ZLCG_LLM_ENABLED", "LLM_ENABLED"),
    ("ZLCG_EMBEDDINGS_ENABLED", "EMBEDDINGS_ENABLED"),
    ("ZLCG_ANALYSIS_ENABLED", "ANALYSIS_ENABLED"),
    ("ZLCG_MODELING_ENABLED", "MODELING_ENABLED"),
])
def test_o4_feature_flag_can_be_turned_off(monkeypatch, env_name, attr):
    monkeypatch.setenv(env_name, "false")
    importlib.reload(config)
    assert getattr(config, attr) is False


def test_data_dir_defaults_to_the_given_path_when_unset():
    from pathlib import Path
    default = Path("/repo/server").parent
    assert config.data_dir(default) == default


def test_data_dir_prefers_zlcg_data_dir_when_set(monkeypatch):
    from pathlib import Path
    monkeypatch.setenv("ZLCG_DATA_DIR", "/var/lib/zlcg")
    importlib.reload(config)
    assert config.data_dir(Path("/repo")) == Path("/var/lib/zlcg")


def test_llm_model_env_var_takes_effect(monkeypatch):
    monkeypatch.setenv("ZLCG_LLM_MODEL", "some/other-model")
    importlib.reload(config)
    assert config.LLM_MODEL == "some/other-model"


def test_llm_daily_request_budget_env_var_takes_effect(monkeypatch):
    monkeypatch.setenv("ZLCG_LLM_DAILY_REQUEST_BUDGET", "999")
    importlib.reload(config)
    assert config.LLM_DAILY_REQUEST_BUDGET == 999


def test_session_cookie_secure_env_var_takes_effect(monkeypatch):
    monkeypatch.setenv("ZLCG_SESSION_COOKIE_SECURE", "true")
    importlib.reload(config)
    assert config.SESSION_COOKIE_SECURE is True


def test_docs_enabled_env_var_takes_effect(monkeypatch):
    monkeypatch.setenv("ZLCG_DOCS_ENABLED", "yes")
    importlib.reload(config)
    assert config.DOCS_ENABLED is True


def test_a_bad_integer_quota_raises_rather_than_silently_reverting(monkeypatch):
    monkeypatch.setenv("ZLCG_LLM_DAILY_REQUEST_BUDGET", "fifty")
    try:
        with pytest.raises(RuntimeError):
            importlib.reload(config)
    finally:
        # Clear it ourselves rather than trusting monkeypatch's teardown order relative to
        # this file's own autouse reload -- the bad value must not be present when the
        # _restore_config fixture reloads config, or that reload raises too.
        monkeypatch.delenv("ZLCG_LLM_DAILY_REQUEST_BUDGET", raising=False)


# --- CD1: _env_bool must raise on an unrecognised value, not silently read it as False ----


def test_an_unrecognised_feature_flag_value_raises_rather_than_silently_disabling(monkeypatch):
    # Before the fix, "y" fell through to False -- an operator writing ZLCG_FERC_ENABLED=y to
    # be explicit about turning FERC ON would have silently turned it off.
    monkeypatch.setenv("ZLCG_FERC_ENABLED", "y")
    try:
        with pytest.raises(RuntimeError):
            importlib.reload(config)
    finally:
        monkeypatch.delenv("ZLCG_FERC_ENABLED", raising=False)


def test_an_unrecognised_security_flag_value_raises_rather_than_silently_defaulting(monkeypatch):
    # Before the fix, "enabled" fell through to False -- silently shipping a session cookie
    # without Secure behind TLS, indistinguishable from a working deployment.
    monkeypatch.setenv("ZLCG_SESSION_COOKIE_SECURE", "enabled")
    try:
        with pytest.raises(RuntimeError):
            importlib.reload(config)
    finally:
        monkeypatch.delenv("ZLCG_SESSION_COOKIE_SECURE", raising=False)


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", " yes ", "On"])
def test_every_true_spelling_parses_as_true(monkeypatch, value):
    monkeypatch.setenv("ZLCG_DOCS_ENABLED", value)
    importlib.reload(config)
    assert config.DOCS_ENABLED is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "FALSE", " no ", "Off"])
def test_every_false_spelling_parses_as_false(monkeypatch, value):
    monkeypatch.setenv("ZLCG_STREAM_ENABLED", value)
    importlib.reload(config)
    assert config.STREAM_ENABLED is False


def test_an_unset_boolean_still_returns_its_default(monkeypatch):
    # Without the delenv, this reads whatever is ambient in the *runner's* shell -- a developer
    # with ZLCG_MODELING_ENABLED=false already exported would fail this test for a reason that
    # has nothing to do with the code under test.
    monkeypatch.delenv("ZLCG_HSTS_ENABLED", raising=False)
    monkeypatch.delenv("ZLCG_MODELING_ENABLED", raising=False)
    importlib.reload(config)
    assert config.HSTS_ENABLED is False
    assert config.MODELING_ENABLED is True


# --- CD2: .env.example must document every variable server/ actually reads ----------------
#
# Without this, .env.example drifts the moment someone adds an env read and forgets the
# paperwork -- which is exactly how register CFG6 ended up marked Shipped while 28 of 44
# variables went undocumented. Same shape as test_the_audit_covers_every_model_type: a test
# whose only job is to fail when someone adds something and skips documenting it.

_REPO_ROOT = Path(__file__).resolve().parent.parent

# Both quote styles: ruff.toml selects only E4/E7/E9/F, no quote-style rule, and config.py
# already mixes '...' and "..." (the UNIVERSE tuples are single-quoted), so a single-quoted
# call site is not hypothetical. os.getenv(...) and os.environ["NAME"] are covered alongside
# os.environ.get(...) -- unified into one accessor alternation so there is exactly one capture
# group to worry about, rather than three patterns whose results have to be merged correctly.
_ENV_NAME_CALL = re.compile(r'_env_(?:str|int|bool)\(\s*[\'"]([A-Z_0-9]+)[\'"]')
_ENVIRON_READ = re.compile(
    r'os\.(?:environ\.get\(|getenv\(|environ\[)\s*[\'"]([A-Z_0-9]+)[\'"]'
)
_TEMPLATE_ASSIGNMENT = re.compile(r'^#?\s*([A-Z_0-9]+)=', re.MULTILINE)

# DATABASE_URL is read through server/db.py's DATABASE_URL_ENV constant, not a literal
# `_env_*("DATABASE_URL", ...)` call or an `os.environ.get("DATABASE_URL")` call -- a regex
# over call sites can't see it, so it's seeded here rather than silently missing from the
# expected set. Reads the constant's actual value rather than a hardcoded literal, so a rename
# of DATABASE_URL_ENV can't silently desync this exemption from what the code really reads.
_READ_THROUGH_A_CONSTANT = {db.DATABASE_URL_ENV}

# OPENAI_API_KEY is documented in .env.example only in prose, inside EMBEDDINGS_API_KEY's
# paragraph, as a fallback variable name -- giving it its own `NAME=` assignment line would
# imply it needs setting independently, which is wrong. Narrow, exact-name exemption, the
# same precedent as test_modeling_no_fabrication.py's _COUNTER_SEED.
_PROSE_ONLY_EXEMPTION = {"OPENAI_API_KEY"}


def _env_names_in_text(text: str) -> set[str]:
    return set(_ENV_NAME_CALL.findall(text)) | set(_ENVIRON_READ.findall(text))


def _env_names_read_by_the_server() -> set[str]:
    names = set(_READ_THROUGH_A_CONSTANT)
    for path in (_REPO_ROOT / "server").rglob("*.py"):
        names.update(_env_names_in_text(path.read_text(encoding="utf-8")))
    return names


def test_the_detector_catches_single_quotes_and_getenv_and_subscript_access():
    # This is the detector's own test, not a corpus scan -- it exists because the detector was
    # once narrow enough (double-quoted os.environ.get/_env_* only) to let a differently-quoted
    # or differently-spelled env read through undocumented with the suite green, which is
    # exactly the CFG6 regression this whole file exists to prevent.
    sample = '''
FOO = _env_str('ZLCG_SINGLE_QUOTED', "x")
BAR = os.getenv("ZLCG_VIA_GETENV")
BAZ = os.environ['ZLCG_VIA_SUBSCRIPT']
QUX = os.environ.get('ZLCG_GET_SINGLE_QUOTED', '')
'''
    found = _env_names_in_text(sample)
    assert found == {
        "ZLCG_SINGLE_QUOTED", "ZLCG_VIA_GETENV", "ZLCG_VIA_SUBSCRIPT", "ZLCG_GET_SINGLE_QUOTED",
    }


def _env_names_documented_in_the_template() -> set[str]:
    text = (_REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    return set(_TEMPLATE_ASSIGNMENT.findall(text))


def test_every_env_var_the_server_reads_is_documented_in_env_example():
    read = _env_names_read_by_the_server() - _PROSE_ONLY_EXEMPTION
    documented = _env_names_documented_in_the_template()
    missing = read - documented
    assert not missing, (
        f".env.example is missing: {sorted(missing)} -- add a `NAME=` line (or a commented-out "
        "one with a one-line explanation) or this test will not catch the next one either"
    )


# --- AUTH8: the same check, in the other direction ----------------------------------------
#
# The test above catches a setting the server reads and nobody documented. This one catches the
# opposite, which is the failure AUTH8 actually found: a setting that is DOCUMENTED and read by
# nothing, because the code that read it was deleted and the paperwork outlived it.
#
# Concretely, `ZLCG_SESSION_IDLE_TIMEOUT_DAYS` survived AUTH12's session cutover in `.env.example`
# and in two RUNBOOK sections. Setting it did nothing at all -- Supabase owns session lifetime
# now -- so an operator raising it got silence, and anyone debugging a 401 was pointed at a
# mechanism that no longer existed. A stale knob is not merely untidy: it is a second, wrong
# answer to "how does this system behave", which is what AUTH8 exists to delete.

# Read by the shell, never by Python, so the detector above cannot see them and never will:
# `ZLCG_FORWARDED_ALLOW_IPS` is uvicorn's `--forwarded-allow-ips` in the Dockerfile CMD, and
# `PORT` is that CMD's `--port`. Documented on purpose; exempt on purpose. Same narrow,
# exact-name shape as `_PROSE_ONLY_EXEMPTION` above.
_SHELL_ONLY_EXEMPTION = {"ZLCG_FORWARDED_ALLOW_IPS", "PORT"}


def test_every_documented_env_var_is_actually_read_by_the_server():
    documented = _env_names_documented_in_the_template() - _SHELL_ONLY_EXEMPTION
    read = _env_names_read_by_the_server() | _PROSE_ONLY_EXEMPTION
    stale = documented - read
    assert not stale, (
        f".env.example documents settings nothing reads: {sorted(stale)} -- either the code that "
        "read them was deleted (remove the entry, and any docs describing the behaviour) or the "
        "name drifted (fix the spelling). A knob that silently does nothing is worse than a "
        "missing one: it tells an operator the system behaves a way it does not."
    )
