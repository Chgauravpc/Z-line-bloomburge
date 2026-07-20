"""FERC regulatory data for one company, for the detail panel.

Reads ferc.db directly rather than going through server/cache.py, and that inversion is
deliberate. Every other surface in this app caches because its source is a remote API that
must not be hit per request. FERC's source is a local SQLite file: an indexed read is tens
of microseconds, while an in-memory dict keyed by ticker would grow without bound (cache.py
has no TTL and no eviction) to save nothing.

The important consequence, stated once here: for FERC, A COLD CACHE IS NOT A COLD SYSTEM.
Restarting the server loses nothing, because the data is on disk. That is the entire point
of adding a persistence layer for this source.

All FERC output is public-domain US Government Work, so this endpoint is public, like
/api/sec and /api/feed.
"""

import logging

from fastapi import APIRouter

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc.router")

router = APIRouter()

# These moved to ferc_store alongside the query they annotate -- they are facts about the
# source, not about routing, and the copilot's FERC tool needs them too. Re-exported here
# because the frontend contract and prior readers refer to them by these names.
DISCLAIMER = ferc_store.DISCLAIMER
FORM1_NOTE = ferc_store.FORM1_NOTE
MAX_ROWS = ferc_store.OVERVIEW_MAX_ROWS


@router.get("/api/ferc/{ticker}")
def get_ferc(ticker: str):
    """FERC entity identity, corporate affiliates, market-based rate authority, generation
    fleet, and Form 1 annual metrics for one ticker.

    Empty collections are a normal outcome, not an error: most of the 515-name universe has
    no FERC nexus at all (FERC regulates activities -- interstate transmission, wholesale
    power sales, gas pipelines -- not companies), so a tech or pharma ticker correctly
    returns nothing. The frontend hides empty blocks.
    """
    t = ticker.upper()
    empty = {
        "ticker": t, "entities": [], "affiliates": [], "authorizations": [],
        "genAssets": [], "form1": [], "totalCapacityMw": None,
        "disclaimer": DISCLAIMER, "form1Note": FORM1_NOTE, "asOf": None,
    }
    if not config.FERC_ENABLED:
        return empty

    try:
        return ferc_store.company_overview(t)
    except Exception:
        # A missing or unmigrated ferc.db must not 500 the detail panel; the SEC and quote
        # sections of the same panel are unaffected.
        log.exception("FERC lookup failed for %s", t)
        return empty
