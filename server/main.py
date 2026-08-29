import asyncio
import concurrent.futures
import contextlib
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from yfinance.exceptions import YFRateLimitError

from server import (audit, auth, config, eia_client, embeddings, ferc_client, ferc_project,
                    ferc_store, fred_client, metrics, news_client, puc_client, pubsub,
                    ratelimit, rag_index, rag_store, sec_client, spa, stream_client, yf_client)
from server.cache import cache
from server.db import init_db
from server.logging_config import RequestIDMiddleware, configure_logging
from server.middleware import (
    BodySizeLimitMiddleware,
    CrossOriginWriteGuard,
    SecurityHeadersMiddleware,
)
from server.eia_store import init_eia_db
from server.ferc_store import init_ferc_db
from server.puc_store import init_puc_db
from server.routers import auth as auth_router
from server.routers import (account, admin, analysis, copilot, demo_orders, econ, eia, errors,
                            ferc, health, history, keys, market_state, messages, model_copilot,
                            news, options, positions, profile, puc, sec, stream, universe,
                            watchlist, world)
from server.routers import compliance as compliance_router
from server.routers import filing_diff as filing_diff_router

configure_logging()
log = logging.getLogger("zlcg.main")

BASE_DIR = Path(__file__).resolve().parent.parent


async def refresh_quotes():
    # Publish the dict readers see up front, then let fetch_bulk_quotes fill it in place, one
    # batch at a time. Reusing the existing dict means a cold start populates the grid
    # progressively (batch by batch) rather than staying empty until the whole sweep ends,
    # and a sweep cancelled at QUOTES_TIMEOUT_SEC keeps whatever batches already landed.
    store = cache.get("quotes")
    if not isinstance(store, dict):
        store = {}
    cache.set("quotes", store)
    start = time.monotonic()
    try:
        await asyncio.wait_for(
            asyncio.to_thread(yf_client.fetch_bulk_quotes, config.TICKERS, store),
            timeout=config.QUOTES_TIMEOUT_SEC,
        )
    finally:
        cache.set("quotes", store)  # bump updated_at even if the sweep timed out mid-fill
        # O3/OBS4/O9. Nothing measured sweep duration in production before this -- O9's
        # re-measurement against QUOTES_TIMEOUT_SEC otherwise depends entirely on reading
        # RUNBOOK.md's one-off manual measurement rather than what's actually happening now.
        metrics.SWEEP_DURATIONS_SEC["quotes"] = time.monotonic() - start


class _Throttle:
    def __init__(self):
        self._until = 0.0

    async def wait(self):
        delay = self._until - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)

    def back_off(self, seconds):
        self._until = max(self._until, time.monotonic() + seconds)


async def _sweep(key, fetch, is_covered=lambda v: True):
    """`is_covered` decides what the coverage log counts as real data, not just a cache hit.

    Defaults to "present in the cache" -- today's behavior -- because a blanket "does this dict
    have any non-null field" rule is wrong for every sweep: fetch_earnings's own failure sentinel
    (`{"eps": None, "epsE": None, "eDate": None, "eDatePast": False}`) carries a bool that is
    never None, so a generic rule would call every earnings failure "covered". Pass a real
    predicate only for a sweep whose value shape you know, the way refresh_fundamentals does.
    """
    store = cache.get(key)
    if not isinstance(store, dict):
        store = {}
    cache.set(key, store)

    missing = [t for t in config.TICKERS if t not in store]
    tickers = missing + [t for t in config.TICKERS if t in store]

    sem = asyncio.Semaphore(config.FETCH_CONCURRENCY)
    throttle = _Throttle()
    start = time.monotonic()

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
                    # exc_info here, not at each fetch()'s own call site: this is the one place
                    # every sweep's failures pass through, so logging the traceback here once
                    # covers all of them without any fetch() needing to log its own.
                    log.warning("%s fetch failed for %s", key, ticker, exc_info=True)
                    return
        log.warning("%s still rate-limited for %s after %d attempts",
                    key, ticker, config.FETCH_MAX_RETRIES)

    await asyncio.gather(*(one(t) for t in tickers))
    cache.set(key, store)
    metrics.SWEEP_DURATIONS_SEC[key] = time.monotonic() - start
    covered = sum(1 for v in store.values() if is_covered(v))
    log.info("%s coverage %d/%d tickers", key, covered, len(config.TICKERS))


