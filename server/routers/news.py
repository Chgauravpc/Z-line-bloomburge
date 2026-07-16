from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Response

from server import stream_client
from server.cache import cache
from server.config import ALERT_THRESHOLD_PCT, NEWS_MAX_ITEMS, UNIVERSE
from server.models import AlertItem, NewsItem
from server.news_client import _story_id, parse_pubdate

router = APIRouter()

_UT = {t: (n, s) for _r, t, n, s in UNIVERSE}
_MIN_DT = datetime.min.replace(tzinfo=timezone.utc)

# Material SEC forms worth surfacing as headlines. Routine administrative filings (e.g.
# ownership statements beyond Form 4, prospectuses) are left out to keep the wire signal-heavy.
_SEC_FORMS = {"8-K", "10-Q", "10-K", "4", "6-K", "S-1", "SC 13D", "SC 13G"}
SEC_NEWS_QUOTA = 25   # slots reserved for the freshest SEC filings (see get_news)


def _filing_title(ticker: str, f: dict) -> str:
    """'AAPL filed 8-K' says almost nothing -- an 8-K covers everything from a new credit
    agreement to the CFO resigning. The item code is what carries the news, so name it when the
    filer gave us one we recognise."""
    title = f"{ticker} filed {f['form']}"
    labels = [i["label"] for i in f.get("items") or [] if i.get("label")]
    return f"{title} — {labels[0]}" if labels else title


def _sec_filing_items() -> list[dict]:
    """Recent SEC filings as news items -- ground-truth ticker-tagged (we queried by ticker),
    so they flow through the same live-price tagging as yfinance per-ticker items. Bounded to
    the last 10 days and material forms so the merge stays small despite 515 companies."""
    by_ticker = cache.get("sec:filings") or {}
    # 30-day window: filings are sparse per company, so a tight window leaves the feed nearly
    # empty. The news endpoint sorts by date and caps at NEWS_MAX_ITEMS, so the freshest
    # filings still float to the top and stale ones fall off.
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
                # acceptedAt is second-precision where filingDate is only a day; without it
                # every same-day filing sorts identically and the newest is not on top.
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

    # Read through the live overlay, so a headline's tagged price move is the current one
    # rather than whatever the last poll happened to catch.
    quotes = stream_client.merged_quotes()

    # id is link/title-based (see news_client._story_id), not ticker/feed-based,
    # so the same story reached via two tickers or carried by two outlets under
    # an identical link correctly collapses to one entry here.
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

    # SEC filings are days old by nature and lose the recency race against minute-old wire
    # headlines, so a plain date-sort + cap can bury them entirely on a busy news day.
    # Reserve slots for the freshest filings; fill the rest with the newest news, then
    # re-sort so the combined feed still reads newest-first.
    sec = [x for x in merged if x["source"] == "SEC EDGAR"][:SEC_NEWS_QUOTA]
    rest = [x for x in merged if x["source"] != "SEC EDGAR"][:NEWS_MAX_ITEMS - len(sec)]
    selected = sorted(sec + rest, key=_key, reverse=True)

    out = []
    for it in selected:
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
