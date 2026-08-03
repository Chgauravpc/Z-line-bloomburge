from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server.auth import get_current_user
from server.db import get_db

router = APIRouter()


class OneTimeKeyIn(BaseModel):
    keyId: str
    publicKey: str
    # Ed25519 signature (by the publisher's own identity key) over f"{keyId}:{publicKey}".
    # Verified by the claimant before use -- see server/db.py's migration 3 docstring for why.
    signature: str


class PublishKeysRequest(BaseModel):
    identityCurve25519: str
    identityEd25519: str
    oneTimeKeys: List[OneTimeKeyIn]


class OneTimeKeyOut(BaseModel):
    keyId: str
    publicKey: str
    signature: str


class ClaimResponse(BaseModel):
    identityCurve25519: str
    identityEd25519: str
    oneTimeKey: Optional[OneTimeKeyOut] = None


class IdentityResponse(BaseModel):
    identityCurve25519: str
    identityEd25519: str


@router.post("/api/keys/publish")
def publish_keys(body: PublishKeysRequest, user=Depends(get_current_user)):
    with get_db() as db:
        db.execute(
            """INSERT INTO identity_keys (user_id, curve25519_key, ed25519_key, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                 curve25519_key = excluded.curve25519_key,
                 ed25519_key = excluded.ed25519_key,
                 updated_at = excluded.updated_at""",
            (user["id"], body.identityCurve25519, body.identityEd25519, datetime.now(timezone.utc).isoformat()),
        )
        for otk in body.oneTimeKeys:
            db.execute(
                """INSERT OR IGNORE INTO one_time_keys (user_id, key_id, public_key, signature)
                   VALUES (?, ?, ?, ?)""",
                (user["id"], otk.keyId, otk.publicKey, otk.signature),
            )
    return {"ok": True}


@router.get("/api/keys/identity/{username}", response_model=IdentityResponse)
def get_identity(username: str, user=Depends(get_current_user)):
    """Read-only identity keys, for computing a fingerprint to verify (tracker D3).

    Deliberately separate from `claim_keys`: that endpoint consumes one of the target's
    one-time keys on every call (tracker D8 — a finite, replenished-on-demand supply), so
    viewing a contact's fingerprint to verify it must not cost them one.
    """
    with get_db() as db:
        identity = db.execute(
            """SELECT identity_keys.curve25519_key, identity_keys.ed25519_key
               FROM identity_keys JOIN users ON users.id = identity_keys.user_id
               WHERE users.username = ?""",
            (username,),
        ).fetchone()
    if identity is None:
        raise HTTPException(404, "user has not set up messaging yet")
    return IdentityResponse(
        identityCurve25519=identity["curve25519_key"], identityEd25519=identity["ed25519_key"]
    )


@router.get("/api/keys/count")
def key_count(user=Depends(get_current_user)):
    with get_db() as db:
        row = db.execute(
            "SELECT COUNT(*) AS n FROM one_time_keys WHERE user_id = ? AND claimed = 0", (user["id"],)
        ).fetchone()
    return {"unclaimed": row["n"]}


@router.get("/api/keys/claim/{username}", response_model=ClaimResponse)
def claim_keys(username: str, user=Depends(get_current_user)):
    with get_db() as db:
        target = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if target is None:
            raise HTTPException(404, "no such user")
        identity = db.execute(
            "SELECT curve25519_key, ed25519_key FROM identity_keys WHERE user_id = ?", (target["id"],)
        ).fetchone()
        if identity is None:
            raise HTTPException(404, "user has not set up messaging yet")

        claimed = db.execute(
            """UPDATE one_time_keys SET claimed = 1
               WHERE id = (
                 SELECT id FROM one_time_keys WHERE user_id = ? AND claimed = 0 LIMIT 1
               )
               RETURNING key_id, public_key, signature""",
            (target["id"],),
        ).fetchone()

    otk = (
        OneTimeKeyOut(keyId=claimed["key_id"], publicKey=claimed["public_key"], signature=claimed["signature"])
        if claimed
        else None
    )
    return ClaimResponse(
        identityCurve25519=identity["curve25519_key"],
        identityEd25519=identity["ed25519_key"],
        oneTimeKey=otk,
    )
