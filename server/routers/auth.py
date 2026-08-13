"""Sign-in, sign-out, and the two cookies AUTH12 introduced.

**The transport decision, stated once here because every route below is a consequence of it.**
A browser WebSocket cannot send an `Authorization` header, and the ticking grid is the product,
so the access token has to travel in something a WebSocket handshake carries: a cookie. It is
`HttpOnly`, so browser JS never reads it, and the server owns the refresh -- which means the
password grant runs here rather than in a Supabase client in the SPA. See
`server/supabase_client.py`'s docstring for why keeping that library out of the bundle is the
point rather than a side effect (AUTH3: only `signInWithPassword` may ever be enabled, because
the Olm pickle key is PBKDF2 over the password).

**The CSRF consequence, which the register requires be written down.** A cookie is an ambient
credential, so:

- WebSocket upgrades are protected by AC11's `Origin` check, enforced before `accept()` on both
  sockets. `SameSite=Lax` does not stop a top-level-initiated cross-site upgrade; that check is
  the only thing that does.
- Unsafe HTTP methods are protected by `SameSite=Lax` *and* by `middleware`'s Origin check, so
  the property is a server behaviour rather than a cookie attribute a future `SameSite=None`
  (needed the day the SPA and the API are served from different origins) would silently remove.
- The refresh cookie is path-scoped to `/api/auth/refresh`, so it is not attached to the several
  hundred other requests a terminal session makes.

**What did NOT change:** the per-IP and per-username rate limits and the lockout (A6), the
audit records, the invite gate and the virgin-database admin rule (AC5), and the
indistinguishable-401 property that keeps login from being a username oracle. Those are local
behaviours GoTrue does not substitute for.

**U4's emailed recovery, and what the cutover did to it.** `forgot-password`, `reset-password`
and `PUT /api/auth/email` landed on `main` while this branch was open, and every one of them wrote
or read `users.password_hash` -- a column nothing consults after the cutover. Merged naively they
would each have become a **silent no-op**: the user receives a code, sets a new password, is told
it worked, and their password is unchanged. That is exactly the `admin_cli reset-password` failure
recorded in section 10.6 of the AUTH12 plan, recurring for routes written after the plan was. Both
now go to the provider (`supabase_client.admin_set_password`, and a real sign-in to verify a
current password), and both revoke afterwards. The rule section 10.6 states is worth repeating
because it caught the same class of bug twice: *"which code paths read this column?" is a better
cutover checklist than "which routes did I change?"*

Bcrypt survives here for **one** job and it is not a credential: hashing U4's six-digit reset code
at rest (`auth.hash_reset_code`). The AUTH12 claim that no bcrypt call is left anywhere is
therefore narrowed rather than abandoned -- there is no bcrypt *password* path, which is the
property AUTH8 actually wanted, and the helpers are named for the one thing they now do so nobody
reaches for them as a password check.

**Unresolved, and deliberately left for the owner rather than decided here (AUTH4):** an emailed
reset means the user never holds their old password in the browser, so `rewrapPickleKey` cannot
run and the account's entire Olm message history becomes permanently undecryptable. AUTH4 decided
in writing that reset must be app-owned for exactly this reason; U4 shipped the emailed flow
anyway. `reset_password` now says so in its own docstring and in its response, but saying so is not
the same as resolving it.
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import psycopg
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from server.auth import (
    clear_signout_pending,
    get_current_user,
    hash_reset_code,
    mark_signout_pending,
    revoke_tokens_for_user,
    user_for_access_token,
    valid_username,
    verify_reset_code,
    wait_until,
)
from server import audit, config, mailer, ratelimit, supabase_client
from server.db import get_db

log = logging.getLogger("zlcg.auth")

router = APIRouter()

# See register()'s comment for why this lock exists. Any fixed constant works; picked once, must
# never change (a build mid-rollout with the old value would no longer serialize against one
# running the new value) -- and must stay DISTINCT from every other advisory-lock key in the
# codebase, since they share one namespace. The other is `routers/admin._LAST_ADMIN_LOCK_KEY`,
# which guards the last-active-admin check.
_BOOTSTRAP_ADMIN_LOCK_KEY = 872341

# One message for every way a credential can be wrong, so login cannot be used to tell an
# unknown username from a wrong password from a locked-out account (A6, and the property
# docs/ARCHITECTURE.md's security table calls out by name).
_BAD_CREDENTIALS = "invalid username or password"

# AUTH13's outage posture, at the one boundary where it becomes an HTTP status. A 503 is what
# the frontend keys its explicit "sign-in unavailable" state off; a 401 would render as "your
# password is wrong", which is the confusion RUNBOOK section 4.10 exists to prevent.
_UNAVAILABLE = "sign-in is temporarily unavailable -- the identity provider could not be reached"


class Credentials(BaseModel):
    username: str
    password: str
    inviteCode: str | None = None


class MeResponse(BaseModel):
    username: str


def _set_auth_cookies(response: Response, tokens: supabase_client.TokenSet) -> None:
    """Both cookies, on every path that mints or rotates a token.

    `max_age` on the access cookie is the token's own `expires_in`, so the browser drops it at
    the same moment the server would stop accepting it -- a cookie that outlives its token just
    turns a clean "signed out" into a 401 on the next click.
    """
    response.set_cookie(
        config.ACCESS_COOKIE, tokens.access_token,
        httponly=True, samesite=config.session_cookie_samesite(), secure=config.SESSION_COOKIE_SECURE,
        max_age=tokens.expires_in, path="/",
    )
    response.set_cookie(
        config.REFRESH_COOKIE, tokens.refresh_token,
        # Strict same-origin; `none` once a cross-origin frontend is configured (config.py's
        # refresh_cookie_samesite -- Strict would otherwise block this cookie on the SPA's own
        # cross-site fetch to this route, not only on cross-site navigation).
        httponly=True, samesite=config.refresh_cookie_samesite(), secure=config.SESSION_COOKIE_SECURE,
        max_age=config.REFRESH_COOKIE_MAX_AGE_SEC, path=config.REFRESH_COOKIE_PATH,
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(config.ACCESS_COOKIE, path="/")
    # The path must match the one it was set with, or the browser keeps the cookie.
    response.delete_cookie(config.REFRESH_COOKIE, path=config.REFRESH_COOKIE_PATH)


def _sign_in(username: str, password: str) -> supabase_client.TokenSet:
    """The password grant, with the two failure modes kept apart (AUTH13)."""
    try:
        return supabase_client.sign_in_with_password(
            supabase_client.email_for_username(username), password)
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)


@router.post("/api/auth/register", response_model=MeResponse)
def register(creds: Credentials, request: Request, response: Response):
    if not valid_username(creds.username):
        raise HTTPException(400, "username must be 3-24 characters: letters, numbers, underscore")
    if len(creds.password) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if len(creds.password.encode("utf-8")) > 72:
        raise HTTPException(400, "password must be at most 72 bytes")
    # The 72-byte bound is no longer bcrypt's (Supabase holds the password now), but it stays:
    # it is what the login form already advertises, and relaxing it would let an account be
    # created that a future AUTH7 import into a bcrypt-hashing system could not carry over.

    ip = ratelimit.client_ip(request)
    limit, window = config.RL_REGISTER_PER_IP
    decision = ratelimit.take(f"register:ip:{ip}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", ip=ip, detail="register")
        raise HTTPException(429, "too many registrations from this address -- try again later",
                            headers={"Retry-After": str(decision.retry_after_sec)})

    now = datetime.now(timezone.utc).isoformat()

    # --- Phase 1: everything that can refuse, BEFORE the identity exists ------------------
    # Ordering that matters. Creating the Supabase identity first and validating afterwards
    # would leave an orphan identity behind on every refused registration -- an account that
    # exists at the provider, has no local projection, and blocks its own username from ever
    # being registered again (admin_create_user 422s on a duplicate email). So the cheap
    # refusals happen here, against the local database, and the identity is created only once
    # they have all passed.
    with get_db() as db:
        is_empty = db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0
        if not is_empty:
            if config.REGISTRATION_MODE == "closed":
                raise HTTPException(403, "registration is closed on this deployment")
            if config.REGISTRATION_MODE == "invite":
                if not creds.inviteCode:
                    raise HTTPException(400, "an invite code is required to register")
                usable = db.execute(
                    """SELECT 1 FROM invite_codes
                       WHERE code = %s AND used_count < max_uses
                             AND (expires_at IS NULL OR expires_at > %s)""",
                    (creds.inviteCode, now),
                ).fetchone()
                if usable is None:
                    raise HTTPException(400, "that invite code is not valid")
        taken = db.execute(
            "SELECT 1 FROM users WHERE username = %s", (creds.username,)).fetchone()
        if taken is not None:
            raise HTTPException(409, "username already taken")

    # --- Phase 2: create the identity ------------------------------------------------------
    try:
        # Parsed into a UUID here, at the boundary, rather than carried around as the string
        # GoTrue returned. `users.id` is a uuid column and every audit/foreign-key use downstream
        # wants the real type -- and a `sub` that is not a UUID means the provider's contract
        # changed, which is worth failing on rather than discovering as a cast error three calls
        # later.
        user_id = UUID(supabase_client.admin_create_user(
            supabase_client.email_for_username(creds.username), creds.password))
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError as exc:
        # A duplicate at the provider with no local row is the orphan case above, arrived at
        # some other way (a half-finished registration, a manually created user). Say so
        # plainly rather than reporting "username already taken", which would send someone
        # looking for a local row that does not exist.
        if exc.status in (400, 409, 422):
            log.warning("Supabase refused to create an identity for %r", creds.username)
            raise HTTPException(409, "that username cannot be registered on this deployment")
        raise HTTPException(502, "the identity provider refused to create the account")
    except ValueError:
        log.error("Supabase returned a non-UUID user id for %r", creds.username)
        raise HTTPException(502, "the identity provider returned an unusable account id")

    # --- Phase 3: consume the invite and project the identity, atomically ------------------
    bootstrap = False
    try:
        with get_db() as db:
            # Postgres has no SQLite-style BEGIN IMMEDIATE and an empty `users` table has no
            # rows for SELECT ... FOR UPDATE to lock. An advisory lock serializes exactly this
            # critical section: without it, two concurrent registrations on an empty database
            # could both read is_empty=True before either commits, and both become admin.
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
                # Re-checked as an UPDATE, not trusted from phase 1: between the two, someone
                # else may have taken the code's last use. This is the atomic consume.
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

            # `id` is the provider's `sub`, written explicitly -- the whole join across the
            # identity boundary, carried by hand because there is no foreign key and cannot be
            # one (AUTH5, docs/ARCHITECTURE.md Section 9). `password_hash` is NULL: Supabase
            # holds the credential, and a hash kept here "just in case" would be a second copy
            # of the one secret this cutover exists to stop storing.
            db.execute(
                "INSERT INTO users (id, username, password_hash, created_at, app_role) "
                "VALUES (%s, %s, NULL, %s, %s)",
                (user_id, creds.username, now, app_role),
            )
    except (HTTPException, psycopg.errors.UniqueViolation) as exc:
        # Compensate: the identity exists but the local projection does not, so delete it. A
        # failure HERE is the orphan AUTH9's reconciliation job is for -- logged loudly rather
        # than swallowed, because nothing else will notice it.
        try:
            supabase_client.delete_user(str(user_id))
        except Exception:                                # noqa: BLE001 -- see the comment
            log.error("ORPHANED Supabase identity %s for username %r: created, not projected, "
                      "and could not be deleted. Run server/reconcile.py (AUTH9).", user_id,
                      creds.username)
        if isinstance(exc, psycopg.errors.UniqueViolation):
            raise HTTPException(409, "username already taken")
        raise

    if bootstrap:
        audit.record("bootstrap_admin", user_id=user_id, username=creds.username, ip=ip)
    else:
        audit.record("register", user_id=user_id, username=creds.username, ip=ip)
        if config.REGISTRATION_MODE == "invite":
            # Never the code itself -- server/db.py's migration comment and audit.py's
            # docstring both say auth_events.detail must never carry a credential-shaped
            # secret, and a still-valid, multi-use, unexpired invite code is exactly that.
            audit.record("invite_used", user_id=user_id, username=creds.username, ip=ip)

    _set_auth_cookies(response, _sign_in(creds.username, creds.password))
    return MeResponse(username=creds.username)


@router.post("/api/auth/login", response_model=MeResponse)
def login(creds: Credentials, request: Request, response: Response):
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
    # window. The lockout is app-side on purpose and stays that way after AUTH12: GoTrue's own
    # limits are per-project and per-IP, and they do not give A6's per-USERNAME lockout or its
    # 401-not-429 anti-enumeration property.
    fail_limit, fail_window = config.RL_LOGIN_FAILS_PER_USERNAME
    lockout = ratelimit.peek(f"login:user:{username_key}", limit=fail_limit, window_sec=fail_window)
    if not lockout.allowed:
        # 401, never 429: docs/ARCHITECTURE.md's anti-enumeration property (login is
        # indistinguishable for a wrong password vs. an unknown user) would break if a
        # lockout only ever showed up for accounts that exist.
        audit.record("login_locked", username=creds.username, ip=ip)
        raise HTTPException(401, _BAD_CREDENTIALS)

    # The local projection is still consulted, for two things the provider cannot answer:
    # whether this account is suspended (`is_active`, AC6) and what its username's canonical
    # spelling is. A suspended account must not be able to obtain a token at all -- refusing it
    # only on the next request would hand out a working credential to someone already banned.
    with get_db() as db:
        row = db.execute(
            "SELECT id, username, is_active FROM users WHERE username = %s",
            (creds.username,),
        ).fetchone()

    def _refusal() -> HTTPException:
        """Counts the failure, records it, and RETURNS the exception for the caller to raise --
        rather than raising it itself, so the control flow is visible at every call site (and so
        the type checker knows `row` is not None past the first one)."""
        ratelimit.take(f"login:user:{username_key}", limit=fail_limit, window_sec=fail_window,
                       block_sec=config.RL_LOGIN_LOCKOUT_SEC)
        audit.record("login_fail", username=creds.username, ip=ip)
        return HTTPException(401, _BAD_CREDENTIALS)

    if row is None or not row["is_active"]:
        # Deliberately still calls nothing at the provider: an unknown local username must not
        # be distinguishable by timing OR by whether a Supabase rate limit starts biting.
        raise _refusal()

    try:
        tokens = supabase_client.sign_in_with_password(
            supabase_client.email_for_username(creds.username), creds.password)
    except supabase_client.SupabaseUnavailable:
        # NOT a failed login: no counter is incremented and no lockout progresses, because the
        # password was never actually judged. Locking someone out of their account because the
        # provider was down is the AUTH13 failure in its most annoying form.
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError:
        raise _refusal()

    if str(tokens.user_id) != str(row["id"]):
        # The provider authenticated somebody, but not the account this username projects. Two
        # ways to get here, both worth refusing loudly rather than papering over: a local row
        # whose id was minted before the cutover (AUTH5's own warning), or two usernames
        # colliding on one synthetic email. Never mint a session on a mismatched identity.
        log.error("identity mismatch for username %r: provider sub != local users.id",
                  creds.username)
        raise HTTPException(409, "this account needs to be re-linked to the identity provider")

    ratelimit.clear(f"login:user:{username_key}")
    _set_auth_cookies(response, tokens)
    audit.record("login_ok", user_id=row["id"], username=row["username"], ip=ip)
    return MeResponse(username=row["username"])


@router.post("/api/auth/refresh", status_code=204)
def refresh_session(response: Response,
                    zlcg_rt: Optional[str] = Cookie(default=None, alias=config.REFRESH_COOKIE)):
    """Rotate the access token. The only route the refresh cookie is ever sent to.

    Called by the frontend when a socket closes with 4402 (its token reached `exp`) or 4401, and
    on nothing else -- there is no timer, because the browser cannot read an HttpOnly cookie's
    expiry to set one against. That is the trade this transport makes, and it is why the sockets
    carry a distinct close code rather than reconnect-looping into a 401.

    Not rate-limited: the refresh cookie is itself the bound (an attacker without it gets a 401
    on the first call), and a limit here would break the legitimate many-tabs case that
    Supabase's own reuse-detection interval already covers.

    **This route used to consult no local state whatsoever, and that was two bugs.** A grant from
    the provider was treated as sufficient, so (1) a suspended account refreshed forever -- every
    new token refused by every data route, which turned both sockets' `4401 -> refresh -> reconnect`
    into an unbounded loop with no backoff -- and (2) `logout-all` and `change_password` could be
    undone by a held refresh cookie, because the re-minted token's `iat` is newer than the
    `tokens_valid_after` cutoff and so is not refusable by it. Both are now checked below, after
    the grant, which is the first moment the account is known.
    """
    if not zlcg_rt:
        raise HTTPException(401, "not authenticated")
    try:
        tokens = supabase_client.refresh(zlcg_rt)
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError:
        # A refused refresh token is terminal: it was revoked, expired, or already rotated
        # outside the reuse interval. Clear both cookies so the frontend renders the login
        # screen rather than retrying a credential that will never work again.
        #
        # Returned rather than raised, and that is not a style choice. Raising an HTTPException
        # discards the injected `response` object -- FastAPI's exception handler builds a fresh
        # one -- so `_clear_auth_cookies(response)` followed by a `raise` sets no cookies at all,
        # silently. The browser would keep a refresh cookie that can never work again and retry
        # it on every reconnect. A test pins this (test_a_spent_refresh_token_is_401...), because
        # nothing about the code reads wrong.
        refused = JSONResponse(status_code=401, content={"detail": "session expired -- sign in again"})
        _clear_auth_cookies(refused)
        return refused

    # The grant succeeded; now ask the local projection whether this account may still have one.
    with get_db() as db:
        row = db.execute(
            "SELECT is_active, pending_signout_at FROM users WHERE id = %s",
            (tokens.user_id,),
        ).fetchone()

    if row is None or not row["is_active"] or row["pending_signout_at"] is not None:
        if row is not None and row["pending_signout_at"] is not None:
            # The one moment a valid access token for this account is in our hands again, which is
            # what the provider's global sign-out needs. Retry the revocation that failed when
            # `logout-all` (or `change_password`) asked for it. Succeeding here kills every refresh
            # chain for the account -- this caller's and whoever else's -- so the flag comes off
            # only then, and the loop converges as soon as the provider is reachable.
            try:
                supabase_client.sign_out(tokens.access_token, scope="global", strict=True)
                clear_signout_pending(UUID(str(tokens.user_id)))
                log.info("completed a deferred global sign-out for user %s", tokens.user_id)
            except (supabase_client.SupabaseAuthError, supabase_client.SupabaseUnavailable):
                log.warning("deferred global sign-out for user %s still failing; refusing the "
                            "refresh and keeping the flag", tokens.user_id)
        # Refused either way, and the cookies go with it: whichever of the two this is, retrying
        # cannot help, and leaving a refresh cookie in place is what produced the reconnect loop.
        refused = JSONResponse(
            status_code=401, content={"detail": "session ended -- sign in again"})
        _clear_auth_cookies(refused)
        return refused

    _set_auth_cookies(response, tokens)
    return None


@router.post("/api/auth/logout")
def logout(response: Response,
           access_token: Optional[str] = Cookie(default=None, alias=config.ACCESS_COOKIE)):
    """Sign this browser out. Never fails -- see `supabase_client.sign_out`."""
    if access_token:
        user = user_for_access_token(access_token)
        supabase_client.sign_out(access_token, scope="local")
        if user is not None:
            audit.record("logout", user_id=user["id"], username=user["username"])
    _clear_auth_cookies(response)
    return {"ok": True}


@router.get("/api/auth/me", response_model=MeResponse)
def me(user=Depends(get_current_user)):
    return MeResponse(username=user["username"])


class PasswordChange(BaseModel):
    currentPassword: str
    newPassword: str


@router.post("/api/auth/password")
def change_password(body: PasswordChange, response: Response,
                    access_token: Optional[str] = Cookie(default=None,
                                                         alias=config.ACCESS_COOKIE),
                    user=Depends(get_current_user)):
    """Change the credential at the provider, and keep exactly this caller signed in.

    **The current password is re-verified by a real sign-in, not by the access token alone.**
    GoTrue's `PUT /user` accepts a session as sufficient authority, which would make a stolen
    cookie enough to take an account over permanently. It is also what AUTH4 needs: both
    passwords in hand at the same moment.

    Then the interesting part. Under the old session table, "sign out my other sessions but not
    this one" was a `DELETE ... WHERE token != mine`. There is no per-session granularity in a
    stateless token, so the equivalent is: revoke everything (`tokens_valid_after`, plus the
    provider's refresh tokens), then immediately mint a fresh token for this caller with the new
    password. Order matters -- revoke first, mint second -- or the new token is revoked the
    moment it is issued.
    """
    if len(body.newPassword) < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if len(body.newPassword.encode("utf-8")) > 72:
        raise HTTPException(400, "password must be at most 72 bytes")
    if not access_token:
        raise HTTPException(401, "not authenticated")

    email = supabase_client.email_for_username(user["username"])
    try:
        supabase_client.sign_in_with_password(email, body.currentPassword)
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError:
        raise HTTPException(401, "current password is incorrect")

    try:
        supabase_client.update_password(access_token, body.newPassword)
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError as exc:
        # The provider's own password policy (length, breach lists) lives here. Pass its reason
        # through rather than inventing one -- the user has to know what to type instead.
        raise HTTPException(400, str(exc))

    cutoff = revoke_tokens_for_user(user["id"])
    # strict, and the failure is NOT swallowed: a password change is the canonical remedy for a
    # stolen session, and a review proved that a swallowed failure here left the thief's session
    # fully alive -- they cannot sign in with the old password, but the refresh grant never asks
    # for a password at all. The request still succeeds (the password really did change); the
    # revocation is deferred to `refresh_session` and reported to the caller.
    other_sessions_revoked = True
    try:
        supabase_client.sign_out(access_token, scope="global", strict=True)
    except (supabase_client.SupabaseAuthError, supabase_client.SupabaseUnavailable):
        other_sessions_revoked = False
        mark_signout_pending(user["id"])
        log.error("global sign-out after a password change for %r failed; revocation deferred",
                  user["username"])
    # Wait for the revocation boundary before asking for the replacement, or the token this
    # caller is about to be handed is one the cutoff refuses. See auth.revoke_tokens_for_user.
    wait_until(cutoff)
    _set_auth_cookies(response, _sign_in(user["username"], body.newPassword))
    audit.record("password_change", user_id=user["id"], username=user["username"],
                 detail=None if other_sessions_revoked else "provider sign-out FAILED; deferred")
    # Additive field. A caller that ignores it is no worse off than before; one that reads it can
    # tell the user their other sessions are not confirmed gone yet.
    return {"ok": True, "otherSessionsRevoked": other_sessions_revoked}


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
            (row["id"], hash_reset_code(code), now.isoformat(), expires.isoformat()),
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
    if not verify_reset_code(body.code.strip(), pending["code_hash"]):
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

    # AUTH12: the password lives at the provider now. This used to be
    # `UPDATE users SET password_hash = ...`, which after the cutover writes a column no code path
    # reads -- so this route would have answered `{"ok": true}` and changed nothing at all. Same
    # failure as `admin_cli reset-password` (plan section 10.6), same fix.
    #
    # Ordered after the atomic consume on purpose, and the trade is stated rather than hidden: a
    # provider failure here leaves the code spent and the password unchanged, so the user has to
    # request another one. The alternative -- set the password first, consume second -- risks a
    # live code sitting next to an already-changed password, which is strictly worse.
    try:
        supabase_client.admin_set_password(str(user["id"]), body.newPassword)
    except supabase_client.SupabaseUnavailable:
        log.error("password reset for %r: code consumed, provider unreachable", user["username"])
        raise HTTPException(503, "that code was accepted, but the identity provider could not be "
                                 "reached to set your new password -- request a new code shortly")
    except supabase_client.SupabaseAuthError as exc:
        # The provider's own password policy lives here. Pass its reason through: the user has to
        # know what to type instead, and the code is already spent either way.
        log.warning("password reset for %r refused by the provider", user["username"])
        raise HTTPException(400, str(exc))

    # Every session, with no exception token: unlike change_password there is no caller here
    # who has proved they hold the old password, and the likeliest reason someone is on this
    # path at all is that the account was compromised. `delete_sessions_for_user` is gone with
    # the sessions table (AUTH12); this is the replacement, and it is immediate.
    revoke_tokens_for_user(user["id"])

    # ...and the provider-side half, which the local cutoff cannot do. Without this the thief's
    # REFRESH token survives the reset: `POST /api/auth/refresh` mints a token whose `iat` is newer
    # than the cutoff, so `tokens_valid_after` cannot refuse it by construction. On a route whose
    # whole purpose is recovering a compromised account that is the difference between evicting the
    # attacker and only appearing to.
    #
    # A global sign-out needs a user access token and nobody is signed in here, so one is obtained
    # with the password that was just set and then immediately spent revoking every chain including
    # its own. If the provider cannot be reached the intent is recorded instead (migration 12) and
    # the next refresh attempt both retries it and is refused.
    try:
        fresh = supabase_client.sign_in_with_password(
            supabase_client.email_for_username(user["username"]), body.newPassword)
        supabase_client.sign_out(fresh.access_token, scope="global", strict=True)
    except (supabase_client.SupabaseAuthError, supabase_client.SupabaseUnavailable):
        mark_signout_pending(user["id"])
        log.error("password reset for %r: provider-side revocation failed, deferred",
                  user["username"])
    audit.record("password_reset_completed", user_id=user["id"], username=user["username"],
                 ip=ip)
    # AUTH4, surfaced rather than silently true. A reset by emailed code means the browser never
    # held the old password, so `rewrapPickleKey` cannot run and this account's encrypted message
    # history is now unreadable on every device. Whether this flow should exist in that form at all
    # is AUTH4's open question; what is not acceptable is not saying so.
    return {"ok": True, "encryptedMessagesLost": True}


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

    **AUTH12: that proof is now a real sign-in, not a hash read.** This checked
    `verify_password(..., users.password_hash)`, and after the cutover that column is NULL for every
    account created since -- so the route would have answered 401 "current password is incorrect"
    to everybody, forever, making U4's recovery unreachable end to end (you cannot attach an
    address, so you can never receive a code). Verifying at the provider keeps the property the
    paragraph above describes and is strictly stronger than comparing against a local hash.
    """
    email = _normalise_email(body.email)
    if not _plausible_email(email):
        raise HTTPException(400, "that does not look like an email address")

    # Before the transaction: this is a network call, and holding a connection across it is the
    # same mistake U4's own reset flow avoided by hashing outside the transaction.
    try:
        supabase_client.sign_in_with_password(
            supabase_client.email_for_username(user["username"]), body.currentPassword)
    except supabase_client.SupabaseUnavailable:
        raise HTTPException(503, _UNAVAILABLE)
    except supabase_client.SupabaseAuthError:
        raise HTTPException(401, "current password is incorrect")

    with get_db() as db:
        try:
            db.execute("UPDATE users SET email = %s WHERE id = %s", (email, user["id"]))
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "that email is already on another account")

    audit.record("email_set", user_id=user["id"], username=user["username"])
    return {"ok": True}


