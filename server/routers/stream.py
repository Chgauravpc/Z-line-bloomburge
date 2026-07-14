import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from server import config, stream_client

log = logging.getLogger("zlcg.stream.ws")

router = APIRouter()

# Every browser currently watching the feed. Broadcast, not per-user, so a set rather than
# the user_id -> socket dict in routers/messages.py. Same single-process caveat applies:
# a multi-worker deployment would need a pub/sub layer, since this isn't shared across
# processes.
CLIENTS: set[WebSocket] = set()


def _snapshot() -> dict[str, list]:
    return {
        sym: [q["p"], q.get("chg") or 0.0, q.get("vol") or 0]
        for sym, q in stream_client.merged_quotes().items()
        if q.get("p") is not None
    }


@router.get("/api/stream/health")
def stream_health():
    """Is the tick stream actually alive? Public, like the other quote surfaces.

    last_tick_age_sec is null before the first tick and grows out of hours -- the market
    being closed is not a fault, so this reports facts rather than a health verdict.
    """
    return {**stream_client.stats(), "clients": len(CLIENTS)}


@router.websocket("/ws/quotes")
async def ws_quotes(websocket: WebSocket):
    """Live quotes. Deliberately unauthenticated, matching /api/feed and /api/universe,
    which serve the same prices to anyone -- gating this while those stay open would be
    protection in name only. (/ws/messages is authenticated because it carries per-user
    data; this doesn't.)
    """
    await websocket.accept()
    CLIENTS.add(websocket)
    try:
        await websocket.send_json({"type": "snapshot", "d": _snapshot()})
        # The client never sends anything; this just parks until it goes away.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        log.warning("quote socket closed unexpectedly", exc_info=True)
    finally:
        CLIENTS.discard(websocket)


async def broadcast_loop():
    """Coalesce ticks into one frame per interval.

    This batching is load-bearing, not an optimisation: the universe produces ~200+ ticks
    a second during regular hours, and forwarding each one to each client would be
    thousands of frames/sec to no visible benefit. Draining the dirty set on a 250ms tick
    collapses that to 4 frames/sec, which is indistinguishable to the eye.
    """
    interval = config.STREAM_PUSH_MS / 1000.0
    while True:
        await asyncio.sleep(interval)
        if not CLIENTS or not stream_client.DIRTY:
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

        for ws in list(CLIENTS):
            try:
                await ws.send_json(payload)
            except Exception:
                CLIENTS.discard(ws)
