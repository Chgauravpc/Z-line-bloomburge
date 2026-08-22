from fastapi import APIRouter

from server import config, sec_client
from server.cache import cache

router = APIRouter()

_memoized = sec_client.memoized


@router.get("/api/sec/{ticker}")
def get_sec(ticker: str):
    t = ticker.upper()
    facts = (cache.get("sec:facts") or {}).get(t) or {}
    subs = (cache.get("sec:filings") or {}).get(t) or {}
    # One fetch, both tables. Each Form 4 costs an SEC request plus a deliberate pause, so
    # reading Table II separately would double the request count to parse bytes already in hand.
    insider_tables = sec_client.fetch_insider_tables(t, config.SEC_INSIDER_MAX)
    return {
        "ticker": t,
        "facts": facts,
        "filings": subs.get("filings") or [],
        "keyForms": subs.get("keyForms") or {},
        "meta": subs.get("meta") or {},
        "insider": insider_tables["nonDerivative"],
        # Table II: options, RSUs, warrants, convertibles. A SEPARATE list on purpose -- one RSU
        # vesting files both tables for the same event, so concatenating them and summing shares
        # would report twice the insider activity that happened.
        "insiderDerivative": insider_tables["derivative"],
        "segments": _memoized("sec:segments", t, sec_client.fetch_segments),
        "exhibit21": _memoized("sec:exhibit21", t, sec_client.fetch_exhibit21),
    }
