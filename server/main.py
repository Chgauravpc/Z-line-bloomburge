import asyncio
import contextlib
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server import config, fred_client, news_client, stream_client, yf_client
from server.cache import cache
from server.db import init_db
from server.routers import auth, econ, feed, history, keys, messages, news, stream, universe, world

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("zlcg.main")

BASE_DIR = Path(__file__).resolve().parent.parent


async def refresh_quotes():
    # yf.download's own per-request timeout doesn't bound its internal retry/backoff
    # under threads=True, so a rate-limited Yahoo can wedge this well past that -- cap
    # the whole cycle so a bad fetch just gets skipped (stale cache kept) instead of
    # blocking every future refresh forever.
    #
    # The cap has to sit *above* the normal cost of the call it guards. A full sweep of
    # the 515-ticker universe measures 60-70s, so the previous 45s cap fired on every
    # healthy cycle -- the quote cache never populated at all, which is what left the
    # terminal showing N/A. QUOTES_TIMEOUT_SEC still bounds a wedged fetch; it just no
    # longer kills a working one.
    quotes = await asyncio.wait_for(
        asyncio.to_thread(yf_client.fetch_bulk_quotes, config.TICKERS),
        timeout=config.QUOTES_TIMEOUT_SEC,
    )
    if quotes:
        cache.set("quotes", quotes)


async def refresh_fundamentals():
    result = {}
    for t in config.TICKERS:
        result[t] = await asyncio.to_thread(yf_client.fetch_fundamentals, t)
    cache.set("fundamentals", result)


async def refresh_earnings():
    result = {}
    for t in config.TICKERS:
        result[t] = await asyncio.to_thread(yf_client.fetch_earnings, t)
    cache.set("earnings", result)


async def refresh_world():
    symbols = [s for _, s in
               config.WORLD_INDICES + config.WORLD_FX + config.WORLD_COMMODITIES + config.WORLD_CRYPTO]
    quotes = await asyncio.to_thread(yf_client.fetch_world_quotes, symbols)
    if quotes:
        cache.set("world", quotes)


async def refresh_econ():
    try:
        yq = await asyncio.to_thread(yf_client.fetch_yield_quotes, config.YIELD_YF_TICKERS)
        for tenor, val in yq.items():
            cache.set(f"yield:{tenor}", val)
    except Exception:
        log.exception("yield quote refresh failed")

    try:
        vd = await asyncio.to_thread(
            yf_client.fetch_world_quotes, [config.VIX_YF_TICKER, config.DXY_YF_TICKER])
        if config.VIX_YF_TICKER in vd:
            cache.set("vix", vd[config.VIX_YF_TICKER]["v"])
        if config.DXY_YF_TICKER in vd:
            cache.set("dxy", vd[config.DXY_YF_TICKER]["v"])
    except Exception:
        log.exception("vix/dxy refresh failed")

    for tenor, series_id in config.FRED_YIELD_SERIES.items():
        v = await asyncio.to_thread(fred_client.fetch_latest, series_id)
        if v is not None:
            cache.set(f"yield:{tenor}", v)

    for label, (series_id, _suffix, _dec) in config.FRED_MACRO_SERIES.items():
        if series_id == "PCEPI":
            v = await asyncio.to_thread(fred_client.fetch_latest_yoy_pct, series_id)
        else:
            v = await asyncio.to_thread(fred_client.fetch_latest, series_id)
        if v is not None:
            cache.set(f"macro:{label}", v)

    y10, y2 = cache.get("yield:10Y"), cache.get("yield:2Y")
    if y10 is not None and y2 is not None:
        cache.set("macro:2/10 SPREAD", (y10 - y2) * 100)


async def refresh_ticker_news():
    result = []
    for t in config.TICKERS:
        result.extend(await asyncio.to_thread(news_client.fetch_ticker_news, t))
    cache.set("news:ticker", result)


async def refresh_wire_news():
    items = await asyncio.to_thread(news_client.fetch_all_wire, config.WIRE_FEEDS)
    cache.set("news:wire", items)


BACKGROUND_TASKS = [
    ("quotes", config.QUOTES_REFRESH_SEC, refresh_quotes),
    ("fundamentals", config.FUNDAMENTALS_REFRESH_SEC, refresh_fundamentals),
    ("earnings", config.EARNINGS_REFRESH_SEC, refresh_earnings),
    ("world", config.WORLD_REFRESH_SEC, refresh_world),
    ("econ", config.ECON_REFRESH_SEC, refresh_econ),
    ("ticker_news", config.NEWS_REFRESH_SEC, refresh_ticker_news),
    ("wire_news", config.WIRE_REFRESH_SEC, refresh_wire_news),
]


async def _loop(name, interval, fn):
    while True:
        try:
            await fn()
            log.info("refreshed %s", name)
        except Exception:
            log.exception("refresh loop %s failed", name)
        await asyncio.sleep(interval)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    tasks = [asyncio.create_task(_loop(name, interval, fn)) for name, interval, fn in BACKGROUND_TASKS]
    log.info("started %d background refresh loops", len(tasks))

    if config.STREAM_ENABLED:
        tasks += stream_client.start(config.TICKERS)
        tasks.append(asyncio.create_task(stream.broadcast_loop()))

    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="ZLCG Terminal API", lifespan=lifespan)

app.include_router(universe.router)
app.include_router(feed.router)
app.include_router(history.router)
app.include_router(world.router)
app.include_router(econ.router)
app.include_router(news.router)
app.include_router(auth.router)
app.include_router(keys.router)
app.include_router(messages.router)
app.include_router(stream.router)

app.mount("/vendor", StaticFiles(directory=BASE_DIR / "static" / "vendor"), name="vendor")


@app.get("/", include_in_schema=False)
def serve_index():
    return FileResponse(BASE_DIR / "index.html")
