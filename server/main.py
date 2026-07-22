import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from yfinance.exceptions import YFRateLimitError

from server import (config, eia_client, embeddings, ferc_client, ferc_project, ferc_store,
                    fred_client, news_client, puc_client, rag_index, rag_store, sec_client,
                    stream_client, yf_client)
from server.cache import cache
from server.db import init_db
from server.eia_store import init_eia_db
from server.ferc_store import init_ferc_db
from server.puc_store import init_puc_db
from server.routers import (auth, copilot, econ, eia, feed, ferc, history, keys, messages,
                            news, puc, sec, stream, universe, world)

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


class _Throttle:
    """Shared cooldown across a sweep's workers.

    Yahoo rate-limits per client, not per request, so once one ticker comes back 429 the
    others are about to as well. Backing off globally -- rather than letting each worker
    discover the limit for itself -- is what stops a sweep burning through the rest of the
    universe into a wall.
    """

    def __init__(self):
        self._until = 0.0

    async def wait(self):
        delay = self._until - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)

    def back_off(self, seconds):
        self._until = max(self._until, time.monotonic() + seconds)


async def _sweep(key, fetch):
    """Fill a per-ticker cache concurrently, publishing partial results as they land.

    These sweeps used to run one ticker at a time and only cache.set() once all 515 had
    returned. At a measured ~1.4s/ticker that is ~12 minutes of the terminal showing N/A
    in every fundamentals column -- and because the write happened at the end, a sweep
    that was merely slow was indistinguishable from one that had failed.

    Three changes: publish the dict up front and fill it in place, so rows populate as
    they arrive; run a bounded pool rather than single file; and treat a rate-limit as
    something to wait out and retry, not as an answer to cache. Reusing the dict across
    sweeps means a refresh never blanks data already on screen, and tickers still missing
    are fetched first, so coverage climbs sweep over sweep instead of stalling wherever
    the last one hit the limit.
    """
    store = cache.get(key)
    if not isinstance(store, dict):
        store = {}
    cache.set(key, store)

    # Gaps first: whatever a previous sweep was throttled out of gets the freshest budget.
    # A rate-limited ticker now raises rather than writing a row, so simply being absent
    # from the store is the signal that it still owes us data.
    missing = [t for t in config.TICKERS if t not in store]
    tickers = missing + [t for t in config.TICKERS if t in store]

    sem = asyncio.Semaphore(config.FETCH_CONCURRENCY)
    throttle = _Throttle()

    async def one(ticker):
        for attempt in range(config.FETCH_MAX_RETRIES):
            async with sem:
                await throttle.wait()
                try:
                    store[ticker] = await asyncio.to_thread(fetch, ticker)
                    return
                except (YFRateLimitError, sec_client.SECRateLimitError):
                    throttle.back_off(config.RATE_LIMIT_COOLDOWN_SEC * (attempt + 1))
                except Exception:
                    log.warning("%s fetch failed for %s", key, ticker)
                    return
        log.warning("%s still rate-limited for %s after %d attempts",
                    key, ticker, config.FETCH_MAX_RETRIES)

    await asyncio.gather(*(one(t) for t in tickers))
    cache.set(key, store)  # bump updated_at now the sweep is complete
    log.info("%s coverage %d/%d tickers", key, len(store), len(config.TICKERS))


async def refresh_fundamentals():
    await _sweep("fundamentals", yf_client.fetch_fundamentals)


async def refresh_earnings():
    await _sweep("earnings", yf_client.fetch_earnings)


async def refresh_sec_facts():
    # As-filed fundamentals from data.sec.gov. Same bounded/throttled sweep as the yfinance
    # loops -- SEC just changes far less often (quarterly), so this runs daily.
    await _sweep("sec:facts", sec_client.fetch_company_facts)


async def refresh_sec_filings():
    await _sweep("sec:filings", sec_client.fetch_recent_filings)


