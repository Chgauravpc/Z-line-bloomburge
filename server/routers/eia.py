import logging

from fastapi import APIRouter

from server import config, eia_store

log = logging.getLogger("zlcg.eia.router")

router = APIRouter()

DISCLAIMER = eia_store.DISCLAIMER
MAX_ROWS = eia_store.OVERVIEW_MAX_ROWS


@router.get("/api/eia/state/{state}")
def get_eia_state(state: str):
    empty: dict = {"state": state.upper(), "facts": [], "entities": [],
                   "disclaimer": DISCLAIMER, "asOf": None}
    if not config.EIA_ENABLED:
        return empty

    try:
        return eia_store.state_overview(state)
    except Exception:
        log.exception("EIA lookup failed for %s", state)
        return empty
