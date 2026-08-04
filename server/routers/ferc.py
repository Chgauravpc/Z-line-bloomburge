import logging

from fastapi import APIRouter

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc.router")

router = APIRouter()

DISCLAIMER = ferc_store.DISCLAIMER
FORM1_NOTE = ferc_store.FORM1_NOTE
MAX_ROWS = ferc_store.OVERVIEW_MAX_ROWS


@router.get("/api/ferc/{ticker}")
def get_ferc(ticker: str):
    t = ticker.upper()
    empty: dict = {
        "ticker": t, "entities": [], "affiliates": [], "authorizations": [],
        "genAssets": [], "form1": [], "totalCapacityMw": None,
        "disclaimer": DISCLAIMER, "form1Note": FORM1_NOTE, "asOf": None,
    }
    if not config.FERC_ENABLED:
        return empty

    try:
        return ferc_store.company_overview(t)
    except Exception:
        log.exception("FERC lookup failed for %s", t)
        return empty
