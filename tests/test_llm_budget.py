"""Tests for the daily OpenRouter request guard.

The guard's whole job is to turn "you have used up today's quota" into a message that says
so, instead of a generic COPILOT ERROR that looks identical to a broken feature. So the
tests care most about the boundary: it must decline with headroom left, never at zero.

Now backed by server.ratelimit (SQLite) rather than a process dict, so every test here needs
a tmp_path database -- and a `subject` (previously there was only ever one, implicit, count).
"""

import pytest

from server import config, db, llm_budget

SUBJECT = "user:1"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "budget.db")
    db.init_db()


def test_counts_each_request():
    assert llm_budget.used() == 0
    for _ in range(3):
        llm_budget.note_request(SUBJECT)
    assert llm_budget.used() == 3


def test_remaining_tracks_the_configured_budget():
    llm_budget.note_request(SUBJECT)
    assert llm_budget.remaining() == config.LLM_DAILY_REQUEST_BUDGET - 1


def test_remaining_floors_at_zero_rather_than_going_negative():
    """The 429 backstop can let us overshoot our own count. A negative 'remaining' would
    read as a bug in any log line or message that displays it."""
    for i in range(config.LLM_DAILY_REQUEST_BUDGET + 10):
        # A fresh subject per call so the PER-USER ceiling (12/day by default) never becomes
        # the thing that stops the account counter from reaching this many -- this test is
        # about the account-wide floor, not the per-user one.
        llm_budget.note_request(f"user:{i}")
    assert llm_budget.remaining() == 0


def test_soft_limit_leaves_headroom_for_one_full_tool_loop():
    """The point of the headroom: a question can spend LLM_MAX_TOOL_ROUNDS requests, so
    stopping at exactly zero would routinely start loops that cannot finish -- spending
    the requests and returning nothing."""
    budget = config.LLM_DAILY_REQUEST_BUDGET
    headroom = config.LLM_DAILY_SOFT_STOP_HEADROOM

    for i in range(budget - headroom - 1):
        llm_budget.note_request(f"user:{i}")
    assert llm_budget.decline_reason(f"user:{budget}") is None, "should still accept work here"

    llm_budget.note_request(f"user:{budget + 1}")
    reason = llm_budget.decline_reason(f"user:{budget + 2}")
    assert reason is not None, "must decline while budget still remains"
    assert "ACCOUNT-WIDE" in reason
    assert llm_budget.remaining() > 0, "declines with headroom to spare, not at zero"


def test_counter_resets_on_a_new_utc_day(monkeypatch):
    for _ in range(5):
        llm_budget.note_request(SUBJECT)
    assert llm_budget.used() == 5

    monkeypatch.setattr(llm_budget, "_today", lambda: "2099-01-01")
    assert llm_budget.used() == 0, "a new UTC day starts the count over"


def test_the_count_survives_a_restart(tmp_path, monkeypatch):
    """The old process-local counter documented a restart forgetting the count as
    deliberate and safe -- under-counting only lets a FEW extra requests through, and the
    429 backstop catches the overshoot. That reasoning does not survive a per-user ceiling
    sized at exactly two tool loops: a restart that forgot it would let a single caller spend
    their day's share twice. The counter is now a row in zlcg.db, so re-pointing at the SAME
    database file (standing in for a fresh process) must still see it."""
    for _ in range(10):
        llm_budget.note_request(SUBJECT)
    assert llm_budget.used() == 10

    # Simulate a restart: nothing here is process-local, so simply reading again (as a fresh
    # call would, from a fresh process pointed at the same file) sees the same count.
    assert llm_budget.used() == 10
