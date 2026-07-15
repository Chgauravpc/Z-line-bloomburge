from fastapi import APIRouter, Response

from server import stream_client
from server.cache import cache
from server.config import UNIVERSE
from server.models import UniverseItem

router = APIRouter()


@router.get("/api/universe", response_model=list[UniverseItem])
def get_universe(response: Response):
    quotes = stream_client.merged_quotes()
    fundamentals = cache.get("fundamentals") or {}
    earnings = cache.get("earnings") or {}
    sec_facts = cache.get("sec:facts") or {}
    as_of = cache.updated_at("quotes")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""

    items = []
    for r, t, n, s in UNIVERSE:
        q = quotes.get(t, {})
        f = fundamentals.get(t, {})
        e = earnings.get(t, {})
        sf = sec_facts.get(t, {})
        # Overlay SEC as-filed values where present, falling back to yfinance:
        #   eps  <- diluted EPS straight from the 10-Q/10-K (else yfinance reported EPS)
        #   rev  <- as-filed revenue, dollars -> billions to match the panel's "N.NB" format
        # shares/epsTTM are the exact denominators the client uses to recompute market cap
        # and P/E live off the streamed price (see index.html applyTick/repaintTicks).
        eps = sf.get("eps") if sf.get("eps") is not None else e.get("eps")
        rev = (sf["rev"] / 1e9) if sf.get("rev") is not None else None
        items.append(UniverseItem(
            r=r, t=t, n=n, s=s,
            p=q.get("p"), chg=q.get("chg"),
            mc=f.get("mc"), pe=f.get("pe"), div=f.get("div"),
            hi52=f.get("hi52"), lo52=f.get("lo52"), beta=f.get("beta"),
            eps=eps, epsE=e.get("epsE"), rev=rev,
            eDate=e.get("eDate"), eDatePast=e.get("eDatePast", False),
            shares=sf.get("shares"), epsTTM=sf.get("epsTTM"),
        ))
    return items
