"""Tiny in-memory TTL-agnostic cache. Background refresh loops are the only writers;
request handlers only read, so a plain dict is safe under FastAPI's single-event-loop model.
"""

from datetime import datetime, timezone
from typing import Any, Optional


class TTLCache:
    def __init__(self):
        self._data: dict[str, Any] = {}
        self._updated_at: dict[str, datetime] = {}

    def get(self, key: str) -> Any:
        return self._data.get(key)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self._updated_at[key] = datetime.now(timezone.utc)

    def updated_at(self, key: str) -> Optional[datetime]:
        return self._updated_at.get(key)

    def age_seconds(self, key: str) -> Optional[float]:
        ts = self._updated_at.get(key)
        if ts is None:
            return None
        return (datetime.now(timezone.utc) - ts).total_seconds()

    def has(self, key: str) -> bool:
        return key in self._data


cache = TTLCache()
