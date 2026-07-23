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
    insider = sec_client.fetch_insider_form4(t, config.SEC_INSIDER_MAX)
    return {
        "ticker": t,
        "facts": facts,
        "filings": subs.get("filings") or [],
        "keyForms": subs.get("keyForms") or {},
        "meta": subs.get("meta") or {},
        "insider": insider,
        "segments": _memoized("sec:segments", t, sec_client.fetch_segments),
        "exhibit21": _memoized("sec:exhibit21", t, sec_client.fetch_exhibit21),
    }
