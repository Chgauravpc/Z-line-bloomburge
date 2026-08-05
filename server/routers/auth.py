from datetime import datetime, timezone
from typing import Optional

import psycopg
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from server.auth import (
    SESSION_COOKIE,
    SESSION_TTL_DAYS,
    create_session,
    delete_session,
    delete_sessions_for_user,
    get_current_user,
    hash_password,
    user_for_token,
    valid_username,
    verify_password,
)
from server import audit, config, ratelimit
from server.db import get_db

router = APIRouter()

# The only pg_advisory_xact_lock use in this codebase -- see register()'s comment for why it
# exists. Any fixed constant works; picked once, must never change (a build mid-rollout with
# the old value would no longer serialize against one running the new value).
_BOOTSTRAP_ADMIN_LOCK_KEY = 872341


class Credentials(BaseModel):
    username: str
    password: str
    inviteCode: str | None = None


class MeResponse(BaseModel):
    username: str


def _set_session_cookie(response: Response, token: str):
    response.set_cookie(
        SESSION_COOKIE, token,
        httponly=True, samesite="lax", secure=config.SESSION_COOKIE_SECURE,
        max_age=SESSION_TTL_DAYS * 24 * 3600,
    )


@router.post("/api/auth/register", response_model=MeResponse)
def register(creds: Credentials, request: Request, response: Response):
    if not valid_username(creds.username):
        raise HTTPException(400, "username must be 3-24 characters: letters, numbers, underscore")
    if len(creds.password) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if len(creds.password.encode("utf-8")) > 72:
        raise HTTPException(400, "password must be at most 72 bytes")
    # Migration note: bcrypt 5.0.0 (now pinned, requirements.txt) raises above 72 bytes where
    # older 4.x truncated silently. An account registered under 4.x with a >72-byte password
    # got hashed on the truncated prefix; verify_password's checkpw on 5.0.0 now raises on
    # the full password too, so login() catches ValueError and returns 401 instead of the
    # truncated match succeeding. That account can still log in with just the first 72 bytes.

    ip = ratelimit.client_ip(request)
    limit, window = config.RL_REGISTER_PER_IP
    decision = ratelimit.take(f"register:ip:{ip}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", ip=ip, detail="register")
        raise HTTPException(429, "too many registrations from this address -- try again later",
                            headers={"Retry-After": str(decision.retry_after_sec)})

    now = datetime.now(timezone.utc).isoformat()
    # Hashed BEFORE the transaction opens, deliberately: bcrypt is 100-300ms, and the
    # virgin-database check below must hold the write lock for as short a window as
    # possible.
    password_hash = hash_password(creds.password)
    bootstrap = False
    try:
        with get_db() as db:
            # Postgres has no SQLite-style BEGIN IMMEDIATE (a locking MODE, not a lock by
            # itself) and an empty `users` table has no rows for `SELECT ... FOR UPDATE` to
            # lock. An advisory lock serializes exactly this critical section across
            # concurrent transactions instead: without it, two concurrent registrations on an
            # empty database could both read is_empty=True before either commits, and both
            # become admin. `_xact` releases it automatically on this transaction's commit or
            # rollback, so a crashed request can never leave it held.
            db.execute("SELECT pg_advisory_xact_lock(%s)", (_BOOTSTRAP_ADMIN_LOCK_KEY,))
            is_empty = db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0

            if is_empty:
                # The virgin-database rule: the FIRST account on a fresh database needs no
                # invite code regardless of REGISTRATION_MODE, and becomes admin. This is the
                # only door that can ever make an admin exist without server/admin_cli.py.
                bootstrap = True
                app_role = "admin"
            elif config.REGISTRATION_MODE == "closed":
                raise HTTPException(403, "registration is closed on this deployment")
            elif config.REGISTRATION_MODE == "invite":
                if not creds.inviteCode:
                    raise HTTPException(400, "an invite code is required to register")
                cur = db.execute(
                    """UPDATE invite_codes SET used_count = used_count + 1
                       WHERE code = %s AND used_count < max_uses
                             AND (expires_at IS NULL OR expires_at > %s)""",
                    (creds.inviteCode, now),
                )
                if cur.rowcount == 0:
                    raise HTTPException(400, "that invite code is not valid")
                app_role = "user"
            else:  # "open"
                app_role = "user"

            cur = db.execute(
                "INSERT INTO users (username, password_hash, created_at, app_role) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (creds.username, password_hash, now, app_role),
            )
            user_id = cur.fetchone()["id"]
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "username already taken")

    if bootstrap:
        audit.record("bootstrap_admin", user_id=user_id, username=creds.username, ip=ip)
    else:
        audit.record("register", user_id=user_id, username=creds.username, ip=ip)
        if config.REGISTRATION_MODE == "invite":
            # Never the code itself -- server/db.py's migration comment and audit.py's
            # docstring both say auth_events.detail must never carry a credential-shaped
            # secret, and a still-valid, multi-use, unexpired invite code is exactly that.
            # user_id/username already identify who registered; that is what this event is
            # for. GET /api/admin/invites already exists to see which codes are active.
            audit.record("invite_used", user_id=user_id, username=creds.username, ip=ip)

    token = create_session(user_id, ip=ip, user_agent=request.headers.get("user-agent"))
    _set_session_cookie(response, token)
    return MeResponse(username=creds.username)


