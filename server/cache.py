"""The quote/fundamentals/etc. sweep cache. Despite the class name, no TTL: every key is
overwritten by the next sweep cycle, never expired -- see server/main.py's BACKGROUND_TASKS.

O1: what used to be two plain dicts (`_data`, `_updated_at`) on this class now lives behind
`server.state_backend`'s KVBackend seam, so `STATE_BACKEND=redis` makes a `cache.set()` on one
process visible to a `cache.get()` on another. The public API below (get/set/updated_at/
age_seconds/has) is unchanged -- every existing caller keeps working exactly as before.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from server.state_backend import kv_backend

_PREFIX = "cache:"


class TTLCache:
    def __init__(self):
        self._backend = kv_backend()

    def get(self, key: str) -> Any:
        entry = self._backend.get(_PREFIX + key)
        return entry[1] if entry is not None else None

    def set(self, key: str, value: Any) -> None:
        self._backend.set(_PREFIX + key, (datetime.now(timezone.utc), value))

    def set_at(self, key: str, value: Any, when: datetime) -> None:
        """Test-only escape hatch: set with an explicit `updated_at` instead of `now`, for
        exercising staleness logic without sleeping in real time."""
        self._backend.set(_PREFIX + key, (when, value))

    def updated_at(self, key: str) -> Optional[datetime]:
        entry = self._backend.get(_PREFIX + key)
        return entry[0] if entry is not None else None

    def age_seconds(self, key: str) -> Optional[float]:
        ts = self.updated_at(key)
        if ts is None:
            return None
        return (datetime.now(timezone.utc) - ts).total_seconds()

    def has(self, key: str) -> bool:
        return self._backend.get(_PREFIX + key) is not None


cache = TTLCache()