# Set after the first full fundamentals sweep. The earnings loop waits on this so the two
# per-ticker yfinance sweeps don't run concurrently at cold start and double the yfinance
# request load into Yahoo's rate limit -- see config.EARNINGS_START_MAX_WAIT_SEC.
fundamentals_ready = asyncio.Event()


# A dict of all-None values (get_info() succeeded but had nothing useful to say -- distinct
# from the raise-on-failure path above) must not read as covered either.
_FUNDAMENTALS_FIELDS = ("mc", "pe", "div", "hi52", "lo52", "beta")


async def refresh_fundamentals():
    await _sweep("fundamentals", yf_client.fetch_fundamentals,
                 is_covered=lambda v: any(v.get(k) is not None for k in _FUNDAMENTALS_FIELDS))
    fundamentals_ready.set()


async def refresh_earnings():
    await _sweep("earnings", yf_client.fetch_earnings)


async def refresh_sec_facts():
    await _sweep("sec:facts", sec_client.fetch_company_facts)


async def refresh_sec_filings():
    await _sweep("sec:filings", sec_client.fetch_recent_filings)


async def refresh_ferc():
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
    fresh: list = []
    if not cache.get("news:ticker"):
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


async def refresh_housekeeping():
    """Bounds three tables that would otherwise only grow: expired sessions, rate-limit /
    LLM-budget counters, and the audit trail. Also run once at startup (see lifespan),
    so a restart cleans up rather than waiting a full HOUSEKEEPING_REFRESH_SEC."""
    swept = await asyncio.to_thread(auth.sweep_expired_sessions)
    counters = await asyncio.to_thread(ratelimit.prune, config.USAGE_COUNTER_RETENTION_SEC)
    events = await asyncio.to_thread(audit.prune, config.AUTH_EVENT_RETENTION_DAYS)
    expired_messages = await asyncio.to_thread(messages.prune_expired_messages, config.MESSAGE_RETENTION_DAYS)
    log.info("housekeeping: %d expired sessions, %d counters, %d audit events, "
             "%d expired messages removed", swept, counters, events, expired_messages)

    rotated = await asyncio.to_thread(audit.check_for_rotations, config.TRACKED_SECRETS)
    if rotated:
        log.info("housekeeping: detected rotation for %s", rotated)

    stale_secrets = await asyncio.to_thread(audit.stale_secrets, config.TRACKED_SECRETS, config.SECRET_ROTATION_MAX_AGE_DAYS)
    if stale_secrets:
        log.warning("housekeeping: secrets overdue for rotation (or never recorded): %s",
                    stale_secrets)



# O3/OBS7. `_loop` (below) swallows per-cycle exceptions, so almost nothing today surfaces an
# upstream failure as a status -- the app boots and can serve an empty/stale grid forever with
# no signal anything is wrong. This is the alerting half of O9's yfinance-throttle measurement:
# O9 measures the failure under load, this is what would have caught it happening in
# production. Deliberately NOT part of /api/readyz (server/routers/health.py already explains
# why staleness must not gate readiness) -- a log line an uptime check (OBS6) or a log-based
# alert can act on, not a probe that would convert a slow upstream into a restart loop.
#
# Each threshold is a refresh interval plus real headroom, not a guess: two full cycles for the
# sweeps that retry per-ticker (a single missed cycle is normal jitter, not an outage), and the
# refresh interval times ten for the cheap single-shot fetches (world/news), which is generous
# enough that only a genuinely stalled loop -- not one slow poll -- trips it.
STALENESS_THRESHOLDS_SEC = {
    "quotes": (config.QUOTES_REFRESH_SEC + config.QUOTES_TIMEOUT_SEC) * 2,
    "fundamentals": config.FUNDAMENTALS_REFRESH_SEC * 2,
    "earnings": config.EARNINGS_REFRESH_SEC * 2,
    "world": config.WORLD_REFRESH_SEC * 10,
    "news:ticker": config.NEWS_REFRESH_SEC * 3,
    "news:wire": config.WIRE_REFRESH_SEC * 3,
}


async def check_data_staleness():
    for key, threshold in STALENESS_THRESHOLDS_SEC.items():
        age = cache.age_seconds(key)
        if age is not None and age > threshold:
            log.warning("stale data: %r is %.0fs old (threshold %.0fs) -- its refresh loop "
                        "may be failing every cycle", key, age, threshold)


