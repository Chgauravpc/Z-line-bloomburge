"""All SEC EDGAR (data.sec.gov) calls, isolated here so callers (background refresh loops
and the /api/sec router) never touch the SEC API directly -- mirrors server/yf_client.py.

Every function is defensive: partial/total failures return empty rather than raising, since
these run unattended. The one deliberate exception is HTTP 429 (rate limit), which
propagates as SECRateLimitError so the sweep can back off and retry instead of caching an
empty row -- the same contract yf_client keeps with YFRateLimitError.

SEC access rules baked in here:
  * A User-Agent header identifying us with a contact email is MANDATORY -- data.sec.gov
    returns 403 without it (config.SEC_USER_AGENT).
  * The endpoint caps clients at ~10 requests/second; the daily sweep does one request per
    company at FETCH_CONCURRENCY=3, and the on-demand Form 4 path paces itself below the cap.

The data itself -- including Form 3/4/5 insider filings -- is a US Government Work in the
public domain (usa.gov/publicdomain/label/1.0/), freely displayable and redistributable.
"""

import logging
import time
from datetime import date

import requests
from defusedxml import ElementTree  # stdlib xml.etree is not safe against entity-expansion DoS

from server import config

log = logging.getLogger("zlcg.sec")

_SEC = "https://data.sec.gov"
_WWW = "https://www.sec.gov"

_session = requests.Session()
_session.headers.update({
    "User-Agent": config.SEC_USER_AGENT,
    "Accept-Encoding": "gzip, deflate",
})

# ticker -> 10-digit zero-padded CIK, filled once by load_cik_map().
_CIK: dict[str, str] = {}


class SECRateLimitError(Exception):
    """Raised on HTTP 429. Callers back off and retry rather than caching a miss."""


def _get(url: str, *, json: bool = True):
    """One GET with the mandatory headers. 429 -> SECRateLimitError; other HTTP/network
    errors are swallowed to None so a single bad filing never takes down a sweep."""
    try:
        # (connect, read): companyfacts JSONs run to several MB, so the read budget is
        # generous. A timeout is caught here, the row stays missing, and the gaps-first sweep
        # retries it next pass -- so it is a concise warning, not a stack trace.
        resp = _session.get(url, timeout=(10, 30))
    except Exception as exc:
        log.warning("SEC request failed for %s (%s)", url, type(exc).__name__)
        return None
    if resp.status_code == 429:
        raise SECRateLimitError(url)
    if resp.status_code != 200:
        # 403 here almost always means the User-Agent is missing/blank -- surface it loudly.
        if resp.status_code == 403:
            log.error("SEC returned 403 for %s -- is config.SEC_USER_AGENT a real contact?", url)
        return None
    try:
        return resp.json() if json else resp.text
    except ValueError:
        return None


def load_cik_map() -> int:
    """Fetch SEC's ticker->CIK directory once and cache it. Returns the number of tickers
    mapped. SEC keys every endpoint by CIK, not ticker, so this is a prerequisite for every
    other call here. Called from lifespan before the SEC refresh loops start."""
    data = _get(f"{_WWW}/files/company_tickers.json")
    if not isinstance(data, dict):
        log.error("SEC ticker map load failed -- SEC features will be empty this run")
        return 0
    mapped = {}
    for row in data.values():
        try:
            mapped[str(row["ticker"]).upper()] = str(row["cik_str"]).zfill(10)
        except (KeyError, TypeError):
            continue
    _CIK.clear()
    _CIK.update(mapped)
    covered = sum(1 for t in config.TICKERS if t.upper() in _CIK)
    log.info("SEC CIK map loaded: %d tickers total, %d/%d of universe covered",
             len(_CIK), covered, len(config.TICKERS))
    return len(_CIK)


def _cik(ticker: str) -> str | None:
    return _CIK.get(ticker.upper())


# --- company facts (fundamentals + earnings actuals) ---------------------------------------

# Revenue and EPS are reported under several XBRL tags depending on the filer; try in order.
_REV_TAGS = ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet")
_EPS_TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")
_SHARE_TAGS = ("CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding")


def _concept_points(facts: dict, tags: tuple[str, ...], unit: str) -> list[dict]:
    """Return the datapoints for the first matching concept, searching both the us-gaap and
    dei taxonomies. Points are sorted oldest-first by period end."""
    for taxonomy in ("us-gaap", "dei"):
        block = (facts.get(taxonomy) or {})
        for tag in tags:
            concept = block.get(tag)
            if not concept:
                continue
            pts = (concept.get("units") or {}).get(unit)
            if pts:
                return sorted((p for p in pts if p.get("end") and p.get("val") is not None),
                              key=lambda p: p["end"])
    return []


