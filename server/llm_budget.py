"""A daily counter for OpenRouter requests, so an exhausted quota reads as an exhausted
quota rather than as a broken copilot.

WHY THIS IS A HEURISTIC, NOT AN AUTHORITY
-----------------------------------------
OpenRouter publishes no remaining-quota header we could trust (unlike FERC, which sends
X-RateLimit-Remaining -- see docs/DATA-CONTRACTS.md). So this counts our own outbound
attempts and compares against a configured ceiling. That is an approximation in three
known ways, all deliberate:

  * It counts ATTEMPTS, including ones that failed before reaching the model. Whether
    OpenRouter bills those is not documented. Counting them over-counts, which stops us
    early -- the safe direction.
  * It is PROCESS-LOCAL. A restart zeroes it, so we under-count after a restart and let a
    few extra requests through. Also the safe direction: the hard backstop is still HTTP
    429 -> LLMRateLimitError, which is real and comes from OpenRouter itself. This guard
    only exists to produce a *better message* before that happens, never to be the only
    thing standing between us and the limit.
  * The day boundary is UTC midnight, which is what OpenRouter's docs describe. If they
    ever reset on a rolling window instead, this drifts.

Persisting the count was considered and rejected: it would mean a third database or a
state file for a number whose worst failure mode is "a handful of extra requests after a
restart", and every existing store in this app is either irreplaceable auth data or a
rebuildable regulatory archive. Neither is the right home for a counter.

The count is per-deployment, and each tester runs their own OPENROUTER_API_KEY, so the
ceiling applies per tester rather than being shared across everyone.
"""

import logging
import threading
from datetime import datetime, timezone

from server import config

log = logging.getLogger("zlcg.llm.budget")

# Guarded by _lock. run_tools is called from FastAPI's threadpool (the copilot handler is
# a sync def), so two questions can genuinely be in flight on different threads -- unlike
# the cache, which is only ever written by the single-threaded event loop.
_lock = threading.Lock()
_day: str | None = None
_count = 0


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_locked() -> None:
    """Reset the counter when the UTC day has changed. Caller must hold _lock."""
    global _day, _count
    today = _today()
    if _day != today:
        if _day is not None:
            log.info("llm budget: new UTC day, resetting count (was %d on %s)", _count, _day)
        _day = today
        _count = 0


def note_request() -> None:
    """Record one outbound OpenRouter request. Called from llm._post for every attempt."""
    global _count
    with _lock:
        _roll_locked()
        _count += 1


def used() -> int:
    with _lock:
        _roll_locked()
        return _count


def remaining() -> int:
    return max(0, config.LLM_DAILY_REQUEST_BUDGET - used())


def soft_limit_reached() -> bool:
    """True when too little budget is left to safely start another question.

    The headroom matters: a question can legitimately spend up to LLM_MAX_TOOL_ROUNDS
    requests, so stopping at exactly zero remaining would routinely mean starting a
    question we cannot finish -- and a half-finished tool loop spends the requests anyway
    and returns nothing. Better to decline clearly with budget still on the table.
    """
    return remaining() <= config.LLM_DAILY_SOFT_STOP_HEADROOM


def reset() -> None:
    """Test hook. Not called by application code."""
    global _day, _count
    with _lock:
        _day = None
        _count = 0
