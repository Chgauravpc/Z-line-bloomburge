import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from server import audit, config, pubsub, ratelimit
from server.auth import get_current_user, user_and_claims_for_access_token
from server.db import get_db
from server.middleware import access_token_ttl_sec, websocket_origin_allowed
from server.ws_close import WS_FORBIDDEN_ORIGIN, WS_TOKEN_EXPIRED, WS_UNAUTHENTICATED

log = logging.getLogger("zlcg.messages")

router = APIRouter()

CONNECTIONS: dict[int, WebSocket] = {}


class SendRequest(BaseModel):
    # recipientUsername matches the username bound enforced at registration (valid_username
    # in server/auth.py, "3-24 characters"). msgType is 0 or 1 by construction -- libolm's own
    # convention, see zentinel-ai/src/lib/olm/messenger.ts's decryptFrom, `if (msgType !== 0)`
    # -- never anything else. ciphertext's bound (D7) is the one that actually mattered for
    # disk usage; these two close the remaining gap RL7 flagged (config.py has no length bound
    # for either today).
    recipientUsername: str = Field(max_length=24)
    msgType: int = Field(ge=0, le=1)
    ciphertext: str = Field(max_length=config.MAX_MESSAGE_CIPHERTEXT_BYTES)


class MessageOut(BaseModel):
    id: int
    senderUsername: str
    recipientUsername: str
    msgType: int
    ciphertext: str
    createdAt: str


@router.get("/api/users", response_model=List[str])
def list_users(q: str | None = None, user=Depends(get_current_user)):
    """D5. Used to return every username in the deployment to any authenticated caller --
    a full user-enumeration surface. Now: no `q` returns only people this caller has actually
    exchanged messages with (the contact list the MSG tab wants), and `q` searches by
    username prefix, capped and gated behind a minimum query length so it cannot be used to
    enumerate the directory a page at a time."""
    with get_db() as db:
        if q is None:
            rows = db.execute(
                """SELECT DISTINCT u.username FROM messages m
                   JOIN users u ON u.id = (
                       CASE WHEN m.sender_id = %s THEN m.recipient_id ELSE m.sender_id END)
                   WHERE m.sender_id = %s OR m.recipient_id = %s
                   ORDER BY u.username""",
                (user["id"], user["id"], user["id"]),
            ).fetchall()
        else:
            if len(q) < config.USER_DIRECTORY_MIN_QUERY:
                raise HTTPException(
                    400, f"q must be at least {config.USER_DIRECTORY_MIN_QUERY} characters")
            rows = db.execute(
                """SELECT username FROM users WHERE id != %s AND username LIKE %s ESCAPE '\\'
                   ORDER BY username LIMIT %s""",
                (user["id"], q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",
                 config.USER_DIRECTORY_MAX_RESULTS),
            ).fetchall()
    return [r["username"] for r in rows]


@router.post("/api/messages/send", response_model=MessageOut)
async def send_message(body: SendRequest, user=Depends(get_current_user)):
    limit, window = config.RL_MESSAGE_SEND_PER_USER
    decision = ratelimit.take(f"message_send:user:{user['id']}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", user_id=user["id"], username=user["username"],
                     detail="message_send")
        raise HTTPException(429, "too many messages sent -- slow down",
                            headers={"Retry-After": str(decision.retry_after_sec)})

    with get_db() as db:
        recipient = db.execute(
            "SELECT id FROM users WHERE username = %s", (body.recipientUsername,)
        ).fetchone()
        if recipient is None:
            raise HTTPException(404, "no such user")
        now = datetime.now(timezone.utc).isoformat()
        cur = db.execute(
            """INSERT INTO messages (sender_id, recipient_id, msg_type, ciphertext, created_at)
               VALUES (%s, %s, %s, %s, %s) RETURNING id""",
            (user["id"], recipient["id"], body.msgType, body.ciphertext, now),
        )
        msg_id = cur.fetchone()["id"]

    # Sender, recipient and message id -- NEVER the ciphertext. The server cannot read it,
    # and an audit log is not the place to start keeping a copy.
    audit.record("message_sent", user_id=user["id"], username=user["username"],
                 detail=f"to={recipient['id']} id={msg_id}")

    out = MessageOut(
        id=msg_id, senderUsername=user["username"], recipientUsername=body.recipientUsername,
        msgType=body.msgType, ciphertext=body.ciphertext, createdAt=now,
    )

    # O1 step 3: publish rather than look up CONNECTIONS and send directly. Under the default
    # memory bus this reaches the exact same socket, the exact same way, in the exact same
    # process -- see _deliver_if_still_connected below. Under STATE_BACKEND=redis, the
    # recipient's live socket may be held by a DIFFERENT worker than the one handling this
    # request; publishing to messages:<user_id> is what lets that worker's own subscription
    # (registered in ws_messages) deliver it.
    await pubsub.bus().publish(f"messages:{recipient['id']}", {"type": "message", **out.model_dump()})

    return out