def _latest(points: list[dict]):
    return points[-1] if points else None


def _dur_days(p: dict) -> int | None:
    """Length of a duration datapoint's reporting period. XBRL reports the same flow concept
    (revenue, net income, EPS) over 3-month, 6/9-month YTD, and annual windows under one tag,
    so a naive 'latest by end date' can return a YTD figure where we want the quarter. None
    for instantaneous (balance-sheet) points, which carry no start."""
    s, e = p.get("start"), p.get("end")
    if not s or not e:
        return None
    try:
        return (date.fromisoformat(e) - date.fromisoformat(s)).days
    except ValueError:
        return None


def _quarterly(points: list[dict]) -> list[dict]:
    return [p for p in points if (_dur_days(p) or 0) and 80 <= _dur_days(p) <= 100]


def _annual(points: list[dict]) -> list[dict]:
    return [p for p in points if (_dur_days(p) or 0) and 340 <= _dur_days(p) <= 380]


def _latest_flow(points: list[dict]):
    """Latest genuine quarterly value for a flow metric, falling back to whatever's newest if
    a filer only reports annually."""
    return _latest(_quarterly(points)) or _latest(points)


def _eps_ttm(points: list[dict]) -> float | None:
    """Trailing-twelve-month diluted EPS -- the denominator for the client-side live P/E.
    Prefer the most recent annual (~365-day) figure; else sum the last four true quarters."""
    if not points:
        return None
    annual = _annual(points)
    if annual:
        return annual[-1].get("val")
    quarters = _quarterly(points)
    if len(quarters) >= 4:
        return sum(p["val"] for p in quarters[-4:])
    return None


def fetch_company_facts(ticker: str) -> dict:
    """As-filed fundamentals for one company: latest revenue, net income, EPS, shares
    outstanding, balance-sheet items, plus a short quarterly trend. Empty dict when there is
    no CIK or no data. Powers the detail-panel financials, the earnings-actuals overlay, and
    (via shares + epsTTM) the client-side live market-cap / P/E derivation."""
    cik = _cik(ticker)
    if not cik:
        return {}
    data = _get(f"{_SEC}/api/xbrl/companyfacts/CIK{cik}.json")
    if not isinstance(data, dict):
        return {}
    facts = data.get("facts") or {}

    rev_pts = _concept_points(facts, _REV_TAGS, "USD")
    ni_pts = _concept_points(facts, ("NetIncomeLoss",), "USD")
    eps_pts = _concept_points(facts, _EPS_TAGS, "USD/shares")
    share_pts = _concept_points(facts, _SHARE_TAGS, "shares")
    assets = _latest(_concept_points(facts, ("Assets",), "USD"))
    liab = _latest(_concept_points(facts, ("Liabilities",), "USD"))
    equity = _latest(_concept_points(facts, ("StockholdersEquity",), "USD"))

    # Flow metrics (revenue, net income, EPS) use the true-quarter value, not a YTD window;
    # shares outstanding is instantaneous, so plain latest is correct.
    rev, ni, eps = _latest_flow(rev_pts), _latest_flow(ni_pts), _latest_flow(eps_pts)
    shares = _latest(share_pts)

    # Quarterly revenue trend for the detail panel -- last 5 true quarters.
    trend = [{"end": p["end"], "rev": p["val"]} for p in _quarterly(rev_pts)[-5:]]

    out = {
        "rev": rev["val"] if rev else None,
        "netIncome": ni["val"] if ni else None,
        "eps": eps["val"] if eps else None,
        "epsTTM": _eps_ttm(eps_pts),
        "shares": shares["val"] if shares else None,
        "assets": assets["val"] if assets else None,
        "liabilities": liab["val"] if liab else None,
        "equity": equity["val"] if equity else None,
        "asOf": rev["end"] if rev else (eps["end"] if eps else None),
        "trend": trend,
    }
    # A row is only useful if at least one primary metric came back.
    if not any(out[k] is not None for k in ("rev", "netIncome", "eps", "shares")):
        return {}
    return out


# --- recent filings (news feed + detail-panel list) ----------------------------------------

def _archive_url(cik: str, accn: str, doc: str) -> str:
    return f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"


