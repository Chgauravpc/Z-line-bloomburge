"""The daily OpenRouter request guard -- now two ceilings, both backed by ratelimit.py.

A2: after Phase 3, every route that reaches the LLM requires a session, so a single caller
spending the whole account-wide budget was possible on all four LLM-spending routes
(/api/copilot, /api/model/chat, /api/analysis/{ticker}, /api/analysis/{ticker}/ask) until now.
The account-wide ceiling alone caught total spend; it never stopped one subject from being all
of it.

Built on server.ratelimit rather than a process dict (the old `_day`/`_count` globals this
replaces): a restart used to silently forget the count, which was previously DOCUMENTED as
deliberate and safe because the 429 backstop catches the overshoot in the safe direction. That
reasoning does not survive a per-user ceiling sized at exactly two tool loops -- a restart that
forgot it would let a caller spend their day's share twice. SQLite makes the count survive a
restart the same way a rate-limit lockout does.

Bucket names embed the UTC date, so midnight rollover needs no extra machinery: a new day is
simply a bucket nobody has written to yet, which starts at zero for free.
"""

import logging
from datetime import datetime, timezone

from server import config, ratelimit

log = logging.getLogger("zlcg.llm.budget")

_WINDOW_SEC = 24 * 60 * 60  # a generous window; the date embedded in the bucket name is what
                            # actually resets the count at midnight, not this arithmetic


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _account_bucket() -> str:
    return f"llm:day:{_today()}:account"


def _user_bucket(subject: str) -> str:
    return f"llm:day:{_today()}:{subject}"


def subject_for(user, request) -> str:
    """Who this request is charged to. `user:<id>` for a signed-in caller.

    After A1 every route that reaches the LLM requires a session, so the IP fallback is
    defence in depth rather than a live path -- and it is bounded, because ratelimit.prune
    reaps the buckets.
    """
    try:
        if user is not None:
            return f"user:{user['id']}"
    except (TypeError, KeyError, IndexError):
        pass
    return f"ip:{ratelimit.client_ip(request)}"


def note_request(subject: str) -> None:
    """Charge one upstream request to `subject` AND to the account.

    Two buckets, both incremented: the account-wide one is what OpenRouter actually meters,
    and the per-user one is what stops one caller spending it all.
    """
    ratelimit.take(_account_bucket(), limit=config.LLM_DAILY_REQUEST_BUDGET, window_sec=_WINDOW_SEC)
    ratelimit.take(_user_bucket(subject), limit=config.LLM_DAILY_REQUEST_BUDGET_PER_USER,
                    window_sec=_WINDOW_SEC)


def decline_reason(subject: str) -> str | None:
    """None when work may start; otherwise the sentence to show the user.

    Says WHICH ceiling was hit, because "you have used your share of today" and "the
    deployment's day is spent" are different problems with different fixes, and a message
    that cannot tell them apart sends the user to the wrong one.

    The account ceiling applies LLM_DAILY_SOFT_STOP_HEADROOM (a full tool loop's worth of
    requests); the per-user ceiling does not, because it is already sized at exactly two full
    loops (LLM_MAX_TOOL_ROUNDS x 2) -- applying headroom there too would waste a sixth of it.
    """
    account_limit = config.LLM_DAILY_REQUEST_BUDGET - config.LLM_DAILY_SOFT_STOP_HEADROOM
    account = ratelimit.peek(_account_bucket(), limit=account_limit, window_sec=_WINDOW_SEC)
    if not account.allowed:
        return (f"near today's ACCOUNT-WIDE request quota "
                f"({used()}/{config.LLM_DAILY_REQUEST_BUDGET} used across everyone on this "
                "deployment). Resets at midnight UTC.")

    per_user = ratelimit.peek(_user_bucket(subject), limit=config.LLM_DAILY_REQUEST_BUDGET_PER_USER,
                               window_sec=_WINDOW_SEC)
    if not per_user.allowed:
        return (f"you have used your share of today's requests "
                f"({used(subject)}/{config.LLM_DAILY_REQUEST_BUDGET_PER_USER}). Resets at "
                "midnight UTC.")
    return None


def used(subject: str | None = None) -> int:
    """None = the account-wide count."""
    if subject is None:
        return ratelimit.peek(
            _account_bucket(), limit=config.LLM_DAILY_REQUEST_BUDGET, window_sec=_WINDOW_SEC).used
    return ratelimit.peek(
        _user_bucket(subject), limit=config.LLM_DAILY_REQUEST_BUDGET_PER_USER,
        window_sec=_WINDOW_SEC).used


def remaining(subject: str | None = None) -> int:
    limit = (config.LLM_DAILY_REQUEST_BUDGET if subject is None
             else config.LLM_DAILY_REQUEST_BUDGET_PER_USER)
    return max(0, limit - used(subject))


def reset() -> None:
    """Test helper: clears today's account bucket. A per-`subject` bucket is cleared by the
    caller (there is no registry of which subjects have been used today to clear on their
    behalf)."""
    ratelimit.clear(_account_bucket())