BACKGROUND_TASKS = [
    ("quotes", config.QUOTES_REFRESH_SEC, refresh_quotes),
    ("fundamentals", config.FUNDAMENTALS_REFRESH_SEC, refresh_fundamentals),
    # earnings is started separately (see _earnings_loop) so it can wait for the first
    # fundamentals pass before contending for the shared yfinance lock.
    ("world", config.WORLD_REFRESH_SEC, refresh_world),
    ("econ", config.ECON_REFRESH_SEC, refresh_econ),
    ("ticker_news", config.NEWS_REFRESH_SEC, refresh_ticker_news),
    ("wire_news", config.WIRE_REFRESH_SEC, refresh_wire_news),
    ("housekeeping", config.HOUSEKEEPING_REFRESH_SEC, refresh_housekeeping),
    ("staleness_check", config.STALENESS_CHECK_REFRESH_SEC, check_data_staleness),
]

SEC_TASKS = [
    ("sec_facts", config.SEC_REFRESH_SEC, refresh_sec_facts),
    ("sec_filings", config.SEC_REFRESH_SEC, refresh_sec_filings),
]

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


async def _earnings_loop():
    # Hold earnings back until fundamentals has filled once (or a hard cap elapses), so the
    # two per-ticker yfinance sweeps don't run at the same time and double the concurrent
    # request load into Yahoo's rate limit. See config.EARNINGS_START_MAX_WAIT_SEC.
    try:
        await asyncio.wait_for(fundamentals_ready.wait(), config.EARNINGS_START_MAX_WAIT_SEC)
        log.info("earnings loop starting -- fundamentals first pass complete")
    except asyncio.TimeoutError:
        log.info("earnings loop starting -- fundamentals not done after %ds cap",
                 config.EARNINGS_START_MAX_WAIT_SEC)
    await _loop("earnings", config.EARNINGS_REFRESH_SEC, refresh_earnings)


