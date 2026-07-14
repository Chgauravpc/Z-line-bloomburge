"""Financial news: per-ticker headlines via yfinance (100% accurate ticker tag,
since it's the query symbol itself), plus a broad market wire aggregated from
free, no-key RSS feeds. Wire headlines carry no ticker metadata and are shown
untagged rather than guessed at -- an earlier version tried to infer tickers
from company-name word-matching, but even a hardened version of that heuristic
kept producing real false positives (e.g. "Harris" or "white paper" mistagging
unrelated stories with a real ticker's price move), which is worse than
showing no price pairing at all. Only tag what we know for certain.

Every call is defensive: partial/total failures return an empty list rather
than raising, since these run unattended in background loops.
"""

import hashlib
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests
import yfinance as yf
from defusedxml import ElementTree  # stdlib xml.etree is not safe against entity-expansion DoS
from yfinance.exceptions import YFRateLimitError

log = logging.getLogger("zlcg.news")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ZLCG-Terminal/1.0)"}
_ATOM_NS = "{http://www.w3.org/2005/Atom}"


def _make_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()[:16]


def _story_id(link: str | None, title: str) -> str:
    """Identity for dedup purposes -- deliberately excludes ticker/feed name so
    the same story reached via two tickers, or carried by two outlets under an
    identical link, collapses to one entry instead of showing twice."""
    return _make_id(link or title)


def parse_pubdate(value) -> datetime | None:
    """Normalizes the mixed pubDate formats we get (yfinance's '...Z' ISO strings,
    the wire path's parsedate_to_datetime().isoformat() output, and defensively
    any stray non-string) into a tz-aware datetime, or None if unparseable."""
    if not value:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except Exception:
            return None
    try:
        s = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def fetch_ticker_news(ticker: str) -> list[dict]:
    try:
        raw = yf.Ticker(ticker).news or []
    except YFRateLimitError:
        raise  # see yf_client.fetch_fundamentals -- caller backs off rather than caching a miss
    except Exception:
        log.warning("news fetch failed for %s", ticker, exc_info=True)
        return []
    out = []
    for item in raw:
        try:
            c = item.get("content", item)
            title = c.get("title")
            if not title:
                continue
            link = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
            out.append({
                "id": _story_id(link, title),
                "title": title,
                "summary": c.get("summary") or None,
                "link": link,
                "source": (c.get("provider") or {}).get("displayName") or "Yahoo Finance",
                "pubDate": c.get("pubDate"),
                "tickers": [ticker],
            })
        except Exception:
            continue
    return out


def _parse_rss_items(root) -> list[dict]:
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        link = (item.findtext("link") or "").strip() or None
        desc = (item.findtext("description") or "").strip() or None
        pub_raw = (item.findtext("pubDate") or "").strip()
        pub_iso = None
        if pub_raw:
            try:
                pub_iso = parsedate_to_datetime(pub_raw).isoformat()
            except Exception:
                pub_iso = None
        out.append({"title": title, "link": link, "summary": desc, "pubDate": pub_iso})
    return out


def _parse_atom_entries(root) -> list[dict]:
    out = []
    for entry in root.iter(f"{_ATOM_NS}entry"):
        title_el = entry.find(f"{_ATOM_NS}title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        if not title:
            continue
        link = None
        for link_el in entry.findall(f"{_ATOM_NS}link"):
            href = link_el.get("href")
            if href:
                link = href
                break
        summary_el = entry.find(f"{_ATOM_NS}summary")
        summary = (summary_el.text or "").strip() if summary_el is not None else None
        pub_el = entry.find(f"{_ATOM_NS}updated")
        if pub_el is None:
            pub_el = entry.find(f"{_ATOM_NS}published")
        pub_iso = None
        if pub_el is not None and pub_el.text:
            try:
                pub_iso = datetime.fromisoformat(pub_el.text.strip().replace("Z", "+00:00")).isoformat()
            except Exception:
                pub_iso = None
        out.append({"title": title, "link": link, "summary": summary, "pubDate": pub_iso})
    return out


def fetch_wire_feed(name: str, url: str) -> list[dict]:
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=10)
        resp.raise_for_status()
        root = ElementTree.fromstring(resp.content)
    except Exception:
        log.warning("wire feed fetch failed for %s", name, exc_info=True)
        return []

    raw = _parse_rss_items(root)
    if not raw:
        raw = _parse_atom_entries(root)
    if not raw:
        log.warning("wire feed %s parsed to 0 items (unrecognized format?)", name)
        return []

    out = []
    for r in raw:
        out.append({
            "id": _story_id(r["link"], r["title"]),
            "title": r["title"],
            "summary": r["summary"],
            "link": r["link"],
            "source": name,
            "pubDate": r["pubDate"],
            "tickers": [],
        })
    return out


def fetch_all_wire(feeds: list[tuple[str, str]]) -> list[dict]:
    out = []
    for name, url in feeds:
        out.extend(fetch_wire_feed(name, url))
    return out
