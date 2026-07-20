"""Tests for the daily OpenRouter request guard.

The guard's whole job is to turn "you have used up today's quota" into a message that says
so, instead of a generic COPILOT ERROR that looks identical to a broken feature. So the
tests care most about the boundary: it must decline with headroom left, never at zero.
"""

import pytest

from server import config, llm_budget


@pytest.fixture(autouse=True)
def fresh_counter():
    llm_budget.reset()
    yield
    llm_budget.reset()


def test_counts_each_request():
    assert llm_budget.used() == 0
    for _ in range(3):
        llm_budget.note_request()
    assert llm_budget.used() == 3


def test_remaining_tracks_the_configured_budget():
    llm_budget.note_request()
    assert llm_budget.remaining() == config.LLM_DAILY_REQUEST_BUDGET - 1


def test_remaining_floors_at_zero_rather_than_going_negative():
    """The 429 backstop can let us overshoot our own count. A negative 'remaining' would
    read as a bug in any log line or message that displays it."""
    for _ in range(config.LLM_DAILY_REQUEST_BUDGET + 10):
        llm_budget.note_request()
    assert llm_budget.remaining() == 0


def test_soft_limit_leaves_headroom_for_one_full_tool_loop():
    """The point of the headroom: a question can spend LLM_MAX_TOOL_ROUNDS requests, so
    stopping at exactly zero would routinely start loops that cannot finish -- spending
    the requests and returning nothing."""
    budget = config.LLM_DAILY_REQUEST_BUDGET
    headroom = config.LLM_DAILY_SOFT_STOP_HEADROOM

    for _ in range(budget - headroom - 1):
        llm_budget.note_request()
    assert not llm_budget.soft_limit_reached(), "should still accept work here"

    llm_budget.note_request()
    assert llm_budget.soft_limit_reached(), "must decline while budget still remains"
    assert llm_budget.remaining() > 0, "declines with headroom to spare, not at zero"


def test_counter_resets_on_a_new_utc_day(monkeypatch):
    for _ in range(5):
        llm_budget.note_request()
    assert llm_budget.used() == 5

    monkeypatch.setattr(llm_budget, "_today", lambda: "2099-01-01")
    assert llm_budget.used() == 0, "a new UTC day starts the count over"


def test_a_restart_resets_the_count():
    """Documented, deliberate under-counting: process-local state means a restart forgets.
    Under-counting lets a few extra requests through, which the 429 backstop catches --
    the safe direction. Over-counting would block legitimate use."""
    for _ in range(10):
        llm_budget.note_request()
    llm_budget.reset()  # stands in for a fresh process
    assert llm_budget.used() == 0
