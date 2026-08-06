"""The auth_events audit trail (A10).

What must NEVER be written here: passwords, password hashes, session tokens, invite
codes, and message ciphertext. A message event records sender, recipient and message id
and stops there -- the server cannot read the ciphertext and an audit log is not the
place to start keeping a copy of it.
"""

import logging
from datetime import datetime, timedelta, timezone

from server.db import get_db

log = logging.getLogger("zlcg.audit")

# A typo'd event name is otherwise invisible in GET /api/admin/audit -- catchable here instead.
EVENTS = frozenset({
    "register", "bootstrap_admin", "login_ok", "login_fail", "login_locked", "logout",
    "logout_all", "password_change", "session_idle_expired", "rate_limited", "invite_used",
    "invite_minted", "role_changed", "deactivated", "keys_published", "keys_claimed",
    "identity_key_rotated", "message_sent", "model_built", "model_downloaded",
    "llm_budget_declined", "admin_cli", "account_deleted",
})


def record(event: str, *, user_id: int | None = None, username: str | None = None,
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
           user_id: int | None = None) -> list[dict]:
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
