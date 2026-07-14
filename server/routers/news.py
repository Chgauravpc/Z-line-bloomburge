from datetime import datetime, timezone

from fastapi import APIRouter, Response

from server import stream_client
from server.cache import cache
from server.config import ALERT_THRESHOLD_PCT, NEWS_MAX_ITEMS, UNIVERSE
from server.models import AlertItem, NewsItem
from server.news_client import parse_pubdate

router = APIRouter()

_UT = {t: (n, s) for _r, t, n, s in UNIVERSE}
_MIN_DT = datetime.min.replace(tzinfo=timezone.utc)


@router.get("/api/news", response_model=list[NewsItem])
def get_news(response: Response):
    ticker_news = cache.get("news:ticker") or []
    wire_news = cache.get("news:wire") or []
    as_of = cache.updated_at("news:ticker") or cache.updated_at("news:wire")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""

    # Read through the live overlay, so a headline's tagged price move is the current one
    # rather than whatever the last poll happened to catch.
    quotes = stream_client.merged_quotes()

    # id is link/title-based (see news_client._story_id), not ticker/feed-based,
    # so the same story reached via two tickers or carried by two outlets under
    # an identical link correctly collapses to one entry here.
    merged: list[dict] = []
    seen_ids: set[str] = set()
    for it in ticker_news + wire_news:
        if it["id"] in seen_ids:
            continue
        seen_ids.add(it["id"])
        merged.append(it)
    merged.sort(key=lambda x: parse_pubdate(x.get("pubDate")) or _MIN_DT, reverse=True)

    out = []
    for it in merged[:NEWS_MAX_ITEMS]:
        # tickers is only ever non-empty for yfinance per-ticker items, where it's
        # the literal query symbol -- ground truth, not inferred. Wire headlines
        # always carry tickers=[] and are shown untagged rather than guessed at:
        # word-matching a headline against company names produces real false
        # positives (e.g. "Harris" or "white paper" mistagging an unrelated story
        # with a real ticker's price move), which is worse than no pairing at all.
        tickers = it["tickers"]
        tag_t = tag_n = None
        tag_chg = None
        for t in tickers:
            q = quotes.get(t)
            if q is not None:
                tag_t, tag_chg = t, q.get("chg")
                tag_n = _UT.get(t, (t, ""))[0]
                break
        out.append(NewsItem(
            id=it["id"], title=it["title"], summary=it.get("summary"),
            link=it.get("link"), source=it["source"], pubDate=it.get("pubDate"),
            tickers=tickers, tagTicker=tag_t, tagName=tag_n, tagChg=tag_chg,
        ))
    return out


@router.get("/api/alerts", response_model=list[AlertItem])
def get_alerts(response: Response):
    quotes = stream_client.merged_quotes()
    as_of = cache.updated_at("quotes")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""
    response.headers["X-Alert-Threshold-Pct"] = str(ALERT_THRESHOLD_PCT)

    out = []
    for t, q in quotes.items():
        chg = q.get("chg")
        if chg is None or abs(chg) < ALERT_THRESHOLD_PCT:
            continue
        name, sector = _UT.get(t, (t, ""))
        out.append(AlertItem(t=t, n=name, s=sector, p=q.get("p"), chg=chg))
    out.sort(key=lambda a: abs(a.chg), reverse=True)
    return out[:40]