@router.post("/api/auth/logout-all")
def logout_all(response: Response,
               access_token: Optional[str] = Cookie(default=None, alias=config.ACCESS_COOKIE),
               user=Depends(get_current_user)):
    """Sign out everywhere, including here. Both halves, because either alone is a half-measure:
    `tokens_valid_after` refuses the access tokens already issued, and the provider-side global
    sign-out stops new ones being minted from a refresh token.

    **The second half is remote, so it can fail, and this used to report success when it did.**
    A review proved the consequence: with the provider's `/logout` unreachable, a held refresh
    cookie answered `POST /api/auth/refresh` with 204 and `/api/auth/me` with 200 two seconds
    later. `tokens_valid_after` cannot catch that -- the re-minted token's `iat` is newer than the
    cutoff by construction. So the failure is now recorded (`pending_signout_at`, migration 11)
    where `refresh_session` will act on it, AND surfaced to the caller, because "your other
    sessions are still live" is not something to learn from a log line. The local cookies are
    cleared regardless: this browser asked to leave and it leaves.
    """
    revoke_tokens_for_user(user["id"])
    revoked = True
    if access_token:
        try:
            supabase_client.sign_out(access_token, scope="global", strict=True)
        except (supabase_client.SupabaseAuthError, supabase_client.SupabaseUnavailable):
            revoked = False
            mark_signout_pending(user["id"])
            log.error("global sign-out for %r failed; refresh tokens may still be live. Marked "
                      "pending -- the next refresh attempt will retry it and be refused.",
                      user["username"])
    _clear_auth_cookies(response)

    if not revoked:
        audit.record("logout_all", user_id=user["id"], username=user["username"],
                     detail="provider sign-out FAILED; revocation deferred")
        # 502, not 200: the one thing this route promises is the part that did not happen. Deferred
        # rather than lost -- any attempt to use a surviving refresh token is now refused -- but the
        # caller is told, because during a provider outage the surviving sessions keep their own
        # access tokens working until those expire.
        return JSONResponse(status_code=502, content={
            "ok": False,
            "detail": "you are signed out here, and every existing access token is now refused. "
                      "The identity provider could not be reached to revoke the refresh tokens, "
                      "so that has been deferred and will complete automatically -- any attempt "
                      "to use one is refused in the meantime. Retry if you want it confirmed.",
        })

    audit.record("logout_all", user_id=user["id"], username=user["username"])
    return {"ok": True}
