import asyncio
import logging
import time

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from server import config, pubsub, stream_client
from server.auth import get_current_user, user_and_claims_for_access_token
from server.middleware import access_token_ttl_sec, websocket_origin_allowed
from server.ws_close import (
    WS_FORBIDDEN_ORIGIN,
    WS_TOKEN_EXPIRED,
    WS_TOO_MANY_CLIENTS,
    WS_UNAUTHENTICATED,
)

log = logging.getLogger("zlcg.stream.ws")

router = APIRouter()

CLIENTS: set[WebSocket] = set()

BROADCAST_CHANNEL = "quotes:broadcast"


def _snapshot() -> dict[str, list]:
    return {
        sym: [q["p"], q.get("chg") or 0.0, q.get("vol") or 0]
        for sym, q in stream_client.merged_quotes().items()
        if q.get("p") is not None
    }


@router.get("/api/stream/health")
def stream_health(user=Depends(get_current_user)):
    return {**stream_client.stats(), "clients": len(CLIENTS)}


HEARTBEAT_TIMEOUT_SEC = 40.0


@router.websocket("/ws/quotes")
async def ws_quotes(websocket: WebSocket):
    # AC11, and it goes before the cookie check on purpose: a cross-site handshake must be
    # refused whether or not it carried a valid session, and refusing it first means the
    # rejection path never touches the database.
    if not websocket_origin_allowed(
        websocket.headers.get("origin"), websocket.headers.get("host")
    ):
        await websocket.close(code=WS_FORBIDDEN_ORIGIN)
        return

    # O2. A WebSocket route can't use a router-level HTTP dependency (a raised HTTPException
    # is not a clean way to refuse a handshake), so the cookie check is manual, copied from
    # messages.ws_messages, and done before accept().
    #
    # AUTH12: the cookie now holds a Supabase access token rather than an opaque session token,
    # and this reads the CLAIMS as well as the user -- `exp` is what bounds how long the socket
    # may stay open. See middleware.access_token_ttl_sec.
    resolved = user_and_claims_for_access_token(websocket.cookies.get(config.ACCESS_COOKIE))
    if resolved is None:
        await websocket.close(code=WS_UNAUTHENTICATED)
        return
    _, claims = resolved

    # The other half of O2: delivery fans out to every member of CLIENTS on every tick, so an
    # uncapped set is an amplifier. Capped before accept() and before joining CLIENTS.
    #
    # O1 decision, recorded rather than left to fall out silently (the plan's own words for
    # this): CLIENTS is -- and stays -- per-process, so under `--workers N` or N replicas this
    # cap is enforced PER WORKER, not cluster-wide; total capacity is
    # STREAM_MAX_CLIENTS x worker_count. Chosen over a cluster-wide counter in
    # state_backend's KV store deliberately: a shared counter needs atomic increment on
    # connect and a guaranteed decrement on disconnect INCLUDING a crashed worker, which is a
    # real distributed-counter problem (a crash that skips the decrement leaks capacity
    # forever) for a bound whose entire job is protecting broadcast_loop's own fan-out cost --
    # something a per-process limit already does correctly. Revisit only if a genuine
    # cluster-wide ceiling is needed for a different reason (billing, abuse) than this one.
    if len(CLIENTS) >= config.STREAM_MAX_CLIENTS:
        await websocket.close(code=WS_TOO_MANY_CLIENTS)
        return

    await websocket.accept()
    CLIENTS.add(websocket)
    # AUTH12. The deadline is the token's own exp, so the socket's authority never outlives the
    # credential it was accepted on. The reconnect is invisible to the user: a fresh connection
    # is sent a full snapshot below, so the grid re-seeds rather than blanking.
    deadline = time.monotonic() + access_token_ttl_sec(claims)
    try:
        await websocket.send_json({"type": "snapshot", "d": _snapshot()})
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log.info("closing /ws/quotes client -- access token reached exp")
                await websocket.close(code=WS_TOKEN_EXPIRED)
                break
            try:
                await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=min(HEARTBEAT_TIMEOUT_SEC, remaining),
                )
            except asyncio.TimeoutError:
                # Two reasons to be here now, and they must not be conflated: a client that
                # stopped heartbeating (close normally, it is gone) versus one whose token just
                # expired (close 4402, it needs to refresh and come back).
                if deadline - time.monotonic() <= 0:
                    continue
                log.info("closing /ws/quotes client -- no heartbeat in %ds", HEARTBEAT_TIMEOUT_SEC)
                await websocket.close()
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        log.warning("quote socket closed unexpectedly", exc_info=True)
    finally:
        CLIENTS.discard(websocket)


SEND_TIMEOUT_SEC = 1.0


async def _send_or_drop(ws: WebSocket, payload: dict) -> None:
    try:
        await asyncio.wait_for(ws.send_json(payload), timeout=SEND_TIMEOUT_SEC)
    except Exception:
        CLIENTS.discard(ws)


async def _deliver_to_local_clients(payload: dict) -> None:
    """The pubsub handler (O1 step 3): whichever worker actually observed this tick and
    published it, deliver to whatever sockets THIS worker holds. Under the default memory
    bus (single process), `pubsub.bus().publish()` below calls this synchronously and
    in-process -- identical to what this body did inline before this seam existed.
    """
    if not CLIENTS:
        return
    await asyncio.gather(*(_send_or_drop(ws, payload) for ws in list(CLIENTS)))


async def broadcast_loop():
    # Subscribed once, for this process's lifetime -- one channel, unlike messages.py's
    # per-connection subscribe/unsubscribe (a message's recipient is dynamic; a quote tick's
    # audience is "everyone with a socket open," so there is nothing to subscribe or
    # unsubscribe per-connection here).
    await pubsub.bus().subscribe(BROADCAST_CHANNEL, _deliver_to_local_clients)

    interval = config.STREAM_PUSH_MS / 1000.0
    while True:
        await asyncio.sleep(interval)
        if not stream_client.DIRTY:
            continue

        syms = list(stream_client.DIRTY)
        stream_client.DIRTY.clear()
        live = stream_client.LIVE
        payload = {
            "type": "q",
            "d": {s: [live[s]["p"], live[s].get("chg", 0.0)] for s in syms if s in live},
        }
        if not payload["d"]:
            continue

        # Publish rather than deliver directly: under the default memory bus this reaches
        # exactly the same _deliver_to_local_clients call, synchronously, that used to be
        # inline here. Under STATE_BACKEND=redis, every worker's own subscription --
        # including this one's -- receives it back and delivers to ITS OWN CLIENTS, which is
        # the actual cross-process fan-out O1 exists to provide.
        await pubsub.bus().publish(BROADCAST_CHANNEL, payload)
