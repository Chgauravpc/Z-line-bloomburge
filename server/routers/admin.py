"""The admin-only surface: invites, the audit trail, and role management.

Every route here sits behind `require_admin` (403 for a signed-in non-admin, 401 for
nobody) -- see server/auth.py. It is ALSO registered with the router-level AUTHENTICATED
dependency in server/main.py, the same as every other router, so the enforcement matrix in
tests/test_auth_authorization.py has no exceptions to remember; require_admin is what
actually restricts it to admins.
"""

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server import audit
from server.auth import require_admin
from server.db import get_db

router = APIRouter()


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
               VALUES (?, ?, ?, ?, ?, ?)""",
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
def read_audit(limit: int = 100, event: str | None = None, user=Depends(require_admin)):
    return audit.recent(limit=limit, event=event)


class RoleBody(BaseModel):
    appRole: str


@router.put("/api/admin/users/{username}/role")
def set_role(username: str, body: RoleBody, user=Depends(require_admin)):
    if body.appRole not in ("user", "admin"):
        raise HTTPException(400, "appRole must be 'user' or 'admin'")

    with get_db() as db:
        target = db.execute(
            "SELECT id, app_role FROM users WHERE username = ?", (username,)
        ).fetchone()
        if target is None:
            raise HTTPException(404, "no such user")

        if target["app_role"] == "admin" and body.appRole == "user":
            remaining = db.execute(
                "SELECT COUNT(*) AS n FROM users WHERE app_role = 'admin' AND id != ?",
                (target["id"],),
            ).fetchone()["n"]
            if remaining == 0:
                raise HTTPException(
                    400, "cannot remove the last admin -- promote someone else first")

        db.execute("UPDATE users SET app_role = ? WHERE id = ?", (body.appRole, target["id"]))

    audit.record("role_changed", user_id=user["id"], username=user["username"],
                 detail=f"{username} -> {body.appRole}")
    return {"username": username, "appRole": body.appRole}
