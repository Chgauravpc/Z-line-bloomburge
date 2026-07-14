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
    as_of = cache.updated_at("quotes")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""

    items = []
    for r, t, n, s in UNIVERSE:
        q = quotes.get(t, {})
        f = fundamentals.get(t, {})
        e = earnings.get(t, {})
        items.append(UniverseItem(
            r=r, t=t, n=n, s=s,
            p=q.get("p"), chg=q.get("chg"),
            mc=f.get("mc"), pe=f.get("pe"), div=f.get("div"),
            hi52=f.get("hi52"), lo52=f.get("lo52"), beta=f.get("beta"),
            eps=e.get("eps"), epsE=e.get("epsE"),
            eDate=e.get("eDate"), eDatePast=e.get("eDatePast", False),
        ))
    return items
