"""server/config.py reads exactly five environment variables at import time (plus the ones
later phases add to this same block). Before this, config.py had zero `os.environ` reads --
every constant was hardcoded. This pins that the defaults reproduce today's behaviour exactly,
and that each env var actually takes effect on reload.

Config is a module-level singleton read by many other modules at THEIR import time, so a test
that reloads it must put it back the way it found it, or every later test in this session sees
the monkeypatched values.
"""

import importlib

import pytest

from server import config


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
