import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from server import audit
from server.auth import SESSION_COOKIE, get_current_user, verify_password
from server.db import get_db

log = logging.getLogger("zlcg.account")

router = APIRouter()


@router.get("/api/account/export")
def export_account_data(user=Depends(get_current_user)):
    """D4 (2.7): a machine-readable copy of every row this account appears in, so a
    GDPR/CCPA 'send me my data' request has a real answer instead of none. Message
    ciphertext is exported as stored -- the server cannot decrypt it, and that opacity
    is the whole point of D2/D3, not something this endpoint should try to work around.
    """

    with get_db() as db:
      account = db.execute(
          'SELECT username, created_at AS "createdAt", app_role AS "appRole" '
          "FROM users WHERE id = %s",
          (user["id"],),
      ).fetchone()

      profile = db.execute(
          'SELECT role, intent, industries, updated_at AS "updatedAt" '
          "FROM user_profiles WHERE user_id = %s",
          (user["id"],),
      ).fetchone()

      sessions = db.execute(
          'SELECT created_at AS "createdAt", ip, user_agent AS "userAgent", '
          'last_seen_at AS "lastSeenAt" FROM sessions WHERE user_id = %s',
          (user["id"],),
      ).fetchall()

      identity_keys = db.execute(
          'SELECT curve25519_key AS "curve25519Key", ed25519_key AS "ed25519Key", '
          'updated_at AS "updatedAt" FROM identity_keys WHERE user_id = %s',
          (user["id"],),
      ).fetchone()

      messages = db.execute(
          """SELECT m.msg_type AS "msgType", m.ciphertext, m.created_at AS "createdAt",
                    m.delivered, s.username AS "senderUsername",
                    r.username AS "recipientUsername"
              FROM messages m
              JOIN users s ON s.id = m.sender_id
              JOIN users r ON r.id = m.recipient_id
              WHERE m.sender_id = %s OR m.recipient_id = %s
              ORDER BY m.created_at ASC""",
          (user["id"], user["id"]),
      ).fetchall()
     
    return {
        "account": account,
        "profile": profile,
        "sessions": sessions,
        "identityKeys": identity_keys,
        "messages": messages,
        "note": ("message ciphertext is end-to-end encrypted -- this server cannot read it; "
                 "only a client holding the matching Olm identity key can decrypt it."),
    }

class AccountDeleteRequest(BaseModel):
    password: str


@router.delete("/api/account")
def delete_account(body: AccountDeleteRequest, response: Response, user=Depends(get_current_user)):
    """D4 (2.7): the erasure half of retention/export/erasure. Requires re-entering the
    current password -- the same friction /api/auth/password already applies to a change --
    since this is irreversible and a hijacked session cookie alone must not be enough to
    destroy an account.

    Messages this account sent or received are hard-deleted along with it: they're one row
    shared with the other party, so there is no way to erase this account's data without
    also removing that party's copy of the same conversation. auth_events and invite_codes
    keep their rows -- user_id/created_by are nulled instead of deleting the row outright,
    which is exactly what those columns being nullable was for (server/db.py's
    _AUTH_HARDENING comment on auth_events).
    """
    with get_db() as db:
        row = db.execute(
            "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
        ).fetchone()
        if not verify_password(body.password, row["password_hash"]):
            raise HTTPException(401, "password is incorrect")

        db.execute("UPDATE auth_events SET user_id = NULL WHERE user_id = %s", (user["id"],))
        db.execute("UPDATE invite_codes SET created_by = NULL WHERE created_by = %s", (user["id"],))
        db.execute(
            "DELETE FROM messages WHERE sender_id = %s OR recipient_id = %s",
            (user["id"], user["id"]),
        )
        db.execute("DELETE FROM identity_key_history WHERE user_id = %s", (user["id"],))
        db.execute("DELETE FROM one_time_keys WHERE user_id = %s", (user["id"],))
        db.execute("DELETE FROM identity_keys WHERE user_id = %s", (user["id"],))
        db.execute("DELETE FROM user_profiles WHERE user_id = %s", (user["id"],))
        db.execute("DELETE FROM sessions WHERE user_id = %s", (user["id"],))
        db.execute("DELETE FROM users WHERE id = %s", (user["id"],))

    response.delete_cookie(SESSION_COOKIE)
    audit.record("account_deleted", username=user["username"])
    return {"ok": True}