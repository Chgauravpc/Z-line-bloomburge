from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server import audit, config, ratelimit
from server.auth import get_current_user
from server.db import get_db

router = APIRouter()


class OneTimeKeyIn(BaseModel):
    keyId: str
    publicKey: str


class PublishKeysRequest(BaseModel):
    identityCurve25519: str
    identityEd25519: str
    oneTimeKeys: List[OneTimeKeyIn]


class OneTimeKeyOut(BaseModel):
    keyId: str
    publicKey: str


class ClaimResponse(BaseModel):
    identityCurve25519: str
    identityEd25519: str
    oneTimeKey: Optional[OneTimeKeyOut] = None


@router.post("/api/keys/publish")
def publish_keys(body: PublishKeysRequest, user=Depends(get_current_user)):
    if len(body.oneTimeKeys) > config.KEYS_MAX_PER_PUBLISH:
        raise HTTPException(400, f"at most {config.KEYS_MAX_PER_PUBLISH} one-time keys per call")

    limit, window = config.RL_KEYS_PUBLISH_PER_USER
    decision = ratelimit.take(f"keys_publish:user:{user['id']}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", user_id=user["id"], username=user["username"],
                     detail="keys_publish")
        raise HTTPException(429, "too many key publishes -- slow down",
                            headers={"Retry-After": str(decision.retry_after_sec)})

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
        unclaimed = db.execute(
            "SELECT COUNT(*) AS n FROM one_time_keys WHERE user_id = ? AND claimed = 0",
            (user["id"],),
        ).fetchone()["n"]
        if unclaimed + len(body.oneTimeKeys) > config.KEYS_MAX_UNCLAIMED_PER_USER:
            raise HTTPException(
                400, f"at most {config.KEYS_MAX_UNCLAIMED_PER_USER} unclaimed one-time keys "
                     "per account -- publish fewer, or wait for existing ones to be claimed")
        for otk in body.oneTimeKeys:
            db.execute(
                """INSERT INTO one_time_keys (user_id, key_id, public_key, claimed)
                   VALUES (?, ?, ?, 0)
                   ON CONFLICT(user_id, key_id) DO UPDATE SET
                       public_key = excluded.public_key,
                       claimed = 0""",
                (user["id"], otk.keyId, otk.publicKey),
            )
    audit.record("keys_published", user_id=user["id"], username=user["username"],
                 detail=f"{len(body.oneTimeKeys)} one-time keys")
    return {"ok": True}


@router.get("/api/keys/count")
def key_count(user=Depends(get_current_user)):
    with get_db() as db:
        row = db.execute(
            "SELECT COUNT(*) AS n FROM one_time_keys WHERE user_id = ? AND claimed = 0", (user["id"],)
        ).fetchone()
    return {"unclaimed": row["n"]}


@router.get("/api/keys/claim/{username}", response_model=ClaimResponse)
def claim_keys(username: str, user=Depends(get_current_user)):
    limit, window = config.RL_KEYS_CLAIM_PER_USER
    decision = ratelimit.take(f"keys_claim:user:{user['id']}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", user_id=user["id"], username=user["username"],
                     detail="keys_claim")
        raise HTTPException(429, "too many key claims -- slow down",
                            headers={"Retry-After": str(decision.retry_after_sec)})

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
               RETURNING key_id, public_key""",
            (target["id"],),
        ).fetchone()

    # Exhausting a victim's one-time keys cannot be prevented -- claiming one is the protocol
    # -- but it can be slowed (the rate limit above) and made VISIBLE, which today it is not.
    audit.record("keys_claimed", user_id=user["id"], username=user["username"],
                 detail=f"target={username}")

    otk = OneTimeKeyOut(keyId=claimed["key_id"], publicKey=claimed["public_key"]) if claimed else None
    return ClaimResponse(
        identityCurve25519=identity["curve25519_key"],
        identityEd25519=identity["ed25519_key"],
        oneTimeKey=otk,
    )
