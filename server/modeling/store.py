"""Process-local handoff buffers for parsed uploads and generated workbooks.

Deliberately not a database. Neither an upload nor a built workbook is a record of
anything: the upload is the user's own file on its way into one request, and the workbook
is a download the user is about to take. Persisting either would mean writing user
financial data to disk beside zlcg.db, which this feature has no reason to do.

A restart drops both, and that is the correct behaviour -- the user rebuilds in one turn.

**A3.** Every entry is bound to the `owner` (a `users.id`) who created it. The token itself
was never guessable (`secrets.token_urlsafe(16)`, 128 bits) -- what owner-binding fixes is a
*shared* URL, a far more likely leak than a brute force. `owner` is required on both `put`
and `get`, never defaulted: a defaulted `owner=None` that matched everything would be a hole
that looks like a guard.

`owner` may itself be `None` -- that is a real value (an anonymous caller, e.g. `chat()`'s
optional dependency under a bare-router mount), not a way to opt out of the check. `put`
still requires the keyword to be passed explicitly; `None` binds the entry to "nobody", and
only a caller who is also `None` -- never an authenticated one -- can read it back.
"""

import secrets
import threading
import time

from server import config


class TTLStore:
    def __init__(self, ttl: float, max_entries: int):
        self.ttl = ttl
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, int | None, object]] = {}
        self._lock = threading.Lock()

    def _reap(self, now: float) -> None:
        for k in [k for k, (exp, _owner, _v) in self._data.items() if exp <= now]:
            self._data.pop(k, None)
        # Oldest-first eviction, so a burst cannot grow this without bound even inside TTL.
        while len(self._data) > self.max_entries:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)

    def put(self, value, *, owner: int | None) -> str:
        token = secrets.token_urlsafe(16)
        now = time.time()
        with self._lock:
            self._data[token] = (now + self.ttl, owner, value)
            self._reap(now)
        return token

    def get(self, token: str, *, owner: int | None):
        """None when the token is missing, expired, OR owned by someone else. A token owned
        by another user must be indistinguishable from an expired one -- a caller that could
        tell the difference would have an oracle for which tokens exist."""
        now = time.time()
        with self._lock:
            self._reap(now)
            entry = self._data.get(token or "")
        if entry is None or entry[1] != owner:
            return None
        return entry[2]

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


uploads = TTLStore(config.MODELING_UPLOAD_TTL_SEC, config.MODELING_STORE_MAX_ENTRIES)
workbooks = TTLStore(config.MODELING_WORKBOOK_TTL_SEC, config.MODELING_STORE_MAX_ENTRIES)
