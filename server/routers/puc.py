import logging

from fastapi import APIRouter

from server import config, puc_client, puc_store

log = logging.getLogger("zlcg.puc.router")

router = APIRouter()

DISCLAIMER = puc_store.DISCLAIMER


@router.get("/api/puc/states")
def get_puc_states():
    return {"states": puc_client.available_states(), "disclaimer": DISCLAIMER}


@router.get("/api/puc/{state}/search")
def search_puc_dockets(state: str, q: str | None = None):
    if not config.PUC_ENABLED:
        return {"state": state.upper(), "dockets": [], "disclaimer": DISCLAIMER}
    try:
        dockets = puc_client.search_dockets(state, query=q, limit=config.PUC_SYNC_LIMIT)
    except Exception:
        log.exception("PUC search failed for %s", state)
        dockets = []
    return {"state": state.upper(), "dockets": dockets, "disclaimer": DISCLAIMER}


@router.get("/api/puc/{state}/{docket_id}")
def get_puc_docket(state: str, docket_id: str):
    empty: dict = {"state": state.upper(), "docketId": docket_id, "docket": None, "parties": [],
                   "documents": [], "proceduralEvents": [], "disclaimer": DISCLAIMER, "asOf": None}
    if not config.PUC_ENABLED:
        return empty

    try:
        return puc_store.docket_overview(state, docket_id)
    except Exception:
        log.exception("PUC lookup failed for %s/%s", state, docket_id)
        return empty
