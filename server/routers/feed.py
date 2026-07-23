from fastapi import APIRouter, Response

from server import stream_client
from server.cache import cache
from server.models import FeedItem

router = APIRouter()


def _synthetic_bid_ask(p: float) -> tuple[float, float]:
    sp = p * 0.0006 + 0.01
    return round(p - sp / 2, 2), round(p + sp / 2, 2)


@router.get("/api/feed", response_model=list[FeedItem])
def get_feed(response: Response):
    quotes = stream_client.merged_quotes()
    as_of = cache.updated_at("quotes")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""

    items = []
    for sym, q in quotes.items():
        bid, ask = _synthetic_bid_ask(q["p"])
        items.append(FeedItem(
            sym=sym, p=q["p"], bid=bid, ask=ask,
            chg=q["chg"], vol=q["vol"], bidAskSynthetic=True,
        ))
    return items
