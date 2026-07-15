from fastapi import APIRouter

from server import config, sec_client
from server.cache import cache

router = APIRouter()


@router.get("/api/sec/{ticker}")
def get_sec(ticker: str):
    """As-filed SEC data for one company, for the detail panel: fundamentals and recent
    filings straight from the daily-sweep cache, plus Form 4 insider transactions parsed on
    demand (the sweep only stores the lightweight filings list, not the per-filing XML).

    Public, like /api/feed and /api/universe -- all SEC EDGAR content here is public-domain
    US Government Work. The frontend renders the insider rows with an 'informational only,
    not investment advice' disclaimer and SEC attribution.
    """
    t = ticker.upper()
    facts = (cache.get("sec:facts") or {}).get(t) or {}
    filings = (cache.get("sec:filings") or {}).get(t) or []
    insider = sec_client.fetch_insider_form4(t, config.SEC_INSIDER_MAX)
    return {"ticker": t, "facts": facts, "filings": filings, "insider": insider}
