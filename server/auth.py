import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
from fastapi import Cookie, HTTPException

from server.db import get_db

SESSION_COOKIE = "zlcg_session"
SESSION_TTL_DAYS = 30
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,24}$")


def _hash_token(token: str) -> str:
    """One-way digest of a session token, for storage in `sessions.token` (tracker D1).

    zlcg.db cannot be encrypted at rest as a whole file today (see server/backup_db.py's
    module docstring for why SQLCipher was rejected), so a leaked or stolen copy of the live
    database is a real exposure. Storing the raw bearer token there meant that exposure handed
    over a working, unexpired login for every account on the box -- the single highest-value
    secret in the table. Hashing it the same way passwords already are (one-way, looked up by
    matching the hash of what the caller presents) means a stolen `sessions` table yields
    nothing usable: SHA-256 of a 32-byte `secrets.token_urlsafe` value is not invertible and not
    worth brute-forcing. Plain SHA-256 (not bcrypt) is correct here, unlike passwords: the input
    already has 256 bits of entropy from `secrets.token_urlsafe`, so there is no low-entropy
    guessing to slow down -- only a lookup key to compute.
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


def create_session(user_id: int) -> str:
    # The raw token is what the caller gets (it becomes the cookie value); only its hash is
    # ever written to disk. Nothing downstream of this function should see the raw value again.
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    with get_db() as db:
        db.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash_token(token), user_id, now.isoformat(), expires.isoformat()),
        )
    return token


def delete_session(token: str) -> None:
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token = ?", (_hash_token(token),))


def user_for_token(token: Optional[str]):
    if not token:
        return None
    with get_db() as db:
        row = db.execute(
            """SELECT users.id, users.username FROM sessions
               JOIN users ON users.id = sessions.user_id
               WHERE sessions.token = ? AND sessions.expires_at > ?""",
            (_hash_token(token), datetime.now(timezone.utc).isoformat()),
        ).fetchone()
    return row


def get_current_user_optional(zlcg_session: Optional[str] = Cookie(default=None)):
    return user_for_token(zlcg_session)


def get_current_user(zlcg_session: Optional[str] = Cookie(default=None)):
    user = user_for_token(zlcg_session)
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user
