"""The auth_events audit trail (A10).

What must NEVER be written here: passwords, password hashes, session tokens, invite
codes, and message ciphertext. A message event records sender, recipient and message id
and stops there -- the server cannot read the ciphertext and an audit log is not the
place to start keeping a copy of it.
"""

import logging
import hashlib
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

from server.db import get_db

log = logging.getLogger("zlcg.audit")

# A typo'd event name is otherwise invisible in GET /api/admin/audit -- catchable here instead.
EVENTS = frozenset({
    "register", "bootstrap_admin", "login_ok", "login_fail", "login_locked", "logout",
    "logout_all", "password_change", "session_idle_expired", "rate_limited", "invite_used",
    "invite_minted", "role_changed", "deactivated", "keys_published", "keys_claimed",
    "identity_key_rotated", "message_sent", "model_built", "model_downloaded",
    "llm_budget_declined", "admin_cli", "account_deleted", "secret_rotated",
    "reactivated",
    # U4. `password_reset_requested` is recorded for a request against an address with no
    # account too -- that is the only place the distinction is visible, and an operator
    # investigating an attack needs to see the attempts that found nothing. The reset CODE
    # never appears in any of these: `detail` is documented above as never carrying a secret,
    # and a code sitting in the audit table would be a live credential readable by any admin.
    "password_reset_requested", "password_reset_completed", "email_set",
})


def record(event: str, *, user_id: UUID | None = None, username: str | None = None,
           ip: str | None = None, user_agent: str | None = None,
           detail: str | None = None) -> None:
    """Write one row to auth_events. **Never raises.**

    Same doctrine as profile.profile_for: a login must not fail because the audit table
    would not open. The honest degradation is a WARNING in the log and a served request --
    an audit trail that can 500 the thing it audits is a denial-of-service on yourself.

    `detail` is a short free-text note. What must never appear in it: passwords, password
    hashes, session tokens, invite codes, message ciphertext. Truncated to 500 chars.
    """
    if event not in EVENTS:
        log.warning("audit.record called with an unregistered event %r", event)

    try:
        with get_db() as db:
            db.execute(
                """INSERT INTO auth_events (at, event, user_id, username, ip, user_agent, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (datetime.now(timezone.utc).isoformat(), event, user_id, username, ip,
                 user_agent, (detail or "")[:500] or None),
            )
    except Exception:                                    # noqa: BLE001 -- see the docstring
        log.warning("could not write auth_events row for event %r", event, exc_info=True)


def recent(*, limit: int = 100, event: str | None = None,
           user_id: UUID | None = None) -> list[dict]:
    """Newest first. Read by GET /api/admin/audit."""
    query = "SELECT id, at, event, user_id, username, ip, user_agent, detail FROM auth_events"
    clauses = []
    params: list = []
    if event is not None:
        clauses.append("event = %s")
        params.append(event)
    if user_id is not None:
        clauses.append("user_id = %s")
        params.append(user_id)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY at DESC, id DESC LIMIT %s"
    params.append(limit)

    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def prune(older_than_days: int) -> int:
    """Delete events older than N days. Returns rows deleted."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    with get_db() as db:
        cur = db.execute("DELETE FROM auth_events WHERE at < %s", (cutoff,))
        return cur.rowcount
    
def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def record_rotation_if_changed(name: str, current_value: str | None) -> bool:
    """D9 (2.12): detects a rotation by comparing a hash of the CURRENT value against the
    hash in the most recent secret_rotated event for `name`, rather than trusting an
    operator to remember a manual step -- there's nothing to forget.

    Only the hash is ever stored, never the value. Unlike a bcrypt password hash (banned
    from this table by this module's own docstring), a plain SHA-256 of a high-entropy
    secret -- a provider-issued API key, a DB connection string with a random password --
    is not at risk from an offline dictionary attack the way a human-chosen password is:
    there is nothing to guess. That's what makes it safe to store here, unsalted.

    A missing value is not a rotation -- stale_secrets() reports an unset secret on its own
    terms; this function simply has nothing to compare.
    """
    if not current_value:
        return False
    new_hash = _hash_secret(current_value)
    with get_db() as db:
        row = db.execute(
            """SELECT detail FROM auth_events WHERE event = 'secret_rotated'
               AND detail LIKE %s ORDER BY at DESC LIMIT 1""",
            (f"{name}:%",),
        ).fetchone()
    last_hash = row["detail"].split(":", 1)[1] if row else None
    if new_hash == last_hash:
        return False
    record("secret_rotated", detail=f"{name}:{new_hash}")
    return True


def check_for_rotations(names: tuple[str, ...]) -> list[str]:
    """Reads each tracked secret from the environment and records a rotation for any whose
    value changed since the last recorded hash. Returns the names actually rotated this
    call, so a caller can log it."""
    rotated = []
    for name in names:
        if record_rotation_if_changed(name, os.environ.get(name)):
            rotated.append(name)
    return rotated


def stale_secrets(names: tuple[str, ...], max_age_days: int) -> list[str]:
    """D9 (2.12): which of `names` have no secret_rotated event recorded at all, or one
    older than max_age_days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat()
    stale = []
    with get_db() as db:
        for name in names:
            row = db.execute(
                """SELECT at FROM auth_events WHERE event = 'secret_rotated'
                   AND detail LIKE %s ORDER BY at DESC LIMIT 1""",
                (f"{name}:%",),
            ).fetchone()
            if row is None or row["at"] < cutoff:
                stale.append(name)
    return stale