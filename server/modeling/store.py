"""Process-local (O1: no longer necessarily process-local -- see below) handoff buffers for
parsed uploads and generated workbooks.

Deliberately not a database. Neither an upload nor a built workbook is a record of
anything: the upload is the user's own file on its way into one request, and the workbook
is a download the user is about to take. Persisting either would mean writing user
financial data to disk beside zlcg.db, which this feature has no reason to do.

A restart drops both by default (the `memory` backend), and that is the correct behaviour --
the user rebuilds in one turn. Under `STATE_BACKEND=redis` (O1), an upload minted on one
process is now visible to a build request landed on another -- the exact "downloads roughly
half the time" failure `docs/RUNBOOK.md` names is what this closes, once that's turned on.

**A3.** Every entry is bound to the `owner` (a `users.id`, a UUID since AUTH5) who created
it. Under `STATE_BACKEND=redis` that value round-trips through `pickle`, not JSON, so a
`UUID` comes back as a `UUID` and the `entry[1] != owner` identity check below still compares
like with like -- a JSON-encoding backend would return a `str`, silently match nothing, and
turn every cross-process download into a 404. The token itself
was never guessable (`secrets.token_urlsafe(16)`, 128 bits) -- what owner-binding fixes is a
*shared* URL, a far more likely leak than a brute force. `owner` is required on both `put`
and `get`, never defaulted: a defaulted `owner=None` that matched everything would be a hole
that looks like a guard.

`owner` may itself be `None` -- that is a real value (an anonymous caller, e.g. `chat()`'s
optional dependency under a bare-router mount), not a way to opt out of the check. `put`
still requires the keyword to be passed explicitly; `None` binds the entry to "nobody", and
only a caller who is also `None` -- never an authenticated one -- can read it back.
"""

import itertools
import secrets
import threading
import time
from uuid import UUID

from server import config
from server.state_backend import kv_backend

_anon_counter = itertools.count()


class TTLStore:
    def __init__(self, ttl: float, max_entries: int, *, name: str | None = None):
        self.ttl = ttl
        self.max_entries = max_entries
        # A private namespace per instance, so two TTLStores (uploads vs. workbooks, or two
        # ad-hoc ones in a test) sharing the same KVBackend singleton never see each other's
        # tokens. `name` is the stable, readable form (uploads/workbooks); the anonymous
        # fallback exists so a caller that doesn't care about the name (see
        # tests/test_model_copilot.py's own direct TTLStore(...) construction) still gets one.
        self._prefix = f"modeling:{name or f'anon{next(_anon_counter)}'}:"
        self._backend = kv_backend()
        self._lock = threading.Lock()

    def _reap(self, now: float) -> None:
        live: list[tuple[str, float]] = []
        for key in self._backend.keys(self._prefix):
            entry = self._backend.get(key)
            if entry is None:
                continue
            exp, _owner, _value = entry
            if exp <= now:
                self._backend.delete(key)
            else:
                live.append((key, exp))
        # Oldest-first eviction, so a burst cannot grow this without bound even inside TTL.
        live.sort(key=lambda ke: ke[1])
        while len(live) > self.max_entries:
            key, _exp = live.pop(0)
            self._backend.delete(key)

    def put(self, value, *, owner: UUID | None) -> str:
        token = secrets.token_urlsafe(16)
        now = time.time()
        with self._lock:
            # ttl passed to the backend too (on top of the exp we track ourselves) so an
            # entry nobody ever calls get() on again still expires on a Redis backend rather
            # than accumulating forever -- _reap only runs when put()/get() is called.
            self._backend.set(self._prefix + token, (now + self.ttl, owner, value), ttl=self.ttl)
            self._reap(now)
        return token

    def get(self, token: str, *, owner: UUID | None):
        """None when the token is missing, expired, OR owned by someone else. A token owned
        by another user must be indistinguishable from an expired one -- a caller that could
        tell the difference would have an oracle for which tokens exist."""
        now = time.time()
        with self._lock:
            self._reap(now)
            entry = self._backend.get(self._prefix + (token or ""))
        if entry is None or entry[1] != owner:
            return None
        return entry[2]

    def clear(self) -> None:
        with self._lock:
            for key in self._backend.keys(self._prefix):
                self._backend.delete(key)


uploads = TTLStore(config.MODELING_UPLOAD_TTL_SEC, config.MODELING_STORE_MAX_ENTRIES, name="uploads")
workbooks = TTLStore(config.MODELING_WORKBOOK_TTL_SEC, config.MODELING_STORE_MAX_ENTRIES, name="workbooks")