class _DaemonThreadPoolExecutor(concurrent.futures.ThreadPoolExecutor):
    """Same as ThreadPoolExecutor, except every worker thread is a daemon. See lifespan()'s
    own comment for why this exists -- there is no public daemon= kwarg on the stdlib class.

    `Thread.daemon` can only be set BEFORE `.start()` -- setting it after raises
    `RuntimeError: cannot set daemon status of active thread` (found the hard way: the first
    version of this override called super()._adjust_thread_count() first and flipped the flag
    afterward, which crashed the very first asyncio.to_thread() call at container startup,
    since CPython's own _adjust_thread_count() already calls `.start()` before returning).
    Fixed by temporarily making every `threading.Thread(...)` constructed during that one call
    default to `daemon=True`, so the flag is set at construction time like it has to be.

    The `Any`-typed indirection below is deliberate, not a workaround for a real mypy finding:
    reassigning `threading.Thread` itself is exactly what this needs to do, and there is no
    type that honestly describes "the stdlib Thread class, temporarily", so this opts out of
    static checking for that one dynamic operation rather than silencing a real error with
    `# type: ignore` (none of which exist elsewhere in server/)."""

    def _adjust_thread_count(self) -> None:
        import threading

        threading_module: Any = threading
        real_thread = threading_module.Thread

        def _daemon_thread(*args, **kwargs):
            kwargs.setdefault("daemon", True)
            return real_thread(*args, **kwargs)

        threading_module.Thread = _daemon_thread
        try:
            super()._adjust_thread_count()
        finally:
            threading_module.Thread = real_thread


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # Found by actually running the built container and sending it a real SIGTERM (`docker
    # stop`), not by inspection: every background loop below uses asyncio.to_thread() for its
    # blocking yfinance/SEC/FERC/EIA/PUC calls, which dispatches to the event loop's DEFAULT
    # executor. That executor's worker threads are non-daemon by design, so Python's own
    # interpreter-exit sequence (concurrent.futures.thread's atexit hook) blocks full process
    # exit until every in-flight blocking call finishes -- observed taking 15s+ after uvicorn's
    # own "Finished server process" log line, for a sweep that can legitimately run up to
    # QUOTES_TIMEOUT_SEC=420s. Every orchestrator's SIGTERM grace period (Docker's default is
    # 10s; this repo's own HEALTHCHECK-adjacent stop timeout would need to be much larger
    # otherwise) is nowhere near that, so the container was being SIGKILLed instead of exiting
    # cleanly on every real restart. A daemon thread is killed outright at process exit rather
    # than joined -- the right trade-off here, since every one of these calls already degrades
    # gracefully on its own next cycle (_loop's own try/except+retry) if interrupted; losing one
    # in-flight fetch to a restart is not a correctness problem the way it would be for a
    # database write (those go through server.db.get_db's commit/rollback, not this executor).
    asyncio.get_running_loop().set_default_executor(_DaemonThreadPoolExecutor())

    # Logged, not raised: a wrong CORS/cookie pairing breaks BROWSER logins while every other
    # route -- health checks, scripts, the terminal served same-origin -- keeps working, so
    # refusing to boot would be a worse failure than the one being reported. The point is that
    # the operator reads it here instead of debugging "the session does not stick" later.
    for problem in config.validate_cors_config():
        log.error("CORS configuration: %s", problem)

    init_db()
    await refresh_housekeeping()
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

    tasks: list[asyncio.Task] = []
    rag_task: asyncio.Task | None = None

    if config.EMBEDDINGS_ENABLED:
        try:
            await asyncio.to_thread(rag_store.init_rag_db)
            if embeddings.available():
                # PLAT8. This task's return value used to be discarded, so it was never in
                # `tasks` and shutdown never cancelled/awaited it -- it escaped cleanup
                # entirely and was left to garbage collection mid-run. Tracked separately
                # (not just appended to `tasks`) because it needs different shutdown handling
                # from every other loop below: `asyncio.to_thread` cannot be interrupted mid-
                # thread, so cancelling it wouldn't stop the thread, only stop *waiting* on
                # it -- see the shutdown block.
                rag_task = asyncio.create_task(asyncio.to_thread(rag_index.build_docs))
                log.info("rag.db ready -- embedding the doc corpus in the background")
            else:
                log.info("rag.db ready -- no embeddings key, search_docs uses keyword search")
        except Exception:
            log.exception("rag.db init failed -- copilot doc search falls back to keyword")

    tasks += [asyncio.create_task(_loop(name, interval, fn)) for name, interval, fn in BACKGROUND_TASKS]
    tasks.append(asyncio.create_task(_earnings_loop()))
    log.info("started %d background refresh loops", len(tasks))

    if config.STREAM_ENABLED:
        tasks += stream_client.start(config.TICKERS)
        tasks.append(asyncio.create_task(stream.broadcast_loop()))

    if config.SEC_ENABLED:
        if sec_client.available():
            # B4. `load_cik_map` degrades gracefully on its own (returns 0 and logs a warning)
            # -- but `_get` RAISES SECRateLimitError on an HTTP 429, which `load_cik_map` does
            # not catch, so a 429 during boot used to propagate out of `lifespan` and abort
            # startup entirely. Under any auto-restart policy that's actively dangerous: startup
            # aborts -> the platform restarts the container -> it fetches SEC again -> the rate
            # limit gets deeper. Wrapped the same way the FERC/EIA/PUC/RAG inits above already
            # are, so a bad response degrades the SEC overlay instead of blocking every other
            # feature from starting.
            try:
                cik_map_loaded = await asyncio.to_thread(sec_client.load_cik_map)
            except Exception:
                log.exception("SEC CIK map fetch failed -- SEC refresh loops not started this run")
                cik_map_loaded = False
            if cik_map_loaded:
                tasks += [asyncio.create_task(_loop(name, interval, fn)) for name, interval, fn in SEC_TASKS]
                log.info("started %d SEC refresh loops", len(SEC_TASKS))
            else:
                log.warning("SEC CIK map empty -- SEC refresh loops not started")
        else:
            log.warning("SEC_ENABLED but ZLCG_SEC_USER_AGENT is unset -- SEC loops not started")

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

    # PLAT8. The RAG build task can't be cancelled out from under its worker thread, so it is
    # deliberately excluded from the cancel loop above: cancelling it would only stop *waiting*
    # on the future, not the thread itself, which would keep running detached and unobserved.
    # Give it a bounded grace period to finish on its own, then abandon it -- this is a shutdown
    # drain, not a request-latency guarantee, so the timeout is a grace period, not a promise.
    if rag_task is not None and not rag_task.done():
        try:
            await asyncio.wait_for(asyncio.shield(rag_task), timeout=config.RAG_SHUTDOWN_GRACE_SEC)
        except asyncio.TimeoutError:
            log.warning("rag doc-embedding task still running after %ds shutdown grace period "
                        "-- abandoning it", config.RAG_SHUTDOWN_GRACE_SEC)
        except Exception:
            log.exception("rag doc-embedding task raised during shutdown")

    # O3/PLAT8. In-flight WebSockets are otherwise only ever discarded from their registries,
    # never told anything -- a connected client learns about a deploy only when its TCP
    # connection eventually drops (up to stream.HEARTBEAT_TIMEOUT_SEC later). A close frame
    # here means it fails over immediately instead of sitting on a socket to a process that
    # is already gone.
    for ws in list(stream.CLIENTS):
        with contextlib.suppress(Exception):
            await ws.close(code=1012)  # 1012 Service Restart
    for ws in list(messages.CONNECTIONS.values()):
        with contextlib.suppress(Exception):
            await ws.close(code=1012)

    # O1. Under STATE_BACKEND=redis, stream.broadcast_loop and every ws_messages connection
    # subscribed through pubsub.bus(), which (for _RedisBus) means a background listen task
    # and open Redis connections -- nothing above touches those. Under the default memory
    # bus this is a no-op (_MemoryBus.shutdown() does nothing, by design).
    await pubsub.bus().shutdown()


