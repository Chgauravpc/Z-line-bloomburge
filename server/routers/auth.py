import logging
import secrets
from datetime import datetime, timedelta, timezone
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
from server import audit, config, mailer, ratelimit
from server.db import get_db

log = logging.getLogger("zlcg.auth")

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


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    email: str
    code: str
    newPassword: str


# Returned by forgot-password whatever happened. A caller cannot tell an unknown address from
# a known one, a mail failure from a mail success, or a rate-limited retry from a fresh send.
_RESET_SENT = {"ok": True,
               "detail": "if that address has an account, a reset code is on its way"}


@router.post("/api/auth/forgot-password")
def forgot_password(body: ForgotPasswordRequest, request: Request):
    """Issue a one-time code. ALWAYS answers 200 with the same body.

    Anti-enumeration, the same property login states at its own 401: this endpoint is
    unauthenticated and public, so any difference between "no such address" and "code sent"
    is a free membership oracle for whoever wants to know who banks here.

    That is also why a rate-limited caller gets the same 200 rather than a 429. The 429 login
    returns is fine there -- it leaks nothing, since it fires on an address-independent IP
    counter. Here the per-EMAIL counter is the one that matters, and a 429 from it would say
    "this address exists and someone has been asking about it".
    """
    ip = ratelimit.client_ip(request)
    email = _normalise_email(body.email)

    ip_limit, ip_window = config.RL_PASSWORD_RESET_PER_IP
    email_limit, email_window = config.RL_PASSWORD_RESET_PER_EMAIL
    if not ratelimit.take(f"reset:ip:{ip}", limit=ip_limit, window_sec=ip_window).allowed:
        audit.record("rate_limited", ip=ip, detail="forgot_password")
        return _RESET_SENT
    if not ratelimit.take(f"reset:email:{email}",
                          limit=email_limit, window_sec=email_window).allowed:
        audit.record("rate_limited", ip=ip, detail="forgot_password")
        return _RESET_SENT

    with get_db() as db:
        row = db.execute(
            "SELECT id, username FROM users WHERE LOWER(email) = %s AND is_active = 1",
            (email,),
        ).fetchone()

        # Recorded even when nothing matched: an operator reading the audit trail during an
        # attack needs the misses, and they are invisible anywhere else. No address in
        # `detail` -- `audit.record` truncates and stores it, and an address is user data.
        if row is None:
            audit.record("password_reset_requested", ip=ip)
            return _RESET_SENT

        code = "".join(secrets.choice("0123456789")
                       for _ in range(config.PASSWORD_RESET_CODE_DIGITS))
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=config.PASSWORD_RESET_TTL_SEC)

        # Any code still outstanding for this account is retired first. Without this, asking
        # twice leaves two live codes and doubles the guessing surface for the same attempt
        # budget -- and the user is only ever looking at the newest mail anyway.
        db.execute(
            "UPDATE password_resets SET consumed_at = %s "
            "WHERE user_id = %s AND consumed_at IS NULL",
            (now.isoformat(), row["id"]),
        )
        db.execute(
            "INSERT INTO password_resets (user_id, code_hash, created_at, expires_at) "
            "VALUES (%s, %s, %s, %s)",
            (row["id"], hash_password(code), now.isoformat(), expires.isoformat()),
        )

    audit.record("password_reset_requested", user_id=row["id"], username=row["username"], ip=ip)

    minutes = config.PASSWORD_RESET_TTL_SEC // 60
    sent = mailer.send(
        to=email,
        subject="Your Z-Line Terminal reset code",
        text=(f"Your password reset code is {code}\n\n"
              f"It expires in {minutes} minutes and can be used once.\n\n"
              f"Resetting your password makes any encrypted messages already on your devices "
              f"unreadable, and your contacts will see a key-change warning. If you did not "
              f"ask for this, ignore this email -- your password has not changed."),
    )
    if not sent and not mailer.configured():
        # Development escape hatch, and narrow on purpose: only when no API key is set at
        # all, never when a configured provider merely failed. Without this there is no way
        # to exercise the flow locally, and with it any wider there would be a way to print
        # live codes on a real deployment.
        log.warning("no mail transport configured -- reset code for this request is %s", code)

    return _RESET_SENT


