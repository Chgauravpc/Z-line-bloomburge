"""A7 -- the compliance audit export.

**What this answers, and what it does not.** It answers "on what basis, and when": who used
which AI surface, at what time, about which company, and what the answer was grounded in --
the tools that ran, the filings that were compared, whether the analyser's figures were
filing-sourced. It does NOT contain the questions users typed or the answers they were given.

That is `server/audit.py`'s existing doctrine rather than a new rule of mine. Its docstring
already draws the line for messages -- "a message event records sender, recipient and message
id and stops there" -- and a question a user typed is their content in exactly the same way.
Copying it into a table every admin can read is a disclosure decision that belongs with a
retention policy, not with an audit trail. If verbatim transcripts are ever wanted, they need
their own store, their own retention window and their own argument.

Two failure modes this file works to avoid, both of which turn an outage into reassurance:

- **An empty export reading as "no activity."** Every export states the window it covers,
  the oldest event still RETAINED, and the retention policy that deletes older ones. "No
  events", "we were not recording yet" and "those rows were deleted on schedule" are the
  same empty table and three very different answers to an auditor, so the file says plainly
  which of them it cannot rule out.
- **A spreadsheet that runs code.** This export exists to be opened in Excel, and a cell
  beginning `=`, `+`, `-` or `@` is a formula there. Ticker and detail fields are shaped by
  user input, so every cell is escaped -- see `_csv_safe`.
"""

import csv
import io
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from server import audit, config, ratelimit
from server.auth import get_current_user
from server.db import get_db

log = logging.getLogger("zlcg.compliance")

router = APIRouter()

# The surfaces a compliance reader is asking about. Auth events (logins, lockouts) are a
# different question with a different audience, and GET /api/admin/audit already answers it.
AI_EVENTS = frozenset({
    "copilot_answered", "analysis_report_viewed", "filing_diff_viewed",
    "model_built", "model_downloaded", "llm_budget_declined",
})

_COLUMNS = ("at", "event", "username", "ip", "detail")

# Excel, LibreOffice and Google Sheets all treat a leading =, +, - or @ as the start of a
# formula, and a tab or carriage return can smuggle one past a naive check. Prefixing with an
# apostrophe is the standard remedy: the cell reads as text and the original characters are
# still visible to a human, which matters for an artefact whose purpose is to be read.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.startswith(_FORMULA_LEAD):
        return "'" + text
    return text


