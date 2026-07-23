import logging
import threading
from datetime import datetime, timezone

from server import config

log = logging.getLogger("zlcg.llm.budget")

_lock = threading.Lock()
_day: str | None = None
_count = 0


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_locked() -> None:
    global _day, _count
    today = _today()
    if _day != today:
        if _day is not None:
            log.info("llm budget: new UTC day, resetting count (was %d on %s)", _count, _day)
        _day = today
        _count = 0


def note_request() -> None:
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
    return remaining() <= config.LLM_DAILY_SOFT_STOP_HEADROOM


def reset() -> None:
    global _day, _count
    with _lock:
        _day = None
        _count = 0
