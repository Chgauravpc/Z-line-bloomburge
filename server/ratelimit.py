"""Window counters on zlcg.db's usage_counters table.

One implementation for two callers: the auth rate limits (A6) and the per-user daily LLM
budget (A2). Both are "count events against a key inside a window", and two copies of that
is two places for the window arithmetic to drift.

**SQLite rather than a process dict, deliberately.** cache.py's TTLCache is documented as
safe only because its key set is fixed; the keys here are IP- and user-derived, so a dict
is unbounded by construction -- the exact failure CLAUDE.md section 3.7 names. It is also
why a lockout must survive a restart: an attacker cannot restart the process, but a deploy
can, and a lockout that a deploy clears is not a lockout.

Bounded by prune(), which the housekeeping loop calls. A table that only grows is the same
bug one layer down.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Request

from server import config
from server.db import get_db


@dataclass(frozen=True)
class Decision:
    allowed: bool
    used: int
    limit: int
    retry_after_sec: int  # 0 when allowed


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def take(bucket: str, *, limit: int, window_sec: int, block_sec: int = 0) -> Decision:
    """Count one event against `bucket`. Increments only when it allows.

    On the attempt that crosses `limit`, sets blocked_until = now + block_sec when
    block_sec is non-zero, so a lockout outlives the window it was earned in.
    """
    now = _now()
    window_floor = _iso(now - timedelta(seconds=window_sec))
    now_iso = _iso(now)

    with get_db() as db:
        row = db.execute(
            """
            INSERT INTO usage_counters (bucket, window_start, count, blocked_until, updated_at)
                 VALUES (%s, %s, 1, NULL, %s)
            ON CONFLICT(bucket) DO UPDATE SET
                 count = CASE WHEN usage_counters.window_start <= %s THEN 1
                              ELSE usage_counters.count + 1 END,
                 window_start = CASE WHEN usage_counters.window_start <= %s THEN excluded.updated_at
                                     ELSE usage_counters.window_start END,
                 updated_at = excluded.updated_at
            RETURNING count, window_start, blocked_until
            """,
            (bucket, now_iso, now_iso, window_floor, window_floor),
        ).fetchone()

        blocked_until = row["blocked_until"]
        if blocked_until and blocked_until > now_iso:
            retry_after = max(1, int((datetime.fromisoformat(blocked_until) - now).total_seconds()))
            return Decision(allowed=False, used=row["count"], limit=limit, retry_after_sec=retry_after)

        count = row["count"]
        if count > limit:
            if block_sec:
                new_blocked_until = _iso(now + timedelta(seconds=block_sec))
                db.execute(
                    "UPDATE usage_counters SET blocked_until = %s WHERE bucket = %s",
                    (new_blocked_until, bucket),
                )
                return Decision(allowed=False, used=count, limit=limit, retry_after_sec=block_sec)
            return Decision(allowed=False, used=count, limit=limit, retry_after_sec=window_sec)

        return Decision(allowed=True, used=count, limit=limit, retry_after_sec=0)


def peek(bucket: str, *, limit: int, window_sec: int) -> Decision:
    """The same answer without incrementing. For a check that runs before the work."""
    now = _now()
    window_floor = _iso(now - timedelta(seconds=window_sec))
    now_iso = _iso(now)

    with get_db() as db:
        row = db.execute(
            "SELECT count, window_start, blocked_until FROM usage_counters WHERE bucket = %s",
            (bucket,),
        ).fetchone()

    if row is None:
        return Decision(allowed=True, used=0, limit=limit, retry_after_sec=0)

    if row["blocked_until"] and row["blocked_until"] > now_iso:
        retry_after = max(1, int((datetime.fromisoformat(row["blocked_until"]) - now).total_seconds()))
        return Decision(allowed=False, used=row["count"], limit=limit, retry_after_sec=retry_after)

    count = 0 if row["window_start"] <= window_floor else row["count"]
    if count >= limit:
        return Decision(allowed=False, used=count, limit=limit, retry_after_sec=window_sec)
    return Decision(allowed=True, used=count, limit=limit, retry_after_sec=0)


def clear(bucket: str) -> None:
    """Forget a bucket. Called on a successful login to drop the failure count."""
    with get_db() as db:
        db.execute("DELETE FROM usage_counters WHERE bucket = %s", (bucket,))


def prune(max_age_sec: int) -> int:
    """Delete counters not updated inside max_age_sec. Returns rows deleted."""
    cutoff = _iso(_now() - timedelta(seconds=max_age_sec))
    with get_db() as db:
        cur = db.execute("DELETE FROM usage_counters WHERE updated_at < %s", (cutoff,))
        return cur.rowcount


def client_ip(request: Request) -> str:
    """The caller's address. Honours X-Forwarded-For only when config.TRUST_PROXY_IP.

    Untrusted by default: an unconditionally trusted XFF makes every per-IP limit in this
    module bypassable with one request header. When trusted, take the LAST hop, which is
    the one the proxy you control appended -- earlier entries are attacker-supplied.
    """
    if config.TRUST_PROXY_IP:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            if hops:
                return hops[-1]
    return request.client.host if request.client else "unknown"
