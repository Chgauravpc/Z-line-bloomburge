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
    # A7. Until these existed there was no record that the AI surfaces had answered anybody:
    # `model_built` and `model_downloaded` covered the modeling copilot, and the AI console,
    # the Stock Analyser and the filing comparison recorded nothing at all.
    #
    # They record what was asked ABOUT and what backed the answer -- ticker, tools called,
    # sources cited -- and never the question or the answer text. That is this module's
    # existing doctrine ("a message event records sender, recipient and message id and stops
    # there") applied to a second kind of content, not a new rule: a question a user typed is
    # their content, and copying it into a table every admin can read is a disclosure decision
    # that belongs with retention policy, not with an audit trail.
    # "viewed", not "built", for the two that cache: the Stock Analyser keys its report by
    # TICKER and the filing comparison by (ticker, form), so recording only the build would
    # capture whoever happened to be first and no one who read it afterwards -- which is the
    # opposite of what an audit is for. `detail` carries built-vs-cached where it matters.
    "copilot_answered", "analysis_report_viewed", "filing_diff_viewed",
    # Exporting someone's record is itself an administrative action on it.
    "compliance_exported",
})


def identity(user) -> tuple[UUID | None, str | None]:
    """`(user_id, username)` from whatever a caller happens to hold. **Never raises.**

    Same reasoning as `routers/profile.profile_for`, and the same three inputs: None for an
    anonymous request, a resolved dict over HTTP, and an unresolved `Depends` sentinel when a
    handler is invoked directly rather than through FastAPI -- which several tests do, and
    which is how the first version of this broke four of them.

    One helper rather than one per recording site: three copies of a defensive subscript is
    three places for the anonymous case to be got wrong differently.
    """
    try:
        return user["id"], user["username"]
    except (TypeError, KeyError, IndexError):
        return None, None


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


def in_range(*, user_id: UUID | None = None, events: frozenset[str] | None = None,
             since: str | None = None, until: str | None = None,
             limit: int = 5000) -> list[dict]:
    """Oldest first, for the compliance export (A7).

    Deliberately not folded into `recent()`: that one is newest-first with a single-event
    filter and is what the admin console pages through. An export reads a WINDOW of several
    event types in the order they happened, and a reader following a sequence of actions wants
    to read down the page, not up it.

    `at` is stored as an ISO-8601 string, so a lexicographic comparison is a chronological one
    as long as both sides are UTC -- which `record` guarantees by writing
    `datetime.now(timezone.utc).isoformat()` and the caller guarantees by normalising.
    """
    query = "SELECT id, at, event, user_id, username, ip, user_agent, detail FROM auth_events"
    clauses = []
    params: list = []
    if user_id is not None:
        clauses.append("user_id = %s")
        params.append(user_id)
    if events:
        clauses.append("event = ANY(%s)")
        params.append(sorted(events))
    if since is not None:
        clauses.append("at >= %s")
        params.append(since)
    if until is not None:
        clauses.append("at <= %s")
        params.append(until)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    # DESC to pick, then reversed to return. Ascending-with-LIMIT kept the OLDEST rows, so a
    # truncated export silently dropped the most recent activity -- on the default 90-day window
    # that is the end an auditor is looking for. The caller still receives them oldest-first.
    query += " ORDER BY at DESC, id DESC LIMIT %s"
    params.append(limit)

    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return [dict(r) for r in reversed(rows)]


def earliest_at(events: frozenset[str] | None = None) -> str | None:
    """When recording of THESE events actually began.

    The export needs this to tell "nothing happened in this window" apart from "the terminal
    was not recording yet", which are the same empty table to a reader and very different
    answers to a compliance officer.

    The `events` filter is the whole point and not a convenience. Different event families
    started being recorded at different times: A10 added the auth trail, A7 added the AI ones
    much later. Answering with the minimum across ALL events would tell a deployment with a
    year of login history that AI recording began a year ago too -- suppressing the warning in
    exactly the case that needs it, which is a feature reporting silence as coverage.
    """
    query = "SELECT MIN(at) AS first FROM auth_events"
    params: list = []
    if events:
        query += " WHERE event = ANY(%s)"
        params.append(sorted(events))
    try:
        with get_db() as db:
            row = db.execute(query, params).fetchone()
    except Exception:                                    # noqa: BLE001 -- see record()
        log.warning("could not read the earliest audit event", exc_info=True)
        return None
    return row["first"] if row else None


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