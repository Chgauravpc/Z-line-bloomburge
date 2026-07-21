from fastapi import APIRouter

from server import config, sec_client
from server.cache import cache

router = APIRouter()

# Moved to sec_client so the copilot's get_sec_detail tool shares one memoization store
# with this panel; re-exported because tests and prior readers referenced it here.
_memoized = sec_client.memoized


@router.get("/api/sec/{ticker}")
def get_sec(ticker: str):
    """As-filed SEC data for one company, for the detail panel: fundamentals, company profile,
    recent filings and key forms straight from the daily-sweep cache, plus three surfaces
    parsed on demand -- Form 4 insider transactions, segment revenue, and Ex-21 subsidiaries
    (the sweep stores only the lightweight submissions payload, not per-filing documents).

    Public, like /api/feed and /api/universe -- all SEC EDGAR content here is public-domain
    US Government Work. The frontend renders the insider rows with an 'informational only,
    not investment advice' disclaimer and SEC attribution.
    """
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
        # Coverage is partial by nature -- filers shape these statements however they like, so
        # an empty result is a normal outcome, not an error. The UI hides the block.
        "segments": _memoized("sec:segments", t, sec_client.fetch_segments),
        "exhibit21": _memoized("sec:exhibit21", t, sec_client.fetch_exhibit21),
    }
