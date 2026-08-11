"""The admin-only surface: invites, the audit trail, and role management.

Every route here sits behind `require_admin` (403 for a signed-in non-admin, 401 for
nobody) -- see server/auth.py. It is ALSO registered with the router-level AUTHENTICATED
dependency in server/main.py, the same as every other router, so the enforcement matrix in
tests/test_auth_authorization.py has no exceptions to remember; require_admin is what
actually restricts it to admins.
"""

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from server import audit, config, llm_budget, metrics, stream_client
from server.auth import require_admin
from server.cache import cache
from server.db import get_db
from server.routers import messages as messages_router
from server.routers import stream as stream_router

router = APIRouter()

# O3/OBS4. The ticker-keyed sweep caches worth reporting coverage for -- the fixed key set
# main.py's own BACKGROUND_TASKS/SEC_TASKS sweep into, not user input.
_TICKER_CACHE_KEYS = ("quotes", "fundamentals", "earnings", "sec:facts", "sec:filings")
_OTHER_CACHE_KEYS = ("news:ticker", "news:wire", "world", "ferc:coverage")

# Shared ceiling for both admin-list routes below. `Query(..., ge=1, le=...)` rejects an
# out-of-range value with a 422 the caller can read -- a bare `int = 100` (this route's own
# earlier shape) hands a negative or huge value straight to Postgres as LIMIT/OFFSET, which is
# either a 500 (`LIMIT -1`) or the whole table in one response.
_ADMIN_LIST_MAX_LIMIT = 1000

# Serializes the last-admin count-then-update in BOTH set_role and set_active below -- they
# must share this one key, or the two paths still race each other even though each is safe
# against itself. Postgres has no row for `SELECT ... FOR UPDATE` to lock when the question is
# "how many rows satisfy a condition" rather than "this one row", so an advisory lock stands in,
# the same reason routers/auth.py's _BOOTSTRAP_ADMIN_LOCK_KEY exists. Any fixed constant works;
# picked once, must never change.
_LAST_ADMIN_LOCK_KEY = 649217


class MintInviteRequest(BaseModel):
    uses: int = 1
    days: int | None = None
    note: str | None = None


