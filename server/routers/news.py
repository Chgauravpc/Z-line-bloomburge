from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Response

from server import profile as profile_vocab
from server import stream_client
from server.auth import get_current_user_optional
from server.routers import profile as profile_router
from server.cache import cache
from server.config import ALERT_THRESHOLD_PCT, NEWS_MAX_ITEMS, UNIVERSE
from server.models import AlertItem, NewsItem
from server.news_client import _story_id, parse_pubdate

router = APIRouter()

_UT = {t: (n, s) for _r, t, n, s in UNIVERSE}
_MIN_DT = datetime.min.replace(tzinfo=timezone.utc)

_SEC_FORMS = {"8-K", "10-Q", "10-K", "4", "6-K", "S-1", "SC 13D", "SC 13G"}
SEC_NEWS_QUOTA = 25


def _filing_title(ticker: str, f: dict) -> str:
    title = f"{ticker} filed {f['form']}"
    labels = [i["label"] for i in f.get("items") or [] if i.get("label")]
    return f"{title} — {labels[0]}" if labels else title


def _sec_filing_items() -> list[dict]:
    by_ticker = cache.get("sec:filings") or {}
    cutoff = (date.today() - timedelta(days=30)).isoformat()
    out = []
    for t, subs in by_ticker.items():
        for f in (subs or {}).get("filings") or []:
            if f.get("baseForm") not in _SEC_FORMS:
                continue
            if (f.get("filingDate") or "") < cutoff:
                continue
            title = _filing_title(t, f)
            out.append({
                "id": _story_id(f.get("url"), title),
                "title": title,
                "summary": None,
                "link": f.get("url"),
                "source": "SEC EDGAR",
                "pubDate": f.get("acceptedAt") or f.get("filingDate"),
                "tickers": [t],
            })
    return out


@router.get("/api/news", response_model=list[NewsItem])
def get_news(response: Response):
    ticker_news = cache.get("news:ticker") or []
    wire_news = cache.get("news:wire") or []
    as_of = cache.updated_at("news:ticker") or cache.updated_at("news:wire")
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""

    quotes = stream_client.merged_quotes()

    merged: list[dict] = []
    seen_ids: set[str] = set()
    for it in ticker_news + wire_news + _sec_filing_items():
        if it["id"] in seen_ids:
            continue
        seen_ids.add(it["id"])
        merged.append(it)
    def _key(x):
        return parse_pubdate(x.get("pubDate")) or _MIN_DT
    merged.sort(key=_key, reverse=True)

    sec = [x for x in merged if x["source"] == "SEC EDGAR"][:SEC_NEWS_QUOTA]
    rest = [x for x in merged if x["source"] != "SEC EDGAR"][:NEWS_MAX_ITEMS - len(sec)]
    selected = sorted(sec + rest, key=_key, reverse=True)

    out = []
    for it in selected:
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
def get_alerts(response: Response, user=Depends(get_current_user_optional)):
    """Price moves worth interrupting someone for.

    The threshold can be lowered by a profile -- a trader wants a finer tripwire than a
    generalist -- and `profile.alert_threshold_pct` guarantees it is only ever lowered. Raising
    it would silently remove alerts a user would otherwise have seen, and an alert you never got
    is not one you can notice was missing.

    Whatever it settles on goes back in `X-Alert-Threshold-Pct`, which already existed and now
    earns its keep: the number the caller is told is the number that was actually applied.
    """
    quotes = stream_client.merged_quotes()
    as_of = cache.updated_at("quotes")
    threshold = profile_vocab.alert_threshold_pct(
        profile_router.profile_for(user), ALERT_THRESHOLD_PCT)
    response.headers["X-As-Of"] = as_of.isoformat() if as_of else ""
    response.headers["X-Alert-Threshold-Pct"] = str(threshold)

    out = []
    for t, q in quotes.items():
        chg = q.get("chg")
        if chg is None or abs(chg) < threshold:
            continue
        name, sector = _UT.get(t, (t, ""))
        out.append(AlertItem(t=t, n=name, s=sector, p=q.get("p"), chg=chg))
    out.sort(key=lambda a: abs(a.chg), reverse=True)
    return out[:40]