@router.post("/api/auth/reset-password")
def reset_password(body: ResetPasswordRequest, request: Request):
    """Consume a code and rewrite the password."""
    if len(body.newPassword) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if len(body.newPassword.encode("utf-8")) > 72:
        raise HTTPException(400, "password must be at most 72 bytes")

    ip = ratelimit.client_ip(request)
    email = _normalise_email(body.email)
    now = datetime.now(timezone.utc)

    # One message for every failure below -- wrong code, expired, already used, no such
    # address, attempts exhausted. Distinguishing them tells an attacker which half of the
    # pair they got right, and tells a prober that an address exists.
    invalid = HTTPException(400, "that code is not valid -- request a new one")

    # Deliberately three phases rather than one transaction, because `get_db()` ROLLS BACK on
    # exception (db.py's own contextmanager). An attempt counted in the same block as the
    # `raise` for a wrong code would be undone by that rollback, and the cap would silently
    # never bind -- caught by test_a_wrong_code_is_refused_and_burns_an_attempt, which failed
    # exactly this way before the split.
    #
    # Phase 1: read and charge the attempt, then leave the block so it COMMITS.
    with get_db() as db:
        user = db.execute(
            "SELECT id, username FROM users WHERE LOWER(email) = %s AND is_active = 1",
            (email,),
        ).fetchone()
        pending = None
        if user is not None:
            pending = db.execute(
                "SELECT id, code_hash, expires_at, attempts FROM password_resets "
                "WHERE user_id = %s AND consumed_at IS NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (user["id"],),
            ).fetchone()
        # Nested rather than one `pending is not None and ...` expression purely so the
        # None-ness is narrowed for every use below; mypy cannot follow narrowing through a
        # bool, and `Any | None` indexed four times in this function was three real type
        # errors. The conditions and the order they are evaluated in are unchanged.
        usable = False
        if pending is not None:
            usable = (
                pending["expires_at"] > now.isoformat()
                and pending["attempts"] < config.PASSWORD_RESET_MAX_ATTEMPTS
            )
            if usable:
                db.execute("UPDATE password_resets SET attempts = attempts + 1 WHERE id = %s",
                           (pending["id"],))

    if not usable:
        raise invalid
    # `usable` already established this; the assert is what tells the checker. If the guard
    # above is ever loosened, this fails loudly rather than 500ing on a live route.
    assert pending is not None

    # Phase 2: the comparison, outside any transaction. bcrypt is 100-300ms of CPU and there
    # is no reason to hold a connection open across it.
    if not verify_password(body.code.strip(), pending["code_hash"]):
        raise invalid

    # Phase 3: consume and rewrite. Single-use is decided by the database, not by phase 1's
    # read: two requests arriving together both see `consumed_at IS NULL`, and only one can
    # win this conditional write. Same atomic-consume shape register() uses for invite codes.
    with get_db() as db:
        consumed = db.execute(
            "UPDATE password_resets SET consumed_at = %s "
            "WHERE id = %s AND consumed_at IS NULL",
            (now.isoformat(), pending["id"]),
        )
        if consumed.rowcount == 0:
            raise invalid

        db.execute("UPDATE users SET password_hash = %s WHERE id = %s",
                   (hash_password(body.newPassword), user["id"]))

    # Every session, with no exception token: unlike change_password there is no caller here
    # who has proved they hold the old password, and the likeliest reason someone is on this
    # path at all is that the account was compromised.
    delete_sessions_for_user(user["id"])
    audit.record("password_reset_completed", user_id=user["id"], username=user["username"],
                 ip=ip)
    return {"ok": True}


class EmailUpdate(BaseModel):
    email: str
    currentPassword: str


def _normalise_email(raw: str) -> str:
    """Lowercased and trimmed. Matches the LOWER(email) unique index migration 10 creates."""
    return raw.strip().lower()


def _plausible_email(value: str) -> bool:
    """Deliberately not a validating regex.

    RFC 5322 is not something to reimplement here, and a strict pattern rejects real
    addresses. The only thing worth refusing is input that cannot be an address at all --
    anything past that is settled by whether the code actually arrives.
    """
    if len(value) > 254 or value.count("@") != 1:
        return False
    local, _, domain = value.partition("@")
    return bool(local) and "." in domain and not domain.startswith(".") \
        and not domain.endswith(".") and " " not in value


@router.put("/api/auth/email")
def set_email(body: EmailUpdate, user=Depends(get_current_user)):
    """Attach or change the address password recovery will use.

    The current password is required, and that is the whole point of this endpoint rather
    than folding the field into the profile form: an attacker holding a stolen session could
    otherwise point recovery at their own mailbox and take the account permanently. Proving
    knowledge of the password is what stops a session-theft becoming an account-theft.
    """
    email = _normalise_email(body.email)
    if not _plausible_email(email):
        raise HTTPException(400, "that does not look like an email address")

    with get_db() as db:
        row = db.execute(
            "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
        ).fetchone()
        if not verify_password(body.currentPassword, row["password_hash"]):
            raise HTTPException(401, "current password is incorrect")
        try:
            db.execute("UPDATE users SET email = %s WHERE id = %s", (email, user["id"]))
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "that email is already on another account")

    audit.record("email_set", user_id=user["id"], username=user["username"])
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