@router.delete("/api/messages/{message_id}")
def delete_message(message_id: int, scope: str = "me", user=Depends(get_current_user)):
    """D4 (2.7): scope="me" hides this caller's side only; scope="everyone" -- sender only --
    removes the row outright. Once both sides have hidden it, the row is dropped for real
    rather than left as a hidden husk."""
    if scope not in ("me", "everyone"):
        raise HTTPException(400, "scope must be 'me' or 'everyone'")

    with get_db() as db:
        msg = db.execute(
            "SELECT sender_id, recipient_id FROM messages WHERE id = %s", (message_id,)
        ).fetchone()
        if msg is None or user["id"] not in (msg["sender_id"], msg["recipient_id"]):
            raise HTTPException(404, "no such message")

        if scope == "everyone":
            if user["id"] != msg["sender_id"]:
                raise HTTPException(403, "only the sender can delete a message for everyone")
            db.execute("DELETE FROM messages WHERE id = %s", (message_id,))
        else:
            column = "deleted_by_sender" if user["id"] == msg["sender_id"] else "deleted_by_recipient"
            db.execute(f"UPDATE messages SET {column} = 1 WHERE id = %s", (message_id,))
            both = db.execute(
                "SELECT deleted_by_sender, deleted_by_recipient FROM messages WHERE id = %s",
                (message_id,),
            ).fetchone()
            if both["deleted_by_sender"] and both["deleted_by_recipient"]:
                db.execute("DELETE FROM messages WHERE id = %s", (message_id,))

    audit.record("message_deleted", user_id=user["id"], username=user["username"],
                 detail=f"id={message_id} scope={scope}")
    return {"ok": True}

@router.get("/api/messages/history/{username}", response_model=List[MessageOut])
def message_history(username: str, user=Depends(get_current_user)):
    with get_db() as db:
        peer = db.execute("SELECT id, username FROM users WHERE username = %s", (username,)).fetchone()
        if peer is None:
            raise HTTPException(404, "no such user")
        rows = db.execute(
            """SELECT messages.*, s.username AS sender_username, r.username AS recipient_username
               FROM messages
               JOIN users s ON s.id = messages.sender_id
               JOIN users r ON r.id = messages.recipient_id
               WHERE (messages.sender_id = %s AND messages.recipient_id = %s)
                  OR (messages.sender_id = %s AND messages.recipient_id = %s)
               ORDER BY messages.created_at ASC""",
            (user["id"], peer["id"], peer["id"], user["id"]),
        ).fetchall()
        db.execute(
            "UPDATE messages SET delivered = 1 WHERE recipient_id = %s AND sender_id = %s",
            (user["id"], peer["id"]),
        )

    return [
        MessageOut(
            id=r["id"], senderUsername=r["sender_username"], recipientUsername=r["recipient_username"],
            msgType=r["msg_type"], ciphertext=r["ciphertext"], createdAt=r["created_at"],
        )
        for r in rows
    ]

def prune_expired_messages(retention_days: int) -> int:
    """D4 (2.7): the retention decision, enforced. 0 (the default) means indefinite
    retention -- a no-op -- until ZLCG_MESSAGE_RETENTION_DAYS is deliberately set."""
    if retention_days <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    with get_db() as db:
        cur = db.execute("DELETE FROM messages WHERE created_at < %s", (cutoff,))
        return cur.rowcount

