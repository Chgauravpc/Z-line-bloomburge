import logging
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from server import audit, config, ratelimit
from server.auth import SESSION_COOKIE, get_current_user, user_for_token
from server.db import get_db

log = logging.getLogger("zlcg.messages")

router = APIRouter()

CONNECTIONS: dict = {}


class SendRequest(BaseModel):
    recipientUsername: str
    msgType: int
    ciphertext: str


class MessageOut(BaseModel):
    id: int
    senderUsername: str
    recipientUsername: str
    msgType: int
    ciphertext: str
    createdAt: str


@router.get("/api/users", response_model=List[str])
def list_users(user=Depends(get_current_user)):
    with get_db() as db:
        rows = db.execute(
            "SELECT username FROM users WHERE id != ? ORDER BY username", (user["id"],)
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
            "SELECT id FROM users WHERE username = ?", (body.recipientUsername,)
        ).fetchone()
        if recipient is None:
            raise HTTPException(404, "no such user")
        now = datetime.now(timezone.utc).isoformat()
        cur = db.execute(
            """INSERT INTO messages (sender_id, recipient_id, msg_type, ciphertext, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (user["id"], recipient["id"], body.msgType, body.ciphertext, now),
        )
        msg_id = cur.lastrowid

    # Sender, recipient and message id -- NEVER the ciphertext. The server cannot read it,
    # and an audit log is not the place to start keeping a copy.
    audit.record("message_sent", user_id=user["id"], username=user["username"],
                 detail=f"to={recipient['id']} id={msg_id}")

    out = MessageOut(
        id=msg_id, senderUsername=user["username"], recipientUsername=body.recipientUsername,
        msgType=body.msgType, ciphertext=body.ciphertext, createdAt=now,
    )

    ws = CONNECTIONS.get(recipient["id"])
    if ws is not None:
        try:
            await ws.send_json({"type": "message", **out.model_dump()})
        except Exception:
            log.warning("failed to push message to connected recipient", exc_info=True)

    return out


@router.get("/api/messages/history/{username}", response_model=List[MessageOut])
def message_history(username: str, user=Depends(get_current_user)):
    with get_db() as db:
        peer = db.execute("SELECT id, username FROM users WHERE username = ?", (username,)).fetchone()
        if peer is None:
            raise HTTPException(404, "no such user")
        rows = db.execute(
            """SELECT messages.*, s.username AS sender_username, r.username AS recipient_username
               FROM messages
               JOIN users s ON s.id = messages.sender_id
               JOIN users r ON r.id = messages.recipient_id
               WHERE (messages.sender_id = ? AND messages.recipient_id = ?)
                  OR (messages.sender_id = ? AND messages.recipient_id = ?)
               ORDER BY messages.created_at ASC""",
            (user["id"], peer["id"], peer["id"], user["id"]),
        ).fetchall()
        db.execute(
            "UPDATE messages SET delivered = 1 WHERE recipient_id = ? AND sender_id = ?",
            (user["id"], peer["id"]),
        )

    return [
        MessageOut(
            id=r["id"], senderUsername=r["sender_username"], recipientUsername=r["recipient_username"],
            msgType=r["msg_type"], ciphertext=r["ciphertext"], createdAt=r["created_at"],
        )
        for r in rows
    ]


@router.websocket("/ws/messages")
async def ws_messages(websocket: WebSocket):
    token = websocket.cookies.get(SESSION_COOKIE)
    user = user_for_token(token)
    if user is None:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    CONNECTIONS[user["id"]] = websocket
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if CONNECTIONS.get(user["id"]) is websocket:
            del CONNECTIONS[user["id"]]