def _iso(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _utc(label: str, value: str) -> str:
    """Parse a caller-supplied boundary and re-serialise it in UTC.

    Both steps matter, and neither is decoration:

    - `auth_events.at` is an ISO string compared LEXICOGRAPHICALLY, so an offset the caller
      supplies is taken at face value. `2026-08-22T00:00:00+05:30` is really 18:30 the previous
      day, but sorts as if it were midnight -- silently dropping five and a half hours of
      events from the window the header claims to cover.
    - An unparseable string is worse still. `since=banana` would compare against every real
      timestamp and return nothing, and an empty export is a finding-shaped answer. Refusing is
      the only honest response to a window nobody can state.
    """
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{label} must be an ISO-8601 date or timestamp") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _window(since: str | None, until: str | None) -> tuple[str, str]:
    """Default to the last 90 days. Both ends are normalised to UTC because `auth_events.at`
    is stored as an ISO string and compared lexicographically."""
    now = datetime.now(timezone.utc)
    start = (_utc("since", since) if since
             else (now - timedelta(days=config.COMPLIANCE_EXPORT_DEFAULT_DAYS)).isoformat())
    end = _utc("until", until) if until else now.isoformat()
    if start > end:
        raise HTTPException(400, "since must be earlier than until")
    return start, end


def _resolve_subject(user, username: str | None) -> tuple[UUID | None, str]:
    """Whose record to export.

    A non-admin may export only their own. Admins may name a user, and an admin exporting the
    whole deployment passes `username=*` explicitly rather than getting it by omission -- the
    wider answer should be the one you asked for, not the default you fell into.
    """
    if not username:
        return user["id"], user["username"]
    if user.get("app_role") != "admin":
        raise HTTPException(403, "only an admin may export another user's record")
    if username == "*":
        return None, "all users"
    with get_db() as db:
        row = db.execute("SELECT id, username FROM users WHERE username = %s",
                         (username,)).fetchone()
    if not row:
        raise HTTPException(404, f"no such user: {username}")
    return row["id"], row["username"]


def _preamble(subject: str, start: str, end: str, rows: list[dict],
              earliest: str | None) -> list[list[str]]:
    """Header rows that travel with the file.

    A CSV pulled out of an email six months from now has no other way to say what it covers,
    and every honest caveat that lives only in an API response is lost the moment someone
    saves the file.
    """
    retention = config.AUTH_EVENT_RETENTION_DAYS
    reaches_past_retention = bool(earliest and start < earliest)
    lines = [
        ["Z-Line Capital Terminal - AI usage audit export"],
        ["subject", subject],
        ["window start (UTC)", start],
        ["window end (UTC)", end],
        ["events in window", str(len(rows))],
        # "retained", NOT "recording began". The housekeeping loop deletes events older than
        # AUTH_EVENT_RETENTION_DAYS, so this is the oldest row still held -- which moves
        # forward every day. Calling it the start of recording would tell an auditor the
        # terminal was not recording before that date when in fact it was and the rows were
        # deleted under policy. Those are very different answers, and only one of them is true.
        ["oldest event retained", earliest or "no events retained"],
        ["retention policy", f"events older than {retention} days are deleted automatically"],
        ["contains", "which AI surface was used, when, by whom, about what, and what the "
                     "answer was grounded in"],
        ["does NOT contain", "the questions users typed or the answers they were shown; this "
                             "trail records events, not content"],
    ]
    if reaches_past_retention:
        lines.append([
            "WARNING",
            f"the window starts before the oldest event still retained ({earliest}). An "
            "absence of events before that date means EITHER nothing was recorded then OR "
            f"those records have since been deleted under the {retention}-day retention "
            "policy. This export cannot tell you which",
        ])
    if not rows:
        lines.append([
            "NOTE",
            "no events in this window. That is not a finding that the terminal was unused "
            "unless the window falls entirely inside the retained period",
        ])
    if len(rows) >= config.COMPLIANCE_EXPORT_MAX_ROWS:
        lines.append([
            "WARNING",
            f"truncated at {config.COMPLIANCE_EXPORT_MAX_ROWS} rows -- this is NOT the "
            "complete record for the window. The rows kept are the MOST RECENT; earlier "
            "activity in the window is missing. Narrow the window and export again",
        ])
    lines.append([])
    return lines


def _csv_body(subject: str, start: str, end: str, rows: list[dict],
              earliest: str | None) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for line in _preamble(subject, start, end, rows, earliest):
        writer.writerow([_csv_safe(c) for c in line])
    writer.writerow(_COLUMNS)
    for row in rows:
        writer.writerow([_csv_safe(_iso(row.get("at")) if c == "at" else row.get(c))
                         for c in _COLUMNS])
    return buf.getvalue()


@router.get("/api/compliance/export")
def export_ai_audit(
    response: Response,
    fmt: str = Query("csv", pattern="^(csv|json)$"),
    username: str | None = Query(None),
    since: str | None = Query(None),
    until: str | None = Query(None),
    user=Depends(get_current_user),
):
    """One click: a record of who used the AI surfaces, when, about what, and on what basis.

    CSV by default because the reader opens it in a spreadsheet; `fmt=json` for a system that
    is going to parse it.
    """
    if not config.COMPLIANCE_EXPORT_ENABLED:
        raise HTTPException(404, "the compliance export is disabled on this deployment")

    limit, window = config.RL_COMPLIANCE_EXPORT_PER_USER
    actor_id, actor_name = audit.identity(user)
    decision = ratelimit.take(f"compliance_export:user:{actor_id}", limit=limit,
                              window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", user_id=actor_id, username=actor_name,
                     detail="compliance_export")
        raise HTTPException(429, "too many exports -- slow down",
                            headers={"Retry-After": str(decision.retry_after_sec)})

    start, end = _window(since, until)
    user_id, subject = _resolve_subject(user, username)
    rows = audit.in_range(user_id=user_id, events=AI_EVENTS, since=start, until=end,
                          limit=config.COMPLIANCE_EXPORT_MAX_ROWS)
    # Scoped to the AI events: the auth trail is older, and answering with its
    # start date would hide that AI recording began much later.
    #
    # Normalised through `_iso` because `auth_events.at` is TEXT *today* and DB2 is a planned
    # migration of exactly these columns to `timestamptz` -- its own plan says it "kills the
    # lexicographic string comparison", and the deployment-readiness sheet already records it
    # breaking a wire contract elsewhere. After that migration this would be a datetime, and
    # `_preamble` compares it against the window's ISO string: `'<' not supported between
    # instances of 'str' and 'datetime.datetime'`, a 500 on every export. One call decouples
    # this from the column type either way.
    earliest = _iso(audit.earliest_at(AI_EVENTS)) or None

    # The export is itself an administrative action on someone's record, so it leaves a mark.
    actor_id, actor_name = audit.identity(user)
    audit.record("compliance_exported", user_id=actor_id, username=actor_name,
                 detail=f"subject={subject}; window={start}..{end}; rows={len(rows)}")

    if fmt == "json":
        return {
            "subject": subject,
            "window": {"start": start, "end": end},
            "oldestEventRetained": earliest,
            "retentionDays": config.AUTH_EVENT_RETENTION_DAYS,
            "truncated": len(rows) >= config.COMPLIANCE_EXPORT_MAX_ROWS,
            "contains": "which AI surface was used, when, by whom, about what, and what the "
                        "answer was grounded in",
            "doesNotContain": "the questions users typed or the answers they were shown",
            "events": [{**r, "at": _iso(r.get("at")), "user_id": str(r.get("user_id") or "")}
                       for r in rows],
        }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    safe_subject = "".join(c for c in subject if c.isalnum() or c in "-_") or "export"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="zlcg-ai-audit-{safe_subject}-{stamp}.csv"')
    return Response(
        content=_csv_body(subject, start, end, rows, earliest),
        media_type="text/csv; charset=utf-8",
        headers=dict(response.headers),
    )
