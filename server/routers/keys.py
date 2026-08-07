from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server import audit, config, ratelimit
from server.auth import get_current_user
from server.db import get_db

router = APIRouter()

# AC13: the message claim_keys raises for BOTH "no such user" and "user has not enrolled in
# messaging" -- see the call sites for why the two must stay identical.
_NO_KEYS = "user has not set up messaging yet"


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


class RotateIdentityRequest(BaseModel):
    identityCurve25519: str
    identityEd25519: str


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
        # First-write-wins on the identity key (tracker D3). This used to be a blind
        # `ON CONFLICT DO UPDATE` -- anyone holding a session cookie could silently overwrite
        # their own identity key on every call, with no change record and no way for a peer's
        # client to ever notice. A caller who actually wants to change it now has to call
        # POST /api/keys/rotate-identity, which records the change instead of overwriting in
        # place. This endpoint accepts only: no identity on file yet (first publish), or the
        # same identity republished (an idempotent no-op -- messenger.ts's replenish-on-login
        # path calls this on every session start with the account's unchanged identity keys).
        existing = db.execute(
            "SELECT curve25519_key, ed25519_key FROM identity_keys WHERE user_id = %s",
            (user["id"],),
        ).fetchone()
        if existing is None:
            db.execute(
                """INSERT INTO identity_keys (user_id, curve25519_key, ed25519_key, updated_at)
                   VALUES (%s, %s, %s, %s)""",
                (user["id"], body.identityCurve25519, body.identityEd25519,
                 datetime.now(timezone.utc).isoformat()),
            )
        elif (existing["curve25519_key"] != body.identityCurve25519
              or existing["ed25519_key"] != body.identityEd25519):
            raise HTTPException(
                409, "an identity key is already on file -- call POST /api/keys/rotate-identity "
                     "to change it, which keeps a record of the rotation")
        # else: republishing the same identity is a no-op here -- nothing to write.

        unclaimed = db.execute(
            "SELECT COUNT(*) AS n FROM one_time_keys WHERE user_id = %s AND claimed = 0",
            (user["id"],),
        ).fetchone()["n"]
        if unclaimed + len(body.oneTimeKeys) > config.KEYS_MAX_UNCLAIMED_PER_USER:
            raise HTTPException(
                400, f"at most {config.KEYS_MAX_UNCLAIMED_PER_USER} unclaimed one-time keys "
                     "per account -- publish fewer, or wait for existing ones to be claimed")
        for otk in body.oneTimeKeys:
            # Republishing the same keyId reactivates it (claimed=0) rather than being
            # ignored -- that's origin/main's behaviour, kept as-is. signature rides along on
            # both the insert and the reactivation, since a stale signature on a reactivated
            # key would fail verification against a since-rotated identity key just as
            # correctly as a missing one would.
            db.execute(
                """INSERT INTO one_time_keys (user_id, key_id, public_key, signature, claimed)
                   VALUES (%s, %s, %s, %s, 0)
                   ON CONFLICT(user_id, key_id) DO UPDATE SET
                       public_key = excluded.public_key,
                       signature = excluded.signature,
                       claimed = 0""",
                (user["id"], otk.keyId, otk.publicKey, otk.signature),
            )
    audit.record("keys_published", user_id=user["id"], username=user["username"],
                 detail=f"{len(body.oneTimeKeys)} one-time keys")
    return {"ok": True}