async def refresh_ferc():
    """Sync the FERC bulk datasets, then re-project them into the curated tables.

    Deliberately NOT built on _sweep(). _sweep fans out per ticker over an API that answers
    per-company questions; the FERC API has no filtering at all ("no ability to return a
    filtered subset"), so the unit of work is a whole dataset, and there are ~5 of them
    rather than 515. A serial loop is the right shape and stays far inside the documented
    1,000 requests/hour.

    Everything lands on disk, so a failure mid-cycle leaves the previous data intact and
    the next cycle picks up where this one stopped.
    """
    if not ferc_client.available():
        log.warning("FERC enabled but FERC_API_KEY is unset -- skipping sync")
        return

    resolved = await asyncio.to_thread(ferc_client.sync_catalog)
    if not resolved:
        log.warning("FERC catalog empty -- nothing to sync this cycle")
        return

    for name in ferc_project.V1_DATASETS:
        dataset_id = resolved.get(name)
        if not dataset_id:
            # A dataset named in V1_DATASETS but missing from the catalog means FERC
            # renamed or withdrew it. Loud, because resolution is by name.
            log.warning("FERC dataset %r not present in the catalog -- name may have "
                        "changed; check /data-assets/", name)
            continue
        try:
            await asyncio.to_thread(ferc_client.sync_dataset, name, dataset_id)
        except ferc_client.FERCRateLimitError:
            log.warning("FERC rate limited on %r -- stopping this cycle, will resume next",
                        name)
            return
        except Exception:
            log.exception("FERC sync failed for %r", name)

    await asyncio.to_thread(ferc_project.project_all)

    # One small cache key for a status strip; the detail panel reads SQLite directly.
    with ferc_store.get_ferc_db_readonly() as conn:
        cache.set("ferc:coverage", {
            "entities": conn.execute("SELECT COUNT(*) c FROM ferc_entities").fetchone()["c"],
            "mapped": conn.execute("SELECT COUNT(*) c FROM v_company").fetchone()["c"],
            "asOf": conn.execute(
                "SELECT MAX(last_pulled_at) m FROM datasets").fetchone()["m"],
        })


async def refresh_eia():
    if not eia_client.available():
        log.warning("EIA enabled but EIA_API_KEY is unset -- skipping sync")
        return
    await asyncio.to_thread(eia_client.sync_all)


async def refresh_puc():
    if not puc_client.available():
        log.warning("PUC enabled but no state adapters are configured -- skipping sync")
        return
    await asyncio.to_thread(puc_client.sync_all)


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
    """Per-ticker news is the only source of *tagged* headlines -- routers/news.py tags a
    story from its tickers list, and wire/RSS items always carry an empty one. So while
    this 515-request sweep was still grinding (~12 min sequentially), every headline in
    the terminal showed up untagged.
    """
    fresh: list = []
    if not cache.get("news:ticker"):
        # First fill: publish the list now so tags appear as they land rather than all at
        # the end. Later sweeps keep the previous headlines visible and swap in below.
        cache.set("news:ticker", fresh)

    sem = asyncio.Semaphore(config.FETCH_CONCURRENCY)
    throttle = _Throttle()

    async def one(ticker):
        for attempt in range(config.FETCH_MAX_RETRIES):
            async with sem:
                await throttle.wait()
                try:
                    fresh.extend(await asyncio.to_thread(news_client.fetch_ticker_news, ticker))
                    return
                except YFRateLimitError:
                    throttle.back_off(config.RATE_LIMIT_COOLDOWN_SEC * (attempt + 1))
                except Exception:
                    log.warning("ticker news fetch failed for %s", ticker)
                    return

    await asyncio.gather(*(one(t) for t in config.TICKERS))
    cache.set("news:ticker", fresh)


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

# SEC loops are registered separately in lifespan (only when SEC_ENABLED and the CIK map
# loaded), so a SEC outage or a missing User-Agent can't stall the rest of the terminal.
SEC_TASKS = [
    ("sec_facts", config.SEC_REFRESH_SEC, refresh_sec_facts),
    ("sec_filings", config.SEC_REFRESH_SEC, refresh_sec_filings),
]

# FERC is registered separately too, gated on FERC_ENABLED and a present API key, so a
# missing key leaves the rest of the terminal untouched.
FERC_TASKS = [
    ("ferc", config.FERC_REFRESH_SEC, refresh_ferc),
]

EIA_TASKS = [
    ("eia", config.EIA_REFRESH_SEC, refresh_eia),
]