async def _deliver_if_still_connected(websocket: WebSocket, user_id: int, payload: dict) -> None:
    """The pubsub handler ws_messages subscribes below. Guards against a second connection
    from the same user having replaced this one in CONNECTIONS (a race the original code
    already handled the same way in ws_messages's own `finally` block) -- delivering to a
    stale handle both the memory and redis bus would otherwise still be subscribed to."""
    if CONNECTIONS.get(user_id) is not websocket:
        return
    # `websocket` cannot be None here (it's a required, non-Optional parameter) -- the assert
    # is for a mypy quirk, not a real runtime possibility: CI's typecheck job runs mypy with
    # neither fastapi nor starlette installed (--ignore-missing-imports, requirements-ci.txt
    # only), so `WebSocket` itself resolves to `Any` there, and mypy 2.3.0 then infers
    # `websocket`'s type as `Any | None` after the `is not` guard above -- confirmed with a
    # minimal repro under that exact environment; the same guard written with a positive `is`
    # into a bool variable, or flipping the comparison's operand order, still trips it, but an
    # assert right here does not.
    assert websocket is not None
    try:
        await websocket.send_json(payload)
    except Exception:
        log.warning("failed to push message to connected recipient", exc_info=True)


@router.websocket("/ws/messages")
async def ws_messages(websocket: WebSocket):
    # AC11, and it goes before the cookie check on purpose: a cross-site handshake must be
    # refused whether or not it carried a valid session, and refusing it first means the
    # rejection path never touches the database. This is the socket that carries message
    # plaintext frames, so it matters even more here than on /ws/quotes.
    if not websocket_origin_allowed(
        websocket.headers.get("origin"), websocket.headers.get("host")
    ):
        await websocket.close(code=WS_FORBIDDEN_ORIGIN)
        return

    # AUTH12: a verified Supabase access token out of the cookie, and its claims, because `exp`
    # bounds how long this socket may stay open. It matters more here than on /ws/quotes: this
    # is the socket that pushes message frames, so a token that has been revoked -- an account
    # suspended by AC6, a password changed -- must stop reaching it, and the only bound a
    # handshake-time check gives is the token's own lifetime.
    resolved = user_and_claims_for_access_token(websocket.cookies.get(config.ACCESS_COOKIE))
    if resolved is None:
        await websocket.close(code=WS_UNAUTHENTICATED)
        return
    user, claims = resolved

    await websocket.accept()
    CONNECTIONS[user["id"]] = websocket

    # O1 step 3: subscribed for exactly this connection's lifetime -- unlike stream.py's one
    # process-lifetime channel, a message's recipient is dynamic (a new user connecting
    # subscribes to a channel nobody else on this worker cares about), so this subscribes on
    # connect and MUST unsubscribe on disconnect, or a long-running process leaks one
    # handler per connection ever made.
    channel = f"messages:{user['id']}"

    async def _deliver(payload: dict) -> None:
        await _deliver_if_still_connected(websocket, user["id"], payload)

    await pubsub.bus().subscribe(channel, _deliver)
    deadline = time.monotonic() + access_token_ttl_sec(claims)
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log.info("closing /ws/messages client -- access token reached exp")
                await websocket.close(code=WS_TOKEN_EXPIRED)
                break
            try:
                # Unlike /ws/quotes this socket has no heartbeat, so the timeout here exists
                # only to wake the loop up at the deadline -- a client that sends nothing for an
                # hour is normal on the messages socket and must not be treated as gone.
                frame = await asyncio.wait_for(websocket.receive_text(), timeout=remaining)
            except asyncio.TimeoutError:
                continue
            # RL8: this socket is push-only from the server's side; nothing the client sends
            # is ever used. --ws-max-size at the uvicorn layer is the real bound -- this is
            # defense in depth only, in case a future ASGI server ever ignores that flag.
            if len(frame.encode("utf-8")) > config.MAX_WS_INBOUND_FRAME_BYTES:
                await websocket.close(code=1009)  # "message too big"
                break
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.bus().unsubscribe(channel, _deliver)
        if CONNECTIONS.get(user["id"]) is websocket:
            del CONNECTIONS[user["id"]]
