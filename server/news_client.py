"""Free public RSS feeds from financial news outlets. No paid API/key required.
Individual feed failures are swallowed so one dead feed doesn't blank the whole wire.
"""

import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from xml.etree import ElementTree as ET

import requests

from server.models import NewsItem

log = logging.getLogger("zlcg.news")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ZLCGTerminal/1.0)"}


def _text(el, tag: str) -> Optional[str]:
    child = el.find(tag)
    return child.text.strip() if child is not None and child.text else None


def _parse_rss(xml_text: str, source: str) -> List[NewsItem]:
    items = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        log.warning("news feed unparseable for %s", source)
        return items
    for item in root.findall(".//item"):
        title = _text(item, "title")
        if not title:
            continue
        items.append(NewsItem(
            title=title,
            url=_text(item, "link") or "",
            source=source,
            pubDate=_text(item, "pubDate"),
        ))
    return items


def _sort_key(item: NewsItem) -> datetime:
    if item.pubDate:
        try:
            dt = parsedate_to_datetime(item.pubDate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except (TypeError, ValueError):
            pass
    return datetime.min.replace(tzinfo=timezone.utc)


def fetch_headlines(feeds: List[Tuple[str, str]], limit: int = 40) -> List[NewsItem]:
    all_items: List[NewsItem] = []
    for source, url in feeds:
        try:
            resp = requests.get(url, timeout=8, headers=_HEADERS)
            resp.raise_for_status()
            all_items.extend(_parse_rss(resp.text, source))
        except Exception:
            log.warning("news fetch failed for %s", source, exc_info=True)
    all_items.sort(key=_sort_key, reverse=True)
    return all_items[:limit]
