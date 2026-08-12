"""Who is calling, and whether they may.

**AUTH12 changed the answer to the first question.** This module used to own the credential:
`create_session` minted a 32-byte opaque token, stored its SHA-256 in `sessions`, and
`user_for_token` looked it up on every request. Supabase Auth owns the credential now (AUTH1,
docs/ARCHITECTURE.md Section 9), so what remains here is verification plus the local
projection -- see `user_and_claims_for_access_token`, which is the single place a request's
identity is established.

What went, and why it is a deletion rather than a deprecation: `create_session`,
`delete_session`, `delete_sessions_for_user`, `user_for_token` and the token hash they shared.
Keeping them would have left a second, differently-behaved answer to "is this session valid"
sitting next to the real one -- AUTH8's stated failure, and the app would have believed its own.
`sweep_expired_sessions` survives on purpose: the `sessions` TABLE still exists (migration 6's
rule is append-only, and AUTH7's import path may still need what is in it on a deployment that
isn't empty), so the janitor that prunes rows nothing writes any more still has a job.

`hash_password` and `verify_password` went with them. **There is no bcrypt PASSWORD path left in
this application**, and that is the point rather than a side effect: a password-hashing helper
sitting here unused is the seed of the second credential path AUTH8 warns about, and the next
person needing "just a quick local password check" would find it. `admin_cli.py reset-password` --
the last caller -- now sets the password at the provider, where it actually lives, instead of
writing a `users.password_hash` no code path reads.

**Narrowed from "no bcrypt anywhere" when U4 merged**, and the narrowing is deliberate rather than
a concession. U4's emailed recovery hashes its six-digit code at rest, which is a real requirement
(a `password_resets` table read out of a backup must not hand over live codes) and is not a
credential this application verifies logins against. So bcrypt stays, for that one job, behind
`hash_reset_code` / `verify_reset_code` -- named for what they do so that nobody can reach for them
as a password check, which is the actual property AUTH8 wanted. `bcrypt` therefore also stays in
`requirements.txt`.
"""

import re
import time
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

import bcrypt
from fastapi import Cookie, Depends, HTTPException

from server import config, supabase_auth
from server.db import get_db

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,24}$")


def valid_username(username: str) -> bool:
    return bool(USERNAME_RE.match(username))


def hash_reset_code(code: str) -> bytes:
    """Hash U4's one-time recovery code for storage. NOT a password hash -- see the module
    docstring for why the distinction is in the name.

    bcrypt's cost is a feature for a six-digit secret rather than the liability it would be for a
    high-entropy one, but it is not what makes six digits safe: `password_resets.attempts` and its
    cap are. A million guesses beats any six-digit code however it is stored.
    """
    return bcrypt.hashpw(code.encode("utf-8"), bcrypt.gensalt())


def verify_reset_code(code: str, code_hash: bytes | memoryview) -> bool:
    """Constant-time-ish comparison via bcrypt. `memoryview` because psycopg hands BYTEA back as
    one, and `bcrypt.checkpw` will not take it."""
    try:
        return bcrypt.checkpw(code.encode("utf-8"), bytes(code_hash))
    except ValueError:
        # A malformed stored hash -- refuse rather than raise into a 500 on a route whose entire
        # design is to answer identically whatever happens.
        return False


def revoke_tokens_for_user(user_id: UUID) -> datetime:
    """Refuse every access token this account already holds, from the next request onward.
    Returns the cutoff it set.

    The replacement for `delete_sessions_for_user`, and the reason migration 11 exists. A
    verified JWT has no row to delete: revoking Supabase's refresh tokens
    (`supabase_client.sign_out(scope="global")`) stops new access tokens being minted and does
    nothing about the ones already in a browser, which stay valid until their own `exp`. Both
    halves are needed, and this is the half that is immediate.

    **The cutoff is the start of the NEXT second, and that is not an off-by-one.** A JWT's `iat`
    is whole seconds. A cutoff of exactly `date_trunc('second', now())` under an `iat < cutoff`
    comparison leaves every token minted during that same second still valid -- including one an
    attacker obtained a few hundred milliseconds before the victim pressed "sign out
    everywhere", which is exactly the case this exists for. Rounding up closes it: every token
    issued in the current second or earlier is refused. The cost is that a caller who wants to
    stay signed in has to wait for the boundary before minting its replacement -- see
    `wait_until`, used by `change_password` and by nothing else.
    """
    with get_db() as db:
        row = db.execute(
            "UPDATE users SET tokens_valid_after = "
            "    date_trunc('second', now()) + interval '1 second' "
            "WHERE id = %s RETURNING tokens_valid_after",
            (user_id,),
        ).fetchone()
    return row["tokens_valid_after"]


def mark_signout_pending(user_id: UUID) -> None:
    """Record that a global sign-out was intended and did not reach the provider (migration 11).

    The other half of `revoke_tokens_for_user`, and the half a review found silently optional.
    That column refuses the access tokens already issued; only the provider can kill a refresh
    token, and `POST /api/auth/refresh` consulted nothing local -- so a failed
    `supabase_client.sign_out` left a held refresh cookie able to re-mint access tokens whose
    `iat` is NEWER than the cutoff, which `tokens_valid_after` cannot refuse by construction.
    "Sign out everywhere" and "change my password" both reported success anyway.

    Setting this makes the intent durable rather than best-effort: `routers.auth.refresh_session`
    refuses every refresh for an account carrying it, and retries the sign-out with the access
    token it just obtained -- which is the one moment a valid token for that account is in our
    hands again. Cleared only by that retry succeeding, never by a login: clearing on login would
    hand the attacker's refresh chain straight back.
    """
    with get_db() as db:
        db.execute("UPDATE users SET pending_signout_at = now() WHERE id = %s", (user_id,))


