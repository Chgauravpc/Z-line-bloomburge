"""Password hashing + opaque server-side sessions. Session tokens are random and
stored server-side (revocable), not signed/self-contained like a JWT.
"""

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
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    with get_db() as db:
        db.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user_id, now.isoformat(), expires.isoformat()),
        )
    return token


def delete_session(token: str) -> None:
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token = ?", (token,))


def user_for_token(token: Optional[str]):
    """Shared by the Cookie-based HTTP dependencies below and the WebSocket handshake
    in routers/messages.py, which has no access to FastAPI's Cookie() dependency
    injection and must read the session cookie manually."""
    if not token:
        return None
    with get_db() as db:
        row = db.execute(
            """SELECT users.id, users.username FROM sessions
               JOIN users ON users.id = sessions.user_id
               WHERE sessions.token = ? AND sessions.expires_at > ?""",
            (token, datetime.now(timezone.utc).isoformat()),
        ).fetchone()
    return row


def get_current_user_optional(zlcg_session: Optional[str] = Cookie(default=None)):
    return user_for_token(zlcg_session)


def get_current_user(zlcg_session: Optional[str] = Cookie(default=None)):
    user = user_for_token(zlcg_session)
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user