@router.post("/api/admin/invites")
def mint_invite(body: MintInviteRequest, user=Depends(require_admin)):
    code = secrets.token_urlsafe(12)
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=body.days)).isoformat() if body.days else None
    with get_db() as db:
        db.execute(
            """INSERT INTO invite_codes (code, created_at, created_by, expires_at, max_uses, note)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (code, now.isoformat(), user["id"], expires, body.uses, body.note),
        )
    audit.record("invite_minted", user_id=user["id"], username=user["username"],
                 detail=f"uses={body.uses} days={body.days}")
    # Returned exactly once -- this response is the only place the code is ever readable again.
    return {"code": code, "uses": body.uses, "expiresAt": expires, "note": body.note}


@router.get("/api/admin/invites")
def list_invites(user=Depends(require_admin)):
    with get_db() as db:
        rows = db.execute(
            """SELECT code, created_at, expires_at, max_uses, used_count, note
               FROM invite_codes ORDER BY created_at DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/admin/audit")
def read_audit(limit: int = Query(100, ge=1, le=_ADMIN_LIST_MAX_LIMIT), event: str | None = None,
                user=Depends(require_admin)):
    return audit.recent(limit=limit, event=event)


def _cache_summary(key: str, *, with_coverage: bool) -> dict:
    value = cache.get(key)
    age = cache.age_seconds(key)
    out = {
        "present": cache.has(key),
        "ageSec": round(age, 1) if age is not None else None,
        "sweepDurationSec": metrics.SWEEP_DURATIONS_SEC.get(key),
    }
    if with_coverage:
        count = len(value) if isinstance(value, dict) else 0
        out["tickersCovered"] = count
        out["tickersTotal"] = len(config.TICKERS)
    return out


@router.get("/api/admin/metrics")
def read_metrics(username: str | None = None, user=Depends(require_admin)):
    """O3/OBS4. Operational data -- sweep coverage, request/LLM-budget counts, WebSocket
    registry sizes -- gated behind require_admin like the rest of this router, not something
    to hand an anonymous or even a signed-in non-admin caller."""
    cache_report = {k: _cache_summary(k, with_coverage=True) for k in _TICKER_CACHE_KEYS}
    cache_report.update({k: _cache_summary(k, with_coverage=False) for k in _OTHER_CACHE_KEYS})

    llm_report: dict[str, object] = {
        "accountUsed": llm_budget.used(),
        "accountLimit": config.LLM_DAILY_REQUEST_BUDGET,
        "accountRemaining": llm_budget.remaining(),
        "perUserLimit": config.LLM_DAILY_REQUEST_BUDGET_PER_USER,
    }
    if username:
        with get_db() as db:
            row = db.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        if row is not None:
            subject = f"user:{row['id']}"
            llm_report["queriedUser"] = {
                "username": username,
                "used": llm_budget.used(subject),
                "remaining": llm_budget.remaining(subject),
            }

    return {
        "release": {"gitSha": config.GIT_SHA, "env": config.ZLCG_ENV},
        "stream": {
            **stream_client.stats(),
            "clients": len(stream_router.CLIENTS),
            "maxClients": config.STREAM_MAX_CLIENTS,
        },
        "messages": {"connections": len(messages_router.CONNECTIONS)},
        "cache": cache_report,
        "llmBudget": llm_report,
        "secrets": {
            "stale": audit.stale_secrets(config.TRACKED_SECRETS, config.SECRET_ROTATION_MAX_AGE_DAYS),
            "maxAgeDays": config.SECRET_ROTATION_MAX_AGE_DAYS,
        },
        "loginAttempts": {
            "perIpLimit": config.RL_LOGIN_PER_IP[0],
            "perIpWindowSec": config.RL_LOGIN_PER_IP[1],
        },
    }


class RoleBody(BaseModel):
    appRole: str


@router.put("/api/admin/users/{username}/role")
def set_role(username: str, body: RoleBody, user=Depends(require_admin)):
    if body.appRole not in ("user", "admin"):
        raise HTTPException(400, "appRole must be 'user' or 'admin'")

    with get_db() as db:
        target = db.execute(
            "SELECT id, app_role FROM users WHERE username = %s", (username,)
        ).fetchone()
        if target is None:
            raise HTTPException(404, "no such user")

        if target["app_role"] == "admin" and body.appRole == "user":
            # is_active = 1 matters: a deactivated admin still counts as an admin without it,
            # so deactivating the only other admin via admin_cli then demoting yourself here
            # would leave the deployment with no usable admin and no HTTP route back in.
            #
            # The advisory lock matters too: this is a read-then-write with no row of its own
            # to lock, so without it two concurrent demotions of different admins could each
            # see "one other admin exists", both pass, and both commit -- zero admins from two
            # individually-legal requests. Shared with set_active's identical guard below via
            # the same _LAST_ADMIN_LOCK_KEY, or the two routes would still race each other.
            db.execute("SELECT pg_advisory_xact_lock(%s)", (_LAST_ADMIN_LOCK_KEY,))
            remaining = db.execute(
                "SELECT COUNT(*) AS n FROM users "
                "WHERE app_role = 'admin' AND is_active = 1 AND id != %s",
                (target["id"],),
            ).fetchone()["n"]
            if remaining == 0:
                raise HTTPException(
                    400, "cannot remove the last admin -- promote someone else first")

        db.execute("UPDATE users SET app_role = %s WHERE id = %s", (body.appRole, target["id"]))

    audit.record("role_changed", user_id=user["id"], username=user["username"],
                 detail=f"{username} -> {body.appRole}")
    return {"username": username, "appRole": body.appRole}


# AC6 (reachable half -- the database-layer refusal is DB5's, not this router's; see
# CLAUDE.md's ledger). This is the admin surface itself: list accounts and suspend/reinstate
# one. Deletion stays out -- AUTH9's two-phase job, and self-service deletion already exists
# at account.py's DELETE /api/account.


@router.get("/api/admin/users")
def list_users(limit: int = Query(100, ge=1, le=_ADMIN_LIST_MAX_LIMIT),
               offset: int = Query(0, ge=0), user=Depends(require_admin)):
    with get_db() as db:
        rows = db.execute(
            'SELECT username, created_at AS "createdAt", app_role AS "appRole", '
            '(is_active = 1) AS "isActive" FROM users ORDER BY created_at, username '
            "LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
    return [dict(r) for r in rows]


class ActiveBody(BaseModel):
    isActive: bool


@router.put("/api/admin/users/{username}/active")
def set_active(username: str, body: ActiveBody, user=Depends(require_admin)):
    with get_db() as db:
        target = db.execute(
            "SELECT id, app_role FROM users WHERE username = %s", (username,)
        ).fetchone()
        if target is None:
            raise HTTPException(404, "no such user")

        if not body.isActive:
            # An admin suspending themselves would leave a single-admin deployment with no
            # usable admin account and no HTTP route back -- admin_cli.py has no reactivate.
            if target["id"] == user["id"]:
                raise HTTPException(400, "cannot suspend your own account")

            # Suspension reaches the same broken state set_role's own guard exists to
            # prevent, by a different door -- a guard on only one of the two paths is not a
            # guard. Same advisory lock as set_role's guard, and for the same reason: without
            # it, a concurrent suspend-the-other-admin and demote-the-other-admin could each
            # see one admin remaining and both commit.
            if target["app_role"] == "admin":
                db.execute("SELECT pg_advisory_xact_lock(%s)", (_LAST_ADMIN_LOCK_KEY,))
                remaining = db.execute(
                    "SELECT COUNT(*) AS n FROM users "
                    "WHERE app_role = 'admin' AND is_active = 1 AND id != %s",
                    (target["id"],),
                ).fetchone()["n"]
                if remaining == 0:
                    raise HTTPException(
                        400, "cannot suspend the last active admin -- promote someone else first")

        db.execute(
            "UPDATE users SET is_active = %s WHERE id = %s",
            (1 if body.isActive else 0, target["id"]),
        )
        if not body.isActive:
            # Flip is_active AND sign the account out everywhere, in the same transaction.
            # `auth.user_and_claims_for_access_token`'s `is_active = 1` filter already makes
            # suspension immediate for HTTP on the very next request; this is what reaches an
            # already-OPEN WebSocket, which was accepted before the suspension and re-checks
            # nothing until its token expires.
            #
            # AUTH12 changed the mechanism, not the intent. It used to be
            # `DELETE FROM sessions`; a verified JWT has no row to delete, so revocation is now
            # `tokens_valid_after` (see auth.revoke_tokens_for_user and migration 10). The
            # provider's refresh tokens are NOT revoked from here on purpose: that call needs
            # the target's own access token, which an admin does not have, and it would only
            # stop new tokens being minted -- which `is_active` already refuses at login.
            # The same expression auth.revoke_tokens_for_user uses -- start of the NEXT
            # second, so a token minted during this one is refused too. Written inline rather
            # than calling that helper because it opens its own connection, and this thread is
            # holding an open transaction with the advisory lock (the same hazard the
            # audit.record comment below documents).
            db.execute(
                "UPDATE users SET tokens_valid_after = "
                "    date_trunc('second', now()) + interval '1 second' "
                "WHERE id = %s",
                (target["id"],),
            )

    # "deactivated" is already in audit.EVENTS (admin_cli.py's own deactivate emits "admin_cli"
    # with a detail string instead, so this route is its first real emitter). "reactivated" is
    # the one new name this task adds to the registry.
    audit.record("reactivated" if body.isActive else "deactivated",
                 user_id=user["id"], username=user["username"], detail=username)
    return {"username": username, "isActive": body.isActive}
