"""Bounded, TTL'd store for generated Stock Analyser reports, keyed by ticker.

Deliberately NOT in server/cache.py's TTLCache. That cache has no eviction path and is
documented as safe only because its key set is fixed and small (a dozen keys, each holding
a dict of ~1,513 tickers, all written by background sweeps). A ticker is user-supplied
input here -- capital and horizon are not part of the key at all, since neither affects the
quant/ratio/risk-factor/narrative half of a report, only the scenario table (see
routers/analysis.py, which recomputes scenarios fresh on every request instead). Still,
bounding and evicting oldest-first is the correct default for anything keyed off a request
parameter, so this mirrors server/modeling/store.py's TTLStore rather than reusing it
directly (that one hands back random tokens; this needs get-by-ticker).
"""

import threading
import time

from server import config


class KeyedTTLStore:
    def __init__(self, ttl: float, max_entries: int):
        self.ttl = ttl
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def _reap(self, now: float) -> None:
        for k in [k for k, (exp, _) in self._data.items() if exp <= now]:
            self._data.pop(k, None)
        while len(self._data) > self.max_entries:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)

    def get(self, key: str):
        now = time.time()
        with self._lock:
            self._reap(now)
            entry = self._data.get(key)
        return entry[1] if entry else None

    def set(self, key: str, value) -> None:
        now = time.time()
        with self._lock:
            self._data[key] = (now + self.ttl, value)
            self._reap(now)


reports = KeyedTTLStore(config.ANALYSIS_CACHE_TTL_SEC, config.ANALYSIS_STORE_MAX_ENTRIES)