PUC_TASKS = [
    ("puc", config.PUC_REFRESH_SEC, refresh_puc),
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
    # Separate database, separate init: ferc.db is migrated independently of zlcg.db so a
    # FERC schema problem cannot stop the terminal's auth/messaging from coming up.
    if config.FERC_ENABLED:
        try:
            version = await asyncio.to_thread(init_ferc_db)
            log.info("ferc.db ready at schema version %d", version)
        except Exception:
            log.exception("ferc.db init failed -- FERC features disabled this run")

    if config.EIA_ENABLED:
        try:
            version = await asyncio.to_thread(init_eia_db)
            log.info("eia.db ready at schema version %d", version)
        except Exception:
            log.exception("eia.db init failed -- EIA features disabled this run")

    if config.PUC_ENABLED:
        try:
            version = await asyncio.to_thread(init_puc_db)
            log.info("puc.db ready at schema version %d", version)
            puc_client.init_adapters_from_config()
        except Exception:
            log.exception("puc.db init failed -- State PUC features disabled this run")

    # RAG embedding cache: init the store, then embed the doc corpus off the event loop so a
    # slow first embedding (or a missing key) never delays startup. build_docs is a no-op
    # without an embeddings key, in which case search_docs stays on the keyword fallback.
    if config.EMBEDDINGS_ENABLED:
        try:
            await asyncio.to_thread(rag_store.init_rag_db)
            if embeddings.available():
                asyncio.create_task(asyncio.to_thread(rag_index.build_docs))
                log.info("rag.db ready -- embedding the doc corpus in the background")
            else:
                log.info("rag.db ready -- no embeddings key, search_docs uses keyword search")
        except Exception:
            log.exception("rag.db init failed -- copilot doc search falls back to keyword")

    tasks = [asyncio.create_task(_loop(name, interval, fn)) for name, interval, fn in BACKGROUND_TASKS]
    log.info("started %d background refresh loops", len(tasks))

    if config.STREAM_ENABLED:
        tasks += stream_client.start(config.TICKERS)
        tasks.append(asyncio.create_task(stream.broadcast_loop()))

    if config.SEC_ENABLED:
        # Load the ticker->CIK directory before starting the SEC loops -- every SEC endpoint
        # is keyed by CIK. If it fails (e.g. blank User-Agent -> 403), skip the loops rather
        # than spin them uselessly; the rest of the terminal is unaffected.
        if await asyncio.to_thread(sec_client.load_cik_map):
            tasks += [asyncio.create_task(_loop(name, interval, fn)) for name, interval, fn in SEC_TASKS]
            log.info("started %d SEC refresh loops", len(SEC_TASKS))
        else:
            log.warning("SEC CIK map empty -- SEC refresh loops not started")

    if config.FERC_ENABLED:
        if ferc_client.available():
            tasks += [asyncio.create_task(_loop(name, interval, fn))
                      for name, interval, fn in FERC_TASKS]
            log.info("started %d FERC refresh loops", len(FERC_TASKS))
        else:
            log.warning("FERC_ENABLED but FERC_API_KEY is unset -- FERC loops not started")

    if config.EIA_ENABLED:
        if eia_client.available():
            tasks += [asyncio.create_task(_loop(name, interval, fn))
                      for name, interval, fn in EIA_TASKS]
            log.info("started %d EIA refresh loops", len(EIA_TASKS))
        else:
            log.warning("EIA_ENABLED but EIA_API_KEY is unset -- EIA loops not started")

    if config.PUC_ENABLED:
        if puc_client.available():
            tasks += [asyncio.create_task(_loop(name, interval, fn))
                      for name, interval, fn in PUC_TASKS]
            log.info("started %d PUC refresh loops", len(PUC_TASKS))
        else:
            log.warning("PUC_ENABLED but no state adapters are configured -- PUC loops not started")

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
app.include_router(sec.router)
app.include_router(copilot.router)
app.include_router(ferc.router)
app.include_router(eia.router)
app.include_router(puc.router)

app.mount("/vendor", StaticFiles(directory=BASE_DIR / "static" / "vendor"), name="vendor")


@app.get("/", include_in_schema=False)
def serve_index():
    return FileResponse(BASE_DIR / "index.html")