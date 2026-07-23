import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel

from server.auth import (
    SESSION_COOKIE,
    SESSION_TTL_DAYS,
    create_session,
    delete_session,
    get_current_user,
    hash_password,
    valid_username,
    verify_password,
)
from server import config
from server.db import get_db

router = APIRouter()


class Credentials(BaseModel):
    username: str
    password: str


class MeResponse(BaseModel):
    username: str


def _set_session_cookie(response: Response, token: str):
    response.set_cookie(
        SESSION_COOKIE, token,
        httponly=True, samesite="lax", secure=config.SESSION_COOKIE_SECURE,
        max_age=SESSION_TTL_DAYS * 24 * 3600,
    )


@router.post("/api/auth/register", response_model=MeResponse)
def register(creds: Credentials, response: Response):
    if not valid_username(creds.username):
        raise HTTPException(400, "username must be 3-24 characters: letters, numbers, underscore")
    if len(creds.password) < 8:
        raise HTTPException(400, "password must be at least 8 characters")

    try:
        with get_db() as db:
            cur = db.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (creds.username, hash_password(creds.password), datetime.now(timezone.utc).isoformat()),
            )
            user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(409, "username already taken")

    token = create_session(user_id)
    _set_session_cookie(response, token)
    return MeResponse(username=creds.username)


@router.post("/api/auth/login", response_model=MeResponse)
def login(creds: Credentials, response: Response):
    with get_db() as db:
        row = db.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?", (creds.username,)
        ).fetchone()
    if row is None or not verify_password(creds.password, row["password_hash"]):
        raise HTTPException(401, "invalid username or password")

    token = create_session(row["id"])
    _set_session_cookie(response, token)
    return MeResponse(username=row["username"])


@router.post("/api/auth/logout")
def logout(response: Response, zlcg_session: Optional[str] = Cookie(default=None)):
    if zlcg_session:
        delete_session(zlcg_session)
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/api/auth/me", response_model=MeResponse)
def me(user=Depends(get_current_user)):
    return MeResponse(username=user["username"])