def clear_signout_pending(user_id: UUID) -> None:
    """Only ever called after a global sign-out has actually succeeded. See above for why that
    is the only safe trigger."""
    with get_db() as db:
        db.execute("UPDATE users SET pending_signout_at = NULL WHERE id = %s", (user_id,))


def wait_until(cutoff: datetime) -> None:
    """Block until `cutoff` has passed. Bounded by one second, by construction.

    The other half of `revoke_tokens_for_user`'s rounding up. `iat` comes from the provider, so
    the only lever on it is *when* the token is asked for. Sub-second, on an operation that
    already makes three network calls, and this runs in FastAPI's threadpool for a `def` route
    rather than on the event loop.
    """
    remaining = (cutoff - datetime.now(timezone.utc)).total_seconds()
    if remaining > 0:
        time.sleep(min(remaining, 1.0))


def sweep_expired_sessions() -> int:
    """DELETE FROM sessions WHERE expires_at <= now. Called by the housekeeping loop.

    Nothing writes `sessions` since AUTH12 -- this prunes what a pre-cutover deployment left
    behind, and is a no-op on a database that never had any."""
    with get_db() as db:
        cur = db.execute(
            "DELETE FROM sessions WHERE expires_at <= %s", (datetime.now(timezone.utc).isoformat(),))
        return cur.rowcount


def user_and_claims_for_access_token(token: Optional[str]) -> Optional[tuple[dict, dict]]:
    """Verify a Supabase access token and resolve the caller. Returns `(user, claims)` or None.

    **This is the one place a request's identity is established** (AUTH12's cutover). It
    replaced `user_for_token`, which looked a hashed opaque token up in `sessions`. There is no
    second path and there must not be: two answers to "is this session valid" is the exact bug
    AUTH8 names, and the app would believe its own.

    Two steps, and the second is not a leftover:

    1. `supabase_auth.verify_supabase_jwt` -- signature, pinned algorithm, issuer, audience,
       `exp`/`nbf`. Supabase owns the credential and the expiry.
    2. A read of the LOCAL `users` projection, which is where `username`, `app_role` and
       `is_active` live and where they can only live (docs/ARCHITECTURE.md Section 9: there is
       no foreign key across the identity boundary, and reaching into the Supabase project for
       a username would be the cross-database join that boundary exists to prevent). It is
       also what keeps AC6's suspension immediate -- a suspended account is refused on its very
       next request rather than when its token happens to expire -- and what enforces
       `tokens_valid_after`.

    A token that verifies but matches no local row resolves to None rather than to a
    half-known caller. That is the reachable case AUTH5 warned about: an identity created
    against a project whose `sub` was never projected here.
    """
    if not token:
        return None
    try:
        claims = supabase_auth.verify_supabase_jwt(token)
    except supabase_auth.SupabaseJWTError:
        # Never logged with the token in it, and never distinguished for the caller: expired,
        # forged and unparseable all look identical from outside (AUTH12's "the token appears
        # in no log line", plus the anti-enumeration property login already has).
        return None

    sub = claims.get("sub")
    try:
        user_id = UUID(str(sub))
    except (TypeError, ValueError):
        return None

    with get_db() as db:
        row = db.execute(
            """SELECT id, username, app_role, tokens_valid_after FROM users
               WHERE id = %s AND is_active = 1""",
            (user_id,),
        ).fetchone()
    if row is None:
        return None

    valid_after = row["tokens_valid_after"]
    if valid_after is not None:
        iat = claims.get("iat")
        if iat is None:
            return None
        issued = datetime.fromtimestamp(int(iat), timezone.utc)
        if issued < valid_after:
            # Signed out everywhere, password changed, or suspended-then-reinstated. The token
            # is still cryptographically valid; it is just no longer ours to accept.
            return None

    # A plain dict, not the row: `tokens_valid_after` is an implementation detail of revocation
    # and every caller downstream of here expects exactly these three keys.
    user = {"id": row["id"], "username": row["username"], "app_role": row["app_role"]}
    return user, claims


def user_for_access_token(token: Optional[str]) -> Optional[dict]:
    """`user_and_claims_for_access_token` without the claims. What both WebSocket handshakes
    used to call as `user_for_token`; they now want the claims too (for `exp`), so they use the
    pair directly and this is for everything else."""
    resolved = user_and_claims_for_access_token(token)
    return None if resolved is None else resolved[0]


def get_current_user_optional(
        access_token: Optional[str] = Cookie(default=None, alias=config.ACCESS_COOKIE)):
    return user_for_access_token(access_token)


def get_current_user(
        access_token: Optional[str] = Cookie(default=None, alias=config.ACCESS_COOKIE)):
    user = user_for_access_token(access_token)
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user


def require_admin(user=Depends(get_current_user)):
    """403 for a signed-in non-admin, 401 for nobody. Reads users.app_role -- NOT
    user_profiles.role, which is a personalisation persona and carries no authority."""
    if user["app_role"] != "admin":
        raise HTTPException(403, "admin access required")
    return user
