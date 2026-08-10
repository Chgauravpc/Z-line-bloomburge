import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import bcrypt
from fastapi import Cookie, Depends, HTTPException

from server import audit, config
from server.db import get_db

SESSION_COOKIE = "zlcg_session"
SESSION_TTL_DAYS = 30
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,24}$")


def _hash_token(token: str) -> str:
    """One-way digest of a session token, for storage in `sessions.token` (tracker D1).

    Storing the raw bearer token would mean a leaked database dump handed over a working,
    unexpired login for every account -- the single highest-value secret in the table. Hashing
    it the same way passwords already are (one-way, looked up by matching the hash of what the
    caller presents) means a stolen `sessions` table yields nothing usable: SHA-256 of a
    32-byte `secrets.token_urlsafe` value is not invertible and not worth brute-forcing. Plain
    SHA-256 (not bcrypt) is correct here, unlike passwords: the input already has 256 bits of
    entropy from `secrets.token_urlsafe`, so there is no low-entropy guessing to slow down --
    only a lookup key to compute. This still matters on Postgres/Supabase, which encrypts the
    database at rest by default -- that protects the disk, not a database dump or a leaked
    connection string, which is exactly the scenario this hash defends against.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def valid_username(username: str) -> bool:
    return bool(USERNAME_RE.match(username))


def hash_password(password: str) -> bytes:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())


def verify_password(password: str, password_hash: bytes) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash)
    except ValueError:
        return False


def create_session(user_id: UUID, *, ip: Optional[str] = None,
                    user_agent: Optional[str] = None) -> str:
    # The raw token is what the caller gets (it becomes the cookie value); only its hash is
    # ever written to disk. Nothing downstream of this function should see the raw value again.
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    with get_db() as db:
        db.execute(
            """INSERT INTO sessions (token, user_id, created_at, expires_at, ip, user_agent,
                                      last_seen_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (_hash_token(token), user_id, now.isoformat(), expires.isoformat(),
             ip, user_agent, now.isoformat()),
        )
    return token


def delete_session(token: str) -> None:
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token = %s", (_hash_token(token),))


def delete_sessions_for_user(user_id: UUID, *, except_token: Optional[str] = None) -> int:
    """Sign out everywhere. A9's missing DELETE ... WHERE user_id = ?."""
    with get_db() as db:
        if except_token:
            # except_token arrives raw (a caller's own cookie value, e.g. from
            # routers/auth.py's change_password) -- hash it before comparing, same as every
            # other lookup against this column.
            cur = db.execute(
                "DELETE FROM sessions WHERE user_id = %s AND token != %s",
                (user_id, _hash_token(except_token)))
        else:
            cur = db.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
        return cur.rowcount


def sweep_expired_sessions() -> int:
    """DELETE FROM sessions WHERE expires_at <= now. Called by the housekeeping loop."""
    with get_db() as db:
        cur = db.execute(
            "DELETE FROM sessions WHERE expires_at <= %s", (datetime.now(timezone.utc).isoformat(),))
        return cur.rowcount


def user_for_token(token: Optional[str]):
    if not token:
        return None
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    expired = False
    with get_db() as db:
        row = db.execute(
            """SELECT users.id, users.username, users.app_role, sessions.last_seen_at
               FROM sessions
               JOIN users ON users.id = sessions.user_id
               WHERE sessions.token = %s AND sessions.expires_at > %s AND users.is_active = 1""",
            (_hash_token(token), now_iso),
        ).fetchone()
        if row is None:
            return None

        # Both statements below match the same hashed column the SELECT above just did --
        # comparing against the raw `token` here would simply match no row (the column holds
        # hashes, not raw tokens), silently turning the idle-expiry sweep and the touch update
        # into no-ops rather than raising anything.
        last_seen = row["last_seen_at"]
        if last_seen:
            idle_for = now - datetime.fromisoformat(last_seen)
            if idle_for > timedelta(days=config.SESSION_IDLE_TIMEOUT_DAYS):
                db.execute("DELETE FROM sessions WHERE token = %s", (_hash_token(token),))
                expired = True
            elif idle_for > timedelta(seconds=config.SESSION_TOUCH_INTERVAL_SEC):
                db.execute(
                    "UPDATE sessions SET last_seen_at = %s WHERE token = %s",
                    (now_iso, _hash_token(token)))

    # audit.record opens its OWN connection and commits it. Called only after the block above
    # has exited (and committed) -- calling it from inside a still-open get_db() transaction
    # on the same thread would have this connection's write wait on busy_timeout for a lock
    # this same thread is holding, via the outer transaction it cannot commit until this call
    # returns.
    if expired:
        audit.record("session_idle_expired", user_id=row["id"], username=row["username"])
        return None

    return row


def get_current_user_optional(zlcg_session: Optional[str] = Cookie(default=None)):
    return user_for_token(zlcg_session)


def get_current_user(zlcg_session: Optional[str] = Cookie(default=None)):
    user = user_for_token(zlcg_session)
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user


def require_admin(user=Depends(get_current_user)):
    """403 for a signed-in non-admin, 401 for nobody. Reads users.app_role -- NOT
    user_profiles.role, which is a personalisation persona and carries no authority."""
    if user["app_role"] != "admin":
        raise HTTPException(403, "admin access required")
    return user
