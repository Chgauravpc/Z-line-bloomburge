import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from server import config, stream_client

log = logging.getLogger("zlcg.stream.ws")

router = APIRouter()

CLIENTS: set[WebSocket] = set()


def _snapshot() -> dict[str, list]:
    return {
        sym: [q["p"], q.get("chg") or 0.0, q.get("vol") or 0]
        for sym, q in stream_client.merged_quotes().items()
        if q.get("p") is not None
    }


@router.get("/api/stream/health")
def stream_health():
    return {**stream_client.stats(), "clients": len(CLIENTS)}


HEARTBEAT_TIMEOUT_SEC = 40.0


@router.websocket("/ws/quotes")
async def ws_quotes(websocket: WebSocket):
    await websocket.accept()
    CLIENTS.add(websocket)
    try:
        await websocket.send_json({"type": "snapshot", "d": _snapshot()})
        while True:
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=HEARTBEAT_TIMEOUT_SEC)
            except asyncio.TimeoutError:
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


async def broadcast_loop():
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

        await asyncio.gather(*(_send_or_drop(ws, payload) for ws in list(CLIENTS)))