@router.post("/api/keys/rotate-identity")
def rotate_identity(body: RotateIdentityRequest, user=Depends(get_current_user)):
    """The explicit path `publish_keys` now refuses to take implicitly (tracker D3).

    Writes the old and new keys to `identity_key_history` before overwriting, so a change is a
    recorded event rather than a silent swap. There is deliberately no attempt here to notify
    contacts synchronously -- that is trust-on-first-use pinning's job on the reading side
    (zentinel-ai's messenger.ts/verification.ts), which detects the change the next time a
    peer starts a session with this user, whether or not this endpoint exists to explain it.
    """
    with get_db() as db:
        existing = db.execute(
            "SELECT curve25519_key, ed25519_key FROM identity_keys WHERE user_id = %s",
            (user["id"],),
        ).fetchone()
        if existing is None:
            raise HTTPException(
                400, "no identity key on file yet -- call POST /api/keys/publish first")

        now = datetime.now(timezone.utc).isoformat()
        db.execute(
            """INSERT INTO identity_key_history
                   (user_id, old_curve25519_key, old_ed25519_key,
                    new_curve25519_key, new_ed25519_key, rotated_at)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (user["id"], existing["curve25519_key"], existing["ed25519_key"],
             body.identityCurve25519, body.identityEd25519, now),
        )
        db.execute(
            """UPDATE identity_keys SET curve25519_key = %s, ed25519_key = %s, updated_at = %s
               WHERE user_id = %s""",
            (body.identityCurve25519, body.identityEd25519, now, user["id"]),
        )
    audit.record("identity_key_rotated", user_id=user["id"], username=user["username"])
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
               WHERE users.username = %s""",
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
            "SELECT COUNT(*) AS n FROM one_time_keys WHERE user_id = %s AND claimed = 0", (user["id"],)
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

    # AC13. Both branches raise the SAME 404: a distinct "no such user" told an authenticated
    # caller, one username at a time, exactly what AC9 stopped GET /api/users from handing over
    # in bulk. The wording matches get_identity's deliberately -- that endpoint is already
    # non-distinguishing (one JOIN, one failure mode), and a DIFFERENT string here would let the
    # two be diffed to recover the distinction this change removes.
    with get_db() as db:
        target = db.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        if target is None:
            raise HTTPException(404, _NO_KEYS)
        identity = db.execute(
            "SELECT curve25519_key, ed25519_key FROM identity_keys WHERE user_id = %s", (target["id"],)
        ).fetchone()
        if identity is None:
            raise HTTPException(404, _NO_KEYS)

        # `FOR UPDATE SKIP LOCKED` is new in this move, not a syntax translation -- and it is
        # fixing a real bug the port would otherwise introduce. SQLite has one writer at a
        # time (a file lock serializes every transaction), so "pick an unclaimed row, then
        # update it" was safe by construction: nothing else could be running concurrently.
        # Postgres allows real concurrent writers, and without this clause two simultaneous
        # claims for the same user's keys could both evaluate the inner SELECT before either
        # UPDATE commits, both resolve to the SAME row id, and both callers would be handed
        # the identical one-time key -- silently breaking the "consumed exactly once"
        # guarantee tracker D8 depends on. SKIP LOCKED tells the second, concurrent claim to
        # ignore a row another transaction already has locked and pick the next unclaimed one
        # instead, rather than blocking on it or racing it.
        claimed = db.execute(
            """UPDATE one_time_keys SET claimed = 1
               WHERE id = (
                 SELECT id FROM one_time_keys WHERE user_id = %s AND claimed = 0
                 ORDER BY id LIMIT 1
                 FOR UPDATE SKIP LOCKED
               )
               RETURNING key_id, public_key, signature""",
            (target["id"],),
        ).fetchone()

    # Exhausting a victim's one-time keys cannot be prevented -- claiming one is the protocol
    # -- but it can be slowed (the rate limit above) and made VISIBLE, which today it is not.
    audit.record("keys_claimed", user_id=user["id"], username=user["username"],
                 detail=f"target={username}")

    otk = (
        OneTimeKeyOut(
            keyId=claimed["key_id"], publicKey=claimed["public_key"], signature=claimed["signature"]
        )
        if claimed
        else None
    )
    return ClaimResponse(
        identityCurve25519=identity["curve25519_key"],
        identityEd25519=identity["ed25519_key"],
        oneTimeKey=otk,
    )