@router.post("/api/auth/login", response_model=MeResponse)
def login(creds: Credentials, request: Request, response: Response,
          zlcg_session: Optional[str] = Cookie(default=None)):
    ip = ratelimit.client_ip(request)
    ip_limit, ip_window = config.RL_LOGIN_PER_IP
    ip_decision = ratelimit.take(f"login:ip:{ip}", limit=ip_limit, window_sec=ip_window)
    if not ip_decision.allowed:
        audit.record("rate_limited", ip=ip, detail="login")
        raise HTTPException(429, "too many login attempts from this address -- try again later",
                            headers={"Retry-After": str(ip_decision.retry_after_sec)})

    username_key = creds.username.lower()
    # peek()'s "count >= limit" and take()'s "count > limit" describe the same boundary --
    # once this pre-check refuses, the failure branch below is never reached again for this
    # window, so blocked_until's "outlives the window" behaviour is dormant under the
    # DEFAULT config (window_sec == RL_LOGIN_LOCKOUT_SEC, so it costs nothing here). The
    # lockout itself is real regardless: the count persists in zlcg.db across a restart, and
    # a wider window than the lockout would still need a wider RL_LOGIN_FAILS_PER_USERNAME
    # window to matter.
    fail_limit, fail_window = config.RL_LOGIN_FAILS_PER_USERNAME
    lockout = ratelimit.peek(f"login:user:{username_key}", limit=fail_limit, window_sec=fail_window)
    if not lockout.allowed:
        # 401, never 429: docs/ARCHITECTURE.md's anti-enumeration property (login is
        # indistinguishable for a wrong password vs. an unknown user) would break if a
        # lockout only ever showed up for accounts that exist.
        audit.record("login_locked", username=creds.username, ip=ip)
        raise HTTPException(401, "invalid username or password")

    with get_db() as db:
        row = db.execute(
            "SELECT id, username, password_hash, is_active FROM users WHERE username = %s",
            (creds.username,),
        ).fetchone()

    if row is None or not row["is_active"] or not verify_password(creds.password, row["password_hash"]):
        ratelimit.take(f"login:user:{username_key}", limit=fail_limit, window_sec=fail_window,
                       block_sec=config.RL_LOGIN_LOCKOUT_SEC)
        audit.record("login_fail", username=creds.username, ip=ip)
        raise HTTPException(401, "invalid username or password")

    ratelimit.clear(f"login:user:{username_key}")

    # Session rotation (A9): a re-login on the same device/browser must not leave a second
    # live token behind for the same account.
    existing = user_for_token(zlcg_session)
    if zlcg_session is not None and existing is not None and existing["id"] == row["id"]:
        delete_session(zlcg_session)

    token = create_session(row["id"], ip=ip, user_agent=request.headers.get("user-agent"))
    _set_session_cookie(response, token)
    audit.record("login_ok", user_id=row["id"], username=row["username"], ip=ip)
    return MeResponse(username=row["username"])


@router.post("/api/auth/logout")
def logout(response: Response, zlcg_session: Optional[str] = Cookie(default=None)):
    if zlcg_session:
        user = user_for_token(zlcg_session)
        delete_session(zlcg_session)
        if user is not None:
            audit.record("logout", user_id=user["id"], username=user["username"])
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/api/auth/me", response_model=MeResponse)
def me(user=Depends(get_current_user)):
    return MeResponse(username=user["username"])


class PasswordChange(BaseModel):
    currentPassword: str
    newPassword: str


@router.post("/api/auth/password")
def change_password(body: PasswordChange, zlcg_session: Optional[str] = Cookie(default=None),
                    user=Depends(get_current_user)):
    if len(body.newPassword) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if len(body.newPassword.encode("utf-8")) > 72:
        raise HTTPException(400, "password must be at most 72 bytes")

    with get_db() as db:
        row = db.execute(
            "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
        ).fetchone()
        if not verify_password(body.currentPassword, row["password_hash"]):
            raise HTTPException(401, "current password is incorrect")
        db.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (hash_password(body.newPassword), user["id"]),
        )

    # Every OTHER session for this account is signed out -- a changed password is the
    # standard signal that a stolen session should stop working, except the one that just
    # proved it holds the current password.
    delete_sessions_for_user(user["id"], except_token=zlcg_session)
    audit.record("password_change", user_id=user["id"], username=user["username"])
    return {"ok": True}


@router.post("/api/auth/logout-all")
def logout_all(response: Response, user=Depends(get_current_user)):
    delete_sessions_for_user(user["id"])
    response.delete_cookie(SESSION_COOKIE)
    audit.record("logout_all", user_id=user["id"], username=user["username"])
    return {"ok": True}


class SessionOut(BaseModel):
    createdAt: str
    lastSeenAt: str | None
    ip: str | None
    userAgent: str | None


@router.get("/api/auth/sessions", response_model=list[SessionOut])
def list_sessions(user=Depends(get_current_user)):
    """The caller's own sessions. Never the token, not even a prefix -- a prefix would
    narrow a brute force and buy the user nothing they can act on."""
    with get_db() as db:
        rows = db.execute(
            """SELECT created_at, last_seen_at, ip, user_agent FROM sessions
               WHERE user_id = %s ORDER BY created_at DESC""",
            (user["id"],),
        ).fetchall()
    return [
        SessionOut(
            createdAt=r["created_at"], lastSeenAt=r["last_seen_at"], ip=r["ip"],
            userAgent=(r["user_agent"] or "")[:120] or None,
        )
        for r in rows
    ]
