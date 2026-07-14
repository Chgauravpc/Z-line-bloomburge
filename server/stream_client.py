"""Yahoo live tick stream, isolated here so callers never touch the yfinance streaming
API directly -- same rule server/yf_client.py sets for the HTTP side.

This is a *supplement* to the polling loop, not a replacement. A tick carries only
price and day-change (measured field set: change, change_percent, exchange, id, price,
price_hint, quote_type, time) -- notably no volume -- and nothing ticks while the market
is closed. So the poll keeps owning volume/prevClose/fundamentals and remains the sole
source out of hours; the stream just overlays a live price on top. merged_quotes() is
where those two sources meet, and it is the only thing readers should call.
"""

import asyncio
import json
import logging
import time

from yfinance.live import AsyncWebSocket

from server import config
from server.cache import cache

log = logging.getLogger("zlcg.stream")

# sym -> {"p": float, "chg": float, "ts": float}. Written only by the shard tasks.
LIVE: dict[str, dict] = {}

# Symbols touched since the last drain. The browser push loop (routers/stream.py) drains
# this to coalesce a burst of ticks into one frame instead of forwarding each one.
DIRTY: set[str] = set()

# shard index -> {"symbols": int, "connected": bool, "ticks": int, "reconnects": int}
SHARDS: dict[int, dict] = {}

_last_tick_ts: float = 0.0


def shards(tickers: list[str], size: int) -> list[list[str]]:
    return [tickers[i:i + size] for i in range(0, len(tickers), size)]


class _ShardSocket(AsyncWebSocket):
    """yfinance's own listen() cannot recover from a dropped connection: its reconnect
    path calls _connect(), which no-ops because self._ws is a *closed* connection object
    rather than None, so it re-iterates a dead socket forever -- and on a clean close it
    spins with no sleep at all. We override the receive loop to surface the disconnect
    instead of swallowing it, and let _run_shard() reconnect with a fresh instance (whose
    _ws really is None, so _connect() works) and real backoff.

    subscribe() is reused as-is, including its 15s re-subscribe heartbeat, which Yahoo
    needs to keep a subscription alive.
    """

    async def stream(self, handler) -> None:
        await self._connect()
        async for raw in self._ws:
            try:
                payload = json.loads(raw).get("message", "")
            except (ValueError, TypeError):
                continue
            handler(self._decode_message(payload))
        # Iteration only ends when the socket closed under us. Our caller treats that as
        # a reconnect, not a shutdown -- a real shutdown cancels the task instead.
        raise ConnectionError("stream closed by peer")


def _on_tick(msg: dict) -> None:
    sym = msg.get("id")
    price = msg.get("price")
    if not sym or price is None:
        return

    global _last_tick_ts
    _last_tick_ts = time.time()

    entry = {"p": round(float(price), 2), "ts": _last_tick_ts}
    chg = msg.get("change_percent")
    if chg is not None:
        entry["chg"] = round(float(chg), 2)
    elif sym in LIVE and "chg" in LIVE[sym]:
        entry["chg"] = LIVE[sym]["chg"]

    LIVE[sym] = entry
    DIRTY.add(sym)


async def _run_shard(idx: int, symbols: list[str]) -> None:
    """One connection, supervised. Yahoo caps a connection at ~100 symbols, hence shards."""
    SHARDS[idx] = {"symbols": len(symbols), "connected": False, "ticks": 0, "reconnects": 0}
    backoff = 1.0

    while True:
        ws = _ShardSocket(verbose=False)
        try:
            await ws.subscribe(symbols)
            SHARDS[idx]["connected"] = True
            backoff = 1.0
            log.info("stream shard %d connected (%d symbols)", idx, len(symbols))

            def handler(msg, _idx=idx):
                _on_tick(msg)
                SHARDS[_idx]["ticks"] += 1

            await ws.stream(handler)
        except asyncio.CancelledError:
            SHARDS[idx]["connected"] = False
            await _safe_close(ws)
            raise
        except Exception as exc:
            # yfinance already logged the cause with a traceback; don't print it twice.
            log.warning("stream shard %d dropped (%s); reconnecting in %.0fs", idx, exc, backoff)
        finally:
            SHARDS[idx]["connected"] = False

        await _safe_close(ws)
        SHARDS[idx]["reconnects"] += 1
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, config.STREAM_RECONNECT_MAX_SEC)


async def _safe_close(ws) -> None:
    try:
        await ws.close()
    except Exception:
        pass


def start(loop_tickers: list[str]) -> list[asyncio.Task]:
    """Spawn one supervised asyncio task per shard. Returns them so lifespan can cancel."""
    groups = shards(loop_tickers, config.STREAM_SHARD_SIZE)
    log.info("starting %d stream shards over %d tickers", len(groups), len(loop_tickers))
    return [asyncio.create_task(_run_shard(i, g)) for i, g in enumerate(groups)]


def merged_quotes() -> dict[str, dict]:
    """Polled quotes with live prices overlaid. The single read path for quote data.

    The stream is *not* merged into the cached dict in place: refresh_quotes does
    cache.set("quotes", ...), replacing the whole dict, so an in-place merge would be
    silently wiped every poll cycle. Overlaying at read time keeps one writer per
    structure and makes the precedence explicit.
    """
    base = cache.get("quotes") or {}
    if not LIVE:
        return base

    out: dict[str, dict] = {}
    for sym, q in base.items():
        live = LIVE.get(sym)
        out[sym] = {**q, **{k: live[k] for k in ("p", "chg") if k in live}} if live else q

    # Symbols the poll never returned (rate-limited, or dropped mid-sweep) but which are
    # streaming: surface them rather than leaving the row empty. Volume is the poll's to
    # give, so it stays 0 until a sweep lands.
    for sym, live in LIVE.items():
        if sym not in out:
            out[sym] = {"p": live["p"], "chg": live.get("chg", 0.0), "prevClose": None, "vol": 0}
    return out


def stats() -> dict:
    connected = sum(1 for s in SHARDS.values() if s["connected"])
    return {
        "enabled": config.STREAM_ENABLED,
        "shards": len(SHARDS),
        "connected": connected,
        "symbols_live": len(LIVE),
        "symbols_total": len(config.TICKERS),
        "ticks": sum(s["ticks"] for s in SHARDS.values()),
        "reconnects": sum(s["reconnects"] for s in SHARDS.values()),
        "last_tick_age_sec": round(time.time() - _last_tick_ts, 1) if _last_tick_ts else None,
    }
