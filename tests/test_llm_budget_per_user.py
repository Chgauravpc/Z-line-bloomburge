"""A2: the per-user LLM budget ceiling.

Without this, one signed-in caller could spend the ENTIRE account-wide daily budget alone --
after Phase 3 every LLM-spending route requires a session, so "which account" is always
knowable, but nothing stopped one account from being all of it. This file is the regression:
every test here must fail against the old global-counter implementation.
"""

import pytest

from server import config, db, llm_budget


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "budget.db")
    db.init_db()


def test_one_subject_exhausting_its_share_does_not_block_another():
    for _ in range(config.LLM_DAILY_REQUEST_BUDGET_PER_USER):
        llm_budget.note_request("user:1")

    assert llm_budget.decline_reason("user:1") is not None
    assert llm_budget.decline_reason("user:2") is None, (
        "user 2's share is untouched by user 1 spending theirs")


def test_the_decline_message_names_the_per_user_ceiling_when_that_is_the_one_hit():
    for _ in range(config.LLM_DAILY_REQUEST_BUDGET_PER_USER):
        llm_budget.note_request("user:1")
    reason = llm_budget.decline_reason("user:1")
    assert reason is not None
    assert str(config.LLM_DAILY_REQUEST_BUDGET_PER_USER) in reason
    assert "ACCOUNT-WIDE" not in reason


def test_the_account_ceiling_declines_even_with_per_user_room_left():
    """A third subject that pushes the ACCOUNT past BUDGET - HEADROOM is declined with the
    account message even though its own per-user share is nowhere near spent."""
    limit = config.LLM_DAILY_REQUEST_BUDGET - config.LLM_DAILY_SOFT_STOP_HEADROOM
    # Spread the account spend across many distinct subjects so no single one trips the
    # per-user ceiling (12/day by default) before the account ceiling is reached.
    i = 0
    while llm_budget.used() < limit:
        llm_budget.note_request(f"spender:{i}")
        i += 1

    reason = llm_budget.decline_reason("freshuser")
    assert reason is not None
    assert "ACCOUNT-WIDE" in reason
    assert llm_budget.remaining("freshuser") > 0, "this subject's own share is still untouched"


def test_the_count_resets_when_the_utc_date_changes(monkeypatch):
    for _ in range(config.LLM_DAILY_REQUEST_BUDGET_PER_USER):
        llm_budget.note_request("user:1")
    assert llm_budget.decline_reason("user:1") is not None

    monkeypatch.setattr(llm_budget, "_today", lambda: "2099-01-01")
    assert llm_budget.used("user:1") == 0
    assert llm_budget.decline_reason("user:1") is None


class _FakeRequest:
    def __init__(self, host="9.9.9.9"):
        self.client = type("C", (), {"host": host})()
        self.headers = {}


def test_subject_for_returns_user_id_for_a_row():
    assert llm_budget.subject_for({"id": 42}, _FakeRequest()) == "user:42"


def test_subject_for_returns_ip_for_none():
    assert llm_budget.subject_for(None, _FakeRequest("1.2.3.4")) == "ip:1.2.3.4"