app = FastAPI(title="ZLCG Terminal API", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
# O3. Added first, so it wraps every other middleware (including SecurityHeadersMiddleware)
# and every route -- a log line from anywhere in a request's call stack can carry the same
# request id, and it's the header's value regardless of what runs after it.
app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware, base_dir=BASE_DIR)
# AUTH12. Outside SecurityHeadersMiddleware so a refused cross-origin write costs nothing but the
# comparison, and inside BodySizeLimitMiddleware so an oversized body is still rejected first.
# This is the HTTP counterpart of AC11's WebSocket Origin check, and it exists because AUTH12's
# cookies are an ambient credential -- see the class docstring for why SameSite=Lax alone was not
# left to carry it.
app.add_middleware(CrossOriginWriteGuard)

# Only mounted when a cross-origin frontend is actually configured. Registering CORSMiddleware
# unconditionally would answer every OPTIONS and add Vary: Origin to every response for the
# single-origin deployment that has no use for either -- so the supported shape stays exactly
# as it was, with no CORS layer in the stack at all.
#
# `allow_credentials=True` with an explicit origin list, never "*": every call from this
# frontend carries the AUTH12 cookies, and the Fetch spec rejects a wildcard on a credentialed
# request. config.validate_cors_config() refuses the combinations that cannot work. This is
# independent of AC11/AUTH12's ZLCG_WS_ALLOWED_ORIGINS-based CrossOriginWriteGuard and websocket
# origin check -- CORS headers let the browser read a cross-origin response at all; the other
# two decide whether the request is trusted with a write or a socket. All three must name the
# same frontend origin for a cross-origin deployment to work end to end. Registered AFTER
# CrossOriginWriteGuard so it wraps around a refused write too -- otherwise the browser could
# not even read the 403 body, since a cross-origin fetch response with no CORS headers reads as
# an opaque network error regardless of status code.
if config.cors_origins():
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type"],
    )
# D7/RL7 layer 1. Registered last -- Starlette wraps user middleware in reverse
# registration order, so the most recently added one is the outermost and sees a request
# before any other middleware or route code does. That's what lets this reject an oversized
# body with 413 before RequestIDMiddleware/SecurityHeadersMiddleware or any route runs.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=config.MAX_REQUEST_BODY_BYTES)