def fetch_recent_filings(ticker: str) -> list[dict]:
    """The company's latest filings (all forms), newest-first. Powers the SEC filings feed in
    the news panel and the detail-panel filings list; the Form 4 subset drives insider
    activity. Empty list when there is no CIK or no data."""
    cik = _cik(ticker)
    if not cik:
        return []
    data = _get(f"{_SEC}/submissions/CIK{cik}.json")
    if not isinstance(data, dict):
        return []
    recent = ((data.get("filings") or {}).get("recent")) or {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    accns = recent.get("accessionNumber") or []
    docs = recent.get("primaryDocument") or []
    out = []
    for form, date, accn, doc in zip(forms, dates, accns, docs):
        out.append({
            "form": form,
            "filingDate": date,
            "accn": accn,
            "primaryDocument": doc,
            "url": _archive_url(cik, accn, doc) if doc else
                   f"{_WWW}/cgi-bin/browse-edgar?action=getcompany&CIK={cik}",
        })
        if len(out) >= 40:
            break
    return out


# --- insider transactions (Form 4) ---------------------------------------------------------

def _form4_xml(cik: str, accn: str, primary_doc: str) -> str | None:
    """Locate and fetch the raw ownership XML for a Form 4. The submissions primaryDocument is
    sometimes the raw .xml and sometimes an xsl-rendered wrapper, so if the primary isn't a
    parseable ownership doc we fall back to the accession index and pick the real .xml."""
    if primary_doc and primary_doc.lower().endswith(".xml") and "xsl" not in primary_doc.lower():
        txt = _get(_archive_url(cik, accn, primary_doc), json=False)
        if txt and "<ownershipDocument" in txt:
            return txt
    # Fall back: list the accession folder and find the ownership XML.
    idx = _get(f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/index.json")
    items = (((idx or {}).get("directory") or {}).get("item")) or []
    for it in items:
        name = it.get("name", "")
        if name.lower().endswith(".xml") and "xsl" not in name.lower():
            txt = _get(_archive_url(cik, accn, name), json=False)
            if txt and "<ownershipDocument" in txt:
                return txt
    return None


def _parse_form4(xml_text: str, filing_date: str) -> list[dict]:
    """Extract non-derivative transactions from one Form 4 ownership XML. The document has no
    XML namespace, so plain findtext works."""
    try:
        root = ElementTree.fromstring(xml_text)
    except Exception:
        return []
    owner = (root.findtext("reportingOwner/reportingOwnerId/rptOwnerName") or "").strip()
    out = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = (tx.findtext("transactionCoding/transactionCode") or "").strip()
        amts = tx.find("transactionAmounts")
        if amts is None:
            continue
        shares = amts.findtext("transactionShares/value")
        price = amts.findtext("transactionPricePerShare/value")
        ad = (amts.findtext("transactionAcquiredDisposedCode/value") or "").strip()
        date = (tx.findtext("transactionDate/value") or filing_date or "").strip()
        try:
            shares_f = float(shares) if shares is not None else None
        except ValueError:
            shares_f = None
        try:
            price_f = float(price) if price else None
        except ValueError:
            price_f = None
        out.append({
            "owner": owner or "—",
            "date": date,
            "code": code,          # P=purchase, S=sale, A=grant, etc.
            "ad": ad,              # A=acquired, D=disposed
            "shares": shares_f,
            "price": price_f,
        })
    return out


def fetch_insider_form4(ticker: str, limit: int) -> list[dict]:
    """Recent insider transactions for one company, parsed on demand (not in the daily sweep).
    Reads the cached filings list where available, else fetches it, takes the newest Form 4s,
    and parses each ownership XML. Paced below the 10 req/sec cap. Empty list on no data.

    Compliance: the returned rows are public-domain SEC data; the UI presents them with an
    'informational only, not investment advice' disclaimer and SEC attribution.
    """
    cik = _cik(ticker)
    if not cik:
        return []
    from server.cache import cache  # local import avoids a cycle at module load
    filings = (cache.get("sec:filings") or {}).get(ticker)
    if not filings:
        filings = fetch_recent_filings(ticker)
    form4s = [f for f in filings if f.get("form") == "4"][:limit]

    out = []
    for f in form4s:
        xml_text = _form4_xml(cik, f["accn"], f.get("primaryDocument") or "")
        if xml_text:
            for row in _parse_form4(xml_text, f.get("filingDate", "")):
                row["link"] = f["url"]
                out.append(row)
        time.sleep(0.12)  # stay comfortably under the 10 req/sec cap on this burst path
    return out
