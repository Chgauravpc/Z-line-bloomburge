import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from yfinance.exceptions import YFRateLimitError

from server import (audit, auth, config, eia_client, embeddings, ferc_client, ferc_project,
                    ferc_store, fred_client, news_client, puc_client, ratelimit, rag_index,
                    rag_store, sec_client, spa, stream_client, yf_client)
from server.cache import cache
from server.db import init_db
from server.middleware import SecurityHeadersMiddleware
from server.eia_store import init_eia_db
from server.ferc_store import init_ferc_db
from server.puc_store import init_puc_db
from server.routers import auth as auth_router
from server.routers import (admin, analysis, copilot, econ, eia, feed, ferc, history, keys,
                            messages, model_copilot, news, options, profile, puc, sec, stream,
                            universe, world)

logging.basicConfig(level=logging.INFO)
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
    try:
        await asyncio.wait_for(
            asyncio.to_thread(yf_client.fetch_bulk_quotes, config.TICKERS, store),
            timeout=config.QUOTES_TIMEOUT_SEC,
        )
    finally:
        cache.set("quotes", store)  # bump updated_at even if the sweep timed out mid-fill


class _Throttle:
    def __init__(self):
        self._until = 0.0

    async def wait(self):
        delay = self._until - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)

    def back_off(self, seconds):
        self._until = max(self._until, time.monotonic() + seconds)


async def _sweep(key, fetch):
    store = cache.get(key)
    if not isinstance(store, dict):
        store = {}
    cache.set(key, store)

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
    cache.set(key, store)
    log.info("%s coverage %d/%d tickers", key, len(store), len(config.TICKERS))


# Set after the first full fundamentals sweep. The earnings loop waits on this so the two
# per-ticker yfinance sweeps don't run concurrently at cold start and double the yfinance
# request load into Yahoo's rate limit -- see config.EARNINGS_START_MAX_WAIT_SEC.
fundamentals_ready = asyncio.Event()


async def refresh_fundamentals():
    await _sweep("fundamentals", yf_client.fetch_fundamentals)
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
    log.info("housekeeping: %d expired sessions, %d counters, %d audit events removed",
             swept, counters, events)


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


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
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
    tasks.append(asyncio.create_task(_earnings_loop()))
    log.info("started %d background refresh loops", len(tasks))

    if config.STREAM_ENABLED:
        tasks += stream_client.start(config.TICKERS)
        tasks.append(asyncio.create_task(stream.broadcast_loop()))

    if config.SEC_ENABLED:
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


app = FastAPI(title="ZLCG Terminal API", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SecurityHeadersMiddleware, base_dir=BASE_DIR)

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
# Three routers are deliberately EXCLUDED, and a future reader adding one back in without
# re-reading this comment will break the login page:
#   - auth_router  -- register/login/logout must be reachable anonymously or nobody can ever
#                     log in; /api/auth/me already uses the strict dependency itself.
#   - stream       -- contains a WebSocket. A router-level HTTP dependency that raises
#                     HTTPException during a WS handshake is not a clean 401; handled per-route
#                     inside server/routers/stream.py instead.
#   - messages     -- same reason (/ws/messages); its three HTTP routes already use
#                     Depends(get_current_user) individually.
AUTHENTICATED = [Depends(auth.get_current_user)]

app.include_router(universe.router, dependencies=AUTHENTICATED)
app.include_router(feed.router, dependencies=AUTHENTICATED)
app.include_router(history.router, dependencies=AUTHENTICATED)
app.include_router(world.router, dependencies=AUTHENTICATED)
app.include_router(econ.router, dependencies=AUTHENTICATED)
app.include_router(news.router, dependencies=AUTHENTICATED)
app.include_router(auth_router.router)
# profile and keys already enforce per-endpoint; the router-level dependency is added anyway
# so the enforcement matrix (tests/test_auth_authorization.py) has no exceptions to remember.
app.include_router(profile.router, dependencies=AUTHENTICATED)
app.include_router(keys.router, dependencies=AUTHENTICATED)
app.include_router(messages.router)
app.include_router(stream.router)
app.include_router(sec.router, dependencies=AUTHENTICATED)
app.include_router(copilot.router, dependencies=AUTHENTICATED)
app.include_router(model_copilot.router, dependencies=AUTHENTICATED)
app.include_router(analysis.router, dependencies=AUTHENTICATED)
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