# O3/OBS5. Before this, an unhandled exception was logged wherever uvicorn's OWN default
# logging happened to send it (a separate config from ours, and dependent on how uvicorn was
# invoked) rather than through this app's structured JSON logger -- so it might never carry a
# request id, and might not appear in the same place every other log line does. A bare
# `Exception` handler here does not shadow the more specific handlers FastAPI/Starlette already
# register for HTTPException et al.: exception-handler lookup picks the closest match in the
# exception's MRO, and HTTPException is more specific than Exception, so 401/403/404/422
# responses are unaffected -- this only ever fires for a genuinely unhandled error.
@app.exception_handler(Exception)
async def _log_unhandled_exception(request, exc):
    log.exception("unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "internal server error"})

# A11. Off by default -- FastAPI's defaults were publicly reachable, and a flag that
# defaults on leaves production insecure until somebody remembers. When on, the schema and
# the Swagger UI sit behind require_admin: the schema is a map of the attack surface and a
# signed-in non-admin has no reason to hold one. Registered before spa.mount(), since the
# SPA catch-all claims whatever is left -- spa.RESERVED still lists docs/redoc/openapi.json
# so a disabled docs surface is a clean 404 rather than the HTML shell with a 200.
if config.DOCS_ENABLED:
    from fastapi.openapi.docs import get_swagger_ui_html

    from server.auth import require_admin

    @app.get("/openapi.json", include_in_schema=False)
    def openapi_json(user=Depends(require_admin)):
        return app.openapi()

    @app.get("/docs", include_in_schema=False)
    def swagger_ui(user=Depends(require_admin)):
        return get_swagger_ui_html(openapi_url="/openapi.json", title="ZLCG Terminal API")

# A1. Applied at the router rather than per-endpoint, because a per-endpoint decorator is a
# thing somebody forgets on the next endpoint they add. The frontend has always gated the
# whole terminal behind login (zentinel-ai/src/routes/__root.tsx wraps the shell in
# <LoginGate>), so this changes nothing for a real user -- it stops a direct API caller from
# reading the terminal without an account, which was possible on every router below.
#
# Five routers are deliberately EXCLUDED, and a future reader adding one back in without
# re-reading this comment will break the login page (or a load balancer's health check):
#   - auth_router  -- register/login/logout must be reachable anonymously or nobody can ever
#                     log in; /api/auth/me already uses the strict dependency itself.
#   - stream       -- contains a WebSocket. A router-level HTTP dependency that raises
#                     HTTPException during a WS handshake is not a clean 401; handled per-route
#                     inside server/routers/stream.py instead.
#   - messages     -- same reason (/ws/messages); its three HTTP routes already use
#                     Depends(get_current_user) individually.
#   - health       -- /api/healthz and /api/readyz (O3). A load balancer's probe can't hold a
#                     session cookie; both are also `include_in_schema=False` so they don't
#                     need an entry in tests/test_auth_authorization.py's route table.
#   - errors       -- /api/errors/frontend (O3). A crash can happen on the login page itself,
#                     before any cookie exists; it uses get_current_user_optional per-route
#                     instead, the same as profile/keys's per-endpoint pattern.
AUTHENTICATED = [Depends(auth.get_current_user)]

app.include_router(universe.router, dependencies=AUTHENTICATED)
app.include_router(history.router, dependencies=AUTHENTICATED)
app.include_router(world.router, dependencies=AUTHENTICATED)
app.include_router(econ.router, dependencies=AUTHENTICATED)
app.include_router(market_state.router, dependencies=AUTHENTICATED)
app.include_router(news.router, dependencies=AUTHENTICATED)
app.include_router(auth_router.router)
app.include_router(health.router)
app.include_router(errors.router)
# profile and keys already enforce per-endpoint; the router-level dependency is added anyway
# so the enforcement matrix (tests/test_auth_authorization.py) has no exceptions to remember.
app.include_router(account.router, dependencies=AUTHENTICATED)
app.include_router(profile.router, dependencies=AUTHENTICATED)
app.include_router(watchlist.router, dependencies=AUTHENTICATED)
app.include_router(positions.router, dependencies=AUTHENTICATED)
app.include_router(demo_orders.router, dependencies=AUTHENTICATED)
app.include_router(keys.router, dependencies=AUTHENTICATED)
app.include_router(messages.router)
app.include_router(stream.router)
app.include_router(sec.router, dependencies=AUTHENTICATED)
app.include_router(copilot.router, dependencies=AUTHENTICATED)
app.include_router(model_copilot.router, dependencies=AUTHENTICATED)
app.include_router(analysis.router, dependencies=AUTHENTICATED)
app.include_router(filing_diff_router.router, dependencies=AUTHENTICATED)
app.include_router(compliance_router.router, dependencies=AUTHENTICATED)
app.include_router(ferc.router, dependencies=AUTHENTICATED)
app.include_router(eia.router, dependencies=AUTHENTICATED)
app.include_router(puc.router, dependencies=AUTHENTICATED)
app.include_router(options.router, dependencies=AUTHENTICATED)
# require_admin (inside admin.py) is what actually restricts this to admins; the router
# dependency here is only for the enforcement matrix's benefit, same as profile/keys above.
app.include_router(admin.router, dependencies=AUTHENTICATED)

app.mount("/vendor", StaticFiles(directory=BASE_DIR / "static" / "vendor"), name="vendor")


# Last, deliberately: the catch-all inside claims every path the routers above did not.
if not spa.mount(app, BASE_DIR):
    log.info("no built frontend at %s -- serving the API only; run `npm run build` "
             "in zentinel-ai/, or `npm run dev` there for the dev server",
             config.SPA_CLIENT_DIR)

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "zlcg-api", "status": "ok",
                "frontend": "not built -- run `npm run build` in zentinel-ai/ to "
                            f"serve it from here at {config.SPA_CLIENT_DIR}, or "
                            "`npm run dev` for the Vite dev server on :8080"}
