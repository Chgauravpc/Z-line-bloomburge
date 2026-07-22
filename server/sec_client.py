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
import re
import time
from collections import Counter
from datetime import date
from html import unescape
from urllib.parse import quote

import requests
from defusedxml import ElementTree  # stdlib xml.etree is not safe against entity-expansion DoS

from server import config
from server.cache import cache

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


# Tickers we have already tried to repair, so the fallback below costs at most one lookup per
# ticker per process (and nothing at all for the ~514/515 whose mapping is fine).
_CIK_REPAIRED: set[str] = set()
_ATOM_CIK_RE = re.compile(r"CIK=(\d{1,10})")


def _edgar_cik_by_ticker(ticker: str) -> str | None:
    """Ask EDGAR's company search which CIK actually files 10-Ks under this ticker.

    company_tickers.json is a flat snapshot of who *holds* a ticker; this endpoint is derived
    from the filings themselves, so it answers the question we actually care about -- who
    reports the financials. Constraining to type=10-K is what makes it authoritative for our
    purposes: an entity filing annual reports under a ticker is the operating company behind
    it, whatever the mapping file says. Returns None for an unknown ticker or any failure.
    """
    txt = _get(f"{_WWW}/cgi-bin/browse-edgar?action=getcompany&ticker={quote(ticker)}"
               "&type=10-K&dateb=&owner=include&count=1&output=atom", json=False)
    if not isinstance(txt, str):
        return None
    m = _ATOM_CIK_RE.search(txt)
    return m.group(1).zfill(10) if m else None


def _repair_cik(ticker: str, current: str) -> str:
    """Re-resolve a ticker whose mapped CIK turned out to hold no financial history.

    A holding-company reorganisation transfers the ticker to a brand-new entity, and SEC's
    company_tickers.json follows it there -- but the filing history stays with the operating
    company under its old CIK. XOM is the live example: the file maps it to CIK 2115436
    ("ExxonMobil Holdings Corp", incorporated 2026-07, carrying only a fee-disclosure
    taxonomy) while every statement ever filed sits under CIK 34088. Nothing about that
    entity is wrong -- it really does hold the ticker -- so the mapping cannot be second
    guessed up front; it only reveals itself as wrong when the data comes back empty.

    Repairs _CIK in place, so the sweep that notices first fixes the ticker for every other
    SEC path (filings, segments, Ex-21, insider) rather than each rediscovering it. Returns
    the CIK to use -- the original when there is nothing better, so a failed lookup is a
    no-op rather than a regression.
    """
    t = ticker.upper()
    if t in _CIK_REPAIRED:
        return _CIK.get(t) or current
    _CIK_REPAIRED.add(t)
    found = _edgar_cik_by_ticker(t)
    if not found or found == current:
        return current
    log.info("SEC CIK remapped for %s: %s -> %s (mapped entity files no financials)",
             t, current, found)
    _CIK[t] = found
    return found


# --- company facts (fundamentals + earnings actuals) ---------------------------------------

# Revenue and EPS are reported under several XBRL tags depending on the filer. Order is a
# preference, not a priority: see _concept_series, which picks whichever of these the filer is
# still using rather than the first one that happens to exist.
#
# RevenuesNetOfInterestExpense is how banks and brokers report their top line -- for them it is
# *the* headline revenue figure, and none of the general tags below is a substitute. Without it
# JPM/MS/WFC/GS fell back to a Revenues series each had abandoned years earlier (JPM's stopped
# in 2014), so the panel showed an 11-year-old quarter beside a current net income: $24.25B of
# revenue against $16.49B of net income, a 68% margin no bank has ever earned. It is listed
# first because it only exists for financials, and where it exists it is the right answer --
# but ordering is nearly moot here, since a filer using it has abandoned the others.
_REV_TAGS = ("RevenuesNetOfInterestExpense", "RevenueFromContractWithCustomerExcludingAssessedTax",
             "Revenues", "SalesRevenueNet")
_EPS_TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")
_SHARE_TAGS = ("CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding")


def _supersede(points: list[dict]) -> tuple[list[dict], list[dict]]:
    """Collapse re-reports of the same period down to the value that is currently true.

    XBRL does not hand back one value per period. A filer restates the same (start, end)
    window in every later filing that shows it as a comparative, so a single concept
    carries many points for one quarter -- each stamped with the accession and 'filed'
    date it came from. Ordering by period end alone therefore picks an arbitrary one of
    those, which is how a superseded figure reaches the screen.

    Keeping max(filed) per period is the whole rule: the newest filing to speak about a
    period is the one that supersedes the rest. Where the surviving value actually differs
    from what an earlier filing claimed, that period was restated -- returned separately so
    the UI can mark it rather than silently swapping the number.
    """
    by_period: dict[tuple, list[dict]] = {}
    for p in points:
        by_period.setdefault((p.get("start"), p["end"]), []).append(p)

    kept, restated = [], []
    for (_start, end), group in by_period.items():
        group.sort(key=lambda p: (p.get("filed") or "", p.get("accn") or ""))
        winner = group[-1]
        kept.append(winner)
        prior = [p for p in group[:-1] if p.get("val") != winner.get("val")]
        if prior:
            restated.append({
                "start": _start,   # a quarter and a YTD window can share an end date
                "end": end,
                "from": prior[-1].get("val"),
                "to": winner.get("val"),
                "filed": winner.get("filed"),
            })
    kept.sort(key=lambda p: p["end"])
    restated.sort(key=lambda r: r["end"])
    return kept, restated


def _concept_points(facts: dict, tags: tuple[str, ...], unit: str) -> list[dict]:
    """Return the datapoints for the best matching concept, searching both the us-gaap and
    dei taxonomies -- see _concept_series for which of `tags` wins. Points are sorted
    oldest-first by period end, with each period reduced to its latest-filed
    (non-superseded) value -- see _supersede."""
    return _concept_series(facts, tags, unit)[0]


def _concept_series(facts: dict, tags: tuple[str, ...], unit: str) -> tuple[list[dict], list[dict]]:
    """_concept_points plus the restatement log for the same concept.

    Taking the first tag that exists is wrong, because filers migrate between tags and the
    abandoned one stays in companyfacts forever. XOM is the live example: it reported revenue
    as RevenueFromContractWithCustomerExcludingAssessedTax until 2023 and as Revenues since,
    and both are present -- so first-match pins the terminal to a series that went stale three
    years ago. Stale-but-plausible is the dangerous failure here: an empty panel reads as
    missing data, whereas a 2023 figure under a 2026 heading reads as current.

    So within a taxonomy, prefer the tag the filer is actually still using (newest period),
    falling back to _REV_TAGS order only to break ties. Tags are alternative measures of the
    same concept rather than parts of it -- Revenues includes income the contract-revenue tag
    excludes -- so this picks exactly one and never merges them, which would put a step change
    in the trend at the migration date. us-gaap still wins over dei outright.
    """
    for taxonomy in ("us-gaap", "dei"):
        block = (facts.get(taxonomy) or {})
        best_key = best_pts = None
        for rank, tag in enumerate(tags):
            concept = block.get(tag)
            if not concept:
                continue
            pts = [p for p in ((concept.get("units") or {}).get(unit) or [])
                   if p.get("end") and p.get("val") is not None]
            if not pts:
                continue
            key = (max(p["end"] for p in pts), -rank)
            if best_key is None or key > best_key:
                best_key, best_pts = key, pts
        if best_pts:
            return _supersede(best_pts)
    return [], []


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


def _restatements_for(restated: list[dict], ends: set) -> list[dict]:
    """Keep only revisions to periods we display, newest last. A period restated more than once
    yields one entry -- the reader wants 'this number moved', not its edit history."""
    if not ends:
        return []
    seen, out = set(), []
    for r in restated:
        if r["end"] in ends and r["end"] not in seen:
            seen.add(r["end"])
            out.append(r)
    return out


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

    def _facts_for(c):
        d = _get(f"{_SEC}/api/xbrl/companyfacts/CIK{c}.json")
        return d.get("facts") or {} if isinstance(d, dict) else None

    facts = _facts_for(cik)
    # No us-gaap taxonomy means we are reading an entity that files no financial statements --
    # the signature of a stale ticker->CIK mapping after a holdco reorganisation. Re-resolve
    # and retry once; see _repair_cik. Costs nothing for a company whose facts loaded.
    if facts is not None and "us-gaap" not in facts:
        fixed = _repair_cik(ticker, cik)
        if fixed != cik:
            better = _facts_for(fixed)
            if better:
                facts = better
    if facts is None:
        return {}

    rev_pts, rev_restated = _concept_series(facts, _REV_TAGS, "USD")
    ni_pts = _concept_points(facts, ("NetIncomeLoss",), "USD")
    eps_pts, eps_restated = _concept_series(facts, _EPS_TAGS, "USD/shares")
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
        # Only flag a revision to a figure we actually put on screen. Scoping this tightly is
        # what keeps the marker meaningful: a company's full history is full of benign
        # re-statements -- above all retroactive split adjustments, which rewrite every past
        # EPS (Apple's 2020 4-for-1 turns a filed 2.55 into 0.64) without anything being wrong.
        # Superseding those is right; captioning them "restated" is not.
        "restated": {
            "rev": _restatements_for(rev_restated, {t["end"] for t in trend}),
            "eps": _restatements_for(eps_restated, {eps["end"]} if eps else set()),
        },
    }
    # A row is only useful if at least one primary metric came back.
    if not any(out[k] is not None for k in ("rev", "netIncome", "eps", "shares")):
        return {}
    return out


# --- recent filings (news feed + detail-panel list) ----------------------------------------

def _archive_url(cik: str, accn: str, doc: str) -> str:
    return f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"


# ticker -> CIK whose /Archives folder actually holds the documents. Usually the ticker's own
# CIK, but a company mid-CIK-migration breaks that: XOM's ticker maps to a new alias entity
# (2115436) that files nothing itself, while every XOM document still lives under registrant
# 34088 -- so a URL built from the alias 404s. Resolved lazily and cached per process.
_ARCHIVE_CIK: dict[str, str] = {}


def _archive_cik(ticker: str, cik: str, accessions: list[str]) -> str:
    """The CIK under which this company's filing documents are stored on www.sec.gov/Archives.

    A real filer's folder holds every one of its documents -- including those an agent submitted
    under a different accession prefix -- so the ticker's own CIK is right in the common case.
    The exception is an alias entity whose CIK never appears as an accession prefix (it files
    nothing): its documents live under the true registrant, and the alias 404s. Detect that by
    the CIK's absence from its own filings' prefixes, then resolve the registrant via EDGAR's
    10-K filer lookup, falling back to the most common accession prefix, then the original CIK.
    """
    key = ticker.upper()
    prefixes = [str(int(a[:10])) for a in accessions if a[:10].isdigit()]
    # No filings to judge by, or the entity self-files (its CIK owns the folder): unchanged.
    if not prefixes or str(int(cik)) in prefixes:
        return cik
    if key in _ARCHIVE_CIK:
        return _ARCHIVE_CIK[key]
    resolved = _edgar_cik_by_ticker(ticker) or Counter(prefixes).most_common(1)[0][0]
    _ARCHIVE_CIK[key] = resolved or cik
    log.info("SEC archive CIK for %s: ticker maps to %s but documents live under %s",
             key, int(cik), int(_ARCHIVE_CIK[key]))
    return _ARCHIVE_CIK[key]


# The 8-K item code is the difference between "AAPL filed an 8-K" (noise) and "AAPL is
# reporting earnings" / "AAPL's CFO just left" (signal). Only the codes worth a headline are
# named; anything else falls through as its bare number rather than being dropped, since an
# unlabelled item is still better than none.
_8K_ITEMS = {
    "1.01": "Material Agreement",
    "1.03": "Bankruptcy",
    "2.01": "Completion of Acquisition",
    "2.02": "Results of Operations",
    "2.05": "Exit/Disposal Costs",
    "3.01": "Listing/Delisting Notice",
    "4.01": "Auditor Change",
    "4.02": "Non-Reliance on Prior Financials",
    "5.02": "Director/Officer Change",
    "5.07": "Shareholder Vote Results",
    "7.01": "Reg FD Disclosure",
    "8.01": "Other Events",
}

# Forms worth guaranteeing per company, whatever else the filer has been submitting.
_KEY_FORMS = ("10-K", "10-Q", "8-K", "DEF 14A", "S-1")

_RECENT_MAX = 40


def _base_form(form: str) -> str:
    """'10-K/A' -> '10-K'. Amendments are the same document restated, not a new kind."""
    return form[:-2] if form.endswith("/A") else form


def _key_form_slot(form: str) -> str | None:
    """Which _KEY_FORMS bucket a form belongs to, ignoring the amendment suffix. 424B is a
    family (424B2, 424B3, ...) rather than one form, so it matches by prefix."""
    base = _base_form(form)
    if base.startswith("424B"):
        return "424B"
    return base if base in _KEY_FORMS else None


def _filing_row(cik: str, form: str, date: str, accn: str, doc: str,
                report_date: str, accepted: str, items: str, desc: str) -> dict:
    codes = [c.strip() for c in (items or "").split(",") if c.strip()]
    return {
        "form": form,
        "baseForm": _base_form(form),
        "isAmendment": form.endswith("/A"),
        "filingDate": date,
        # Second-precision; filingDate is only a day, so several filings share it. Ordering the
        # news feed by day alone shuffles same-day filings arbitrarily.
        "acceptedAt": accepted or None,
        "reportDate": report_date or None,
        "items": [{"code": c, "label": _8K_ITEMS.get(c)} for c in codes],
        "desc": desc or None,
        "accn": accn,
        "primaryDocument": doc,
        "url": _archive_url(cik, accn, doc) if doc else
               f"{_WWW}/cgi-bin/browse-edgar?action=getcompany&CIK={cik}",
    }


def _company_meta(data: dict) -> dict:
    """Company profile carried by the same submissions.json we fetch for filings -- free.

    sicDescription is the regulator's own industry label (config.UNIVERSE's sector is our
    hardcoded guess); fiscalYearEnd is what explains an off-calendar quarter, e.g. Apple's
    0926 means its Q1 is not the calendar Q1.
    """
    return {
        "name": data.get("name"),
        "sic": data.get("sic"),
        "sicDescription": data.get("sicDescription"),
        "fiscalYearEnd": data.get("fiscalYearEnd"),
        "category": data.get("category"),
        "entityType": data.get("entityType"),
        "exchanges": data.get("exchanges") or [],
        "stateOfIncorporation": data.get("stateOfIncorporation"),
        "formerNames": [n.get("name") for n in (data.get("formerNames") or []) if n.get("name")],
        "hasInsiderFilings": bool(data.get("insiderTransactionForIssuerExists")),
    }


def fetch_recent_filings(ticker: str) -> dict:
    """One company's filing history and profile, from a single submissions.json request.

    Returns {filings, keyForms, meta}:
      * filings  -- newest ~40 of any form, for the news feed and detail list (the Form 4
                    subset drives insider activity).
      * keyForms -- newest 10-K/10-Q/8-K/DEF 14A/S-1/424B, guaranteed even when it falls
                    outside that window. A heavy filer (JPM submits constantly) can push its
                    10-K well past the newest 40, so scanning only the feed silently loses
                    the annual report.
      * meta     -- company profile, already in this response; see _company_meta.

    Empty dict when there is no CIK or no data.
    """
    cik = _cik(ticker)
    if not cik:
        return {}
    data = _get(f"{_SEC}/submissions/CIK{cik}.json")
    # Every entity's submissions record lists the tickers it trades under, so this response
    # can confirm its own mapping for free. Ours being absent means company_tickers.json put
    # us on the wrong entity (see _repair_cik) -- worth catching here as well as in
    # fetch_company_facts, because the two sweeps run concurrently and whichever notices
    # first spares the other a day of serving the wrong company's filings.
    if isinstance(data, dict) and ticker.upper() not in {
            str(x).upper() for x in (data.get("tickers") or [])}:
        fixed = _repair_cik(ticker, cik)
        if fixed != cik:
            data = _get(f"{_SEC}/submissions/CIK{fixed}.json") or data
    if not isinstance(data, dict):
        return {}
    recent = ((data.get("filings") or {}).get("recent")) or {}
    forms = recent.get("form") or []

    def col(name):
        # Every column in filings.recent is a parallel array; short/missing ones are padded so
        # a filer that omits one (items is often absent) doesn't truncate the zip.
        vals = recent.get(name) or []
        return list(vals) + [""] * (len(forms) - len(vals))

    # The folder CIK for archive URLs is resolved from the accession numbers, not assumed to be
    # the ticker's mapped CIK -- an alias entity (e.g. XOM -> 2115436) would otherwise 404 every
    # document link. See _archive_cik.
    archive_cik = _archive_cik(ticker, cik, recent.get("accessionNumber") or [])

    rows = [
        _filing_row(archive_cik, form, date, accn, doc, rdate, acc, items, desc)
        for form, date, accn, doc, rdate, acc, items, desc in zip(
            forms, col("filingDate"), col("accessionNumber"), col("primaryDocument"),
            col("reportDate"), col("acceptanceDateTime"), col("items"),
            col("primaryDocDescription"))
    ]

    # filings.recent is already newest-first; scan it in order so the first hit per slot wins.
    # An amendment supersedes the form it amends, and being newer it is seen first anyway.
    key_forms: dict[str, dict] = {}
    for r in rows:
        slot = _key_form_slot(r["form"])
        if slot and slot not in key_forms:
            key_forms[slot] = r

    return {"filings": rows[:_RECENT_MAX], "keyForms": key_forms, "meta": _company_meta(data)}


def _submissions_for(ticker: str) -> dict:
    """The daily sweep's submissions payload for a ticker, fetched fresh if the sweep hasn't
    reached it yet. The on-demand parsers below all start from a filing, so they share this."""
    from server.cache import cache  # local import avoids a cycle at module load
    cached = (cache.get("sec:filings") or {}).get(ticker.upper())
    if isinstance(cached, dict) and cached.get("filings"):
        return cached
    return fetch_recent_filings(ticker) or {}


def _filings_for(ticker: str) -> list[dict]:
    return _submissions_for(ticker).get("filings") or []


def _key_form(ticker: str, *slots: str) -> dict | None:
    """Newest filing for the first of `slots` the company actually has (e.g. 10-K, else 10-Q)."""
    key_forms = _submissions_for(ticker).get("keyForms") or {}
    for slot in slots:
        if key_forms.get(slot):
            return key_forms[slot]
    return None


def _accn_dir(cik: str, accn: str) -> str:
    return f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}"


# --- filing full text, for the copilot's RAG layer (server/rag_index.py) --------------------

# _text (below) collapses every tag to a space, which is right for a small fragment but
# destroys paragraph structure -- and rag_index chunks on blank lines. These preserve block
# boundaries: script/style content is dropped, block-close tags and <br> become blank lines,
# then the remaining inline tags collapse to spaces.
_SCRIPT_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_BLOCK_RE = re.compile(r"(?i)</(p|div|h[1-6]|li|tr|table|section|article|header|footer)>|<br\s*/?>")
_WS_LINE_RE = re.compile(r"[ \t]+")
_BLANKS_RE = re.compile(r"\n{3,}")


def _filing_to_text(html: str) -> str:
    """Block-aware HTML -> plain text for embedding. Keeps paragraph breaks so rag_index can
    split a filing on them; collapses inline whitespace so a vector is not dominated by the
    layout of the original document."""
    html = _SCRIPT_RE.sub(" ", html)
    html = _BLOCK_RE.sub("\n\n", html)
    text = unescape(_TAG_RE.sub(" ", html)).replace("\xa0", " ")
    lines = [_WS_LINE_RE.sub(" ", ln).strip() for ln in text.split("\n")]
    return _BLANKS_RE.sub("\n\n", "\n".join(lines)).strip()


def rag_filing_docs(ticker: str, forms) -> list[dict]:
    """The newest filing of each requested form (e.g. 10-K, 10-Q) as
    [{accession, form, filed, cik, doc}], for rag_index to fetch and embed. Reuses the same
    keyForms map the detail panel uses, so RAG and the UI point at the same filing. Empty when
    the company has no CIK or none of those forms."""
    cik = _cik(ticker)
    if not cik:
        return []
    key_forms = _submissions_for(ticker).get("keyForms") or {}
    # Same archive-CIK resolution the UI links use, so RAG fetches from the folder that exists.
    archive_cik = _archive_cik(ticker, cik, [r["accn"] for r in key_forms.values()])
    out = []
    for form in forms:
        row = key_forms.get(form)
        if row and row.get("primaryDocument"):
            out.append({"accession": row["accn"], "form": row["form"],
                        "filed": row["filingDate"], "cik": archive_cik,
                        "doc": row["primaryDocument"]})
    return out


def rag_filing_text(doc: dict) -> str:
    """Fetch one filing's primary document and return it as plain text. `doc` is a row from
    rag_filing_docs. Empty string on any fetch failure -- rag_index treats that as 'nothing to
    embed for this filing' rather than an error."""
    html = _get(_archive_url(doc["cik"], doc["accession"], doc["doc"]), json=False)
    if not html:
        return ""
    return _filing_to_text(html)


# --- segment revenue (as-filed, from the rendered statements) -------------------------------

# companyfacts is dimensionless -- every datapoint is start/end/val/accn/fy/fp/form/filed/frame
# with no segment axis -- so revenue by product or geography cannot come from the XBRL API at
# all. It has to be read out of the filing. Rather than resolve dimensions against contexts in
# the multi-MB inline-XBRL instance, we use the statements SEC has already rendered: every
# filing ships a FilingSummary.xml indexing small per-statement R#.htm tables, and the
# disaggregation table is one ~20KB fetch away. Same numbers, a fraction of the work.
_SEG_REPORT_RE = re.compile(r"disaggregat|segment|geograph", re.I)
# Every topic appears three times in FilingSummary -- as the prose Note, as its Tables, and as
# the Details that actually hold the numbers. MenuCategory says which is which, so the choice
# is structural rather than a guess at the title. "Narrative (Details)" is prose despite the
# category, and the reports below are real tables of the wrong thing (assets, reconciliations).
_SEG_REJECT_RE = re.compile(
    r"narrative|additional info|long-lived|reconcil|unearned revenue|deferred revenue"
    r"|identifiable assets|total assets", re.I)
# Rank the surviving Details reports: the product/service split is the one worth showing, then
# anything revenue-shaped, then a bare segment table.
_SEG_SCORE = ((re.compile(r"disaggregat", re.I), 3),
              (re.compile(r"revenue|net sales", re.I), 2),
              (re.compile(r"segment", re.I), 1))
_SCALE_RE = re.compile(r"\$?\s*in\s+(thousand|million|billion)s?", re.I)
_SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_NUM_RE = re.compile(r"^\(?\$?\s*-?[\d,]+(?:\.\d+)?\)?$")
# R-file column headers are period end-dates, always rendered "Sep. 27, 2025".
_DATE_RE = re.compile(r"^[A-Z][a-z]{2}\.?\s+\d{1,2},\s+\d{4}$")

_SEG_MAX_ROWS = 24


# A segment is a business ("iPhone", "Intelligent Cloud"). These are the things that sit in the
# same column and are not: period captions, table furniture, and XBRL's own bracketed labels.
_NOT_SEGMENT_RE = re.compile(
    r"^\W*$|\[|table continued|months ended|year ended|fiscal year|^total$|^\d|:$"
    r"|^see |^\(|footnote", re.I)


def _is_segment_name(label: str) -> bool:
    return bool(label) and len(label) <= 60 and not _NOT_SEGMENT_RE.search(label) \
        and not _DATE_RE.match(label)


def _segment_label(label: str) -> str:
    """A cell sitting on several XBRL axes renders every member, pipe-separated ("Walmart U.S. |
    Operating Segments"). Only the leading member names the business; the rest is the axis it
    was reported on."""
    return label.split("|")[0].strip()


def _text(html_fragment: str) -> str:
    return unescape(_TAG_RE.sub(" ", html_fragment)).replace("\xa0", " ").strip()


def _num(cell: str) -> float | None:
    """Parse an R-file money cell. Accounting negatives are parenthesised, not signed."""
    c = cell.strip()
    if not c or not _NUM_RE.match(c):
        return None
    neg = c.startswith("(") and c.endswith(")")
    c = c.strip("()").replace("$", "").replace(",", "").strip()
    try:
        v = float(c)
    except ValueError:
        return None
    return -v if neg else v


def _segment_report_url(cik: str, accn: str) -> str | None:
    """Find the rendered disaggregation/segment table in a filing's report index."""
    xml = _get(f"{_accn_dir(cik, accn)}/FilingSummary.xml", json=False)
    if not xml:
        return None
    try:
        root = ElementTree.fromstring(xml)
    except Exception:
        return None
    best, best_score = None, 0
    for rep in root.findall(".//Report"):
        short = (rep.findtext("ShortName") or "")
        fname = (rep.findtext("HtmlFileName") or "").strip()
        if not fname or (rep.findtext("MenuCategory") or "") != "Details":
            continue
        if not _SEG_REPORT_RE.search(short) or _SEG_REJECT_RE.search(short):
            continue
        score = next((s for pat, s in _SEG_SCORE if pat.search(short)), 0)
        if score > best_score:
            best, best_score = f"{_accn_dir(cik, accn)}/{fname}", score
    return best


def _parse_segment_table(html: str) -> dict:
    """Read an R-file table into {periods, scale, rows}.

    Layout: a header row of period end-dates, then for each segment a bare label row followed
    by its value row(s). The label carries no values and the values carry no label, so the
    segment name has to be held across rows rather than read off one.
    """
    scale = 1.0
    m = _SCALE_RE.search(_text(html[:4000]))
    if m:
        # The table header states the unit once ("$ in Millions"); the cells are bare numbers.
        # Miss it and every figure is out by a factor of a million.
        scale = _SCALES[m.group(1).lower()]

    periods: list[str] = []
    rows: list[dict] = []
    current: str | None = None

    for raw in _ROW_RE.findall(html):
        cells = [_text(c) for c in _CELL_RE.findall(raw)]
        cells = [c for c in cells if c]
        if not cells:
            continue
        values = [_num(c) for c in cells[1:]]
        has_values = any(v is not None for v in values)

        # The header spans two rows -- a colspan caption ("12 Months Ended") above the actual
        # column dates -- so the dates are what we key on, not row position. Being an
        # all-dates row it also has no label column, unlike every row beneath it.
        if not periods and all(_DATE_RE.match(c) for c in cells):
            periods = cells
            continue
        if not has_values:
            label = cells[0]
            # A bare label row is either a segment name or boilerplate ("... [Line Items]").
            if len(cells) == 1 and _is_segment_name(label):
                current = _segment_label(label)
            continue
        if current and re.search(r"net sales|revenue|total", cells[0], re.I):
            vals = [v * scale if v is not None else None for v in values]
            if any(v for v in vals):  # a segment reported as all-zero/None is a parse miss
                rows.append({"segment": current, "values": vals})
            current = None

    # A name seen twice means we latched onto a caption that repeats down the table rather than
    # a business, so the row after it is the same figure again -- keep the first, drop the echo.
    deduped, seen = [], set()
    for r in rows:
        if r["segment"] not in seen:
            seen.add(r["segment"])
            deduped.append(r)
    return {"periods": periods, "rows": deduped[:_SEG_MAX_ROWS]}


def fetch_segments(ticker: str) -> dict:
    """Revenue broken out by product/service or geography, from the newest 10-K (else 10-Q).

    On-demand, not swept: it costs two requests and only changes quarterly. Returns {} when
    the filer has no matching rendered report -- coverage is inherently partial, since filers
    name and shape these statements however they like. (The fallback for a miss would be
    resolving dimensions in the raw inline-XBRL instance; not worth it for the tail.)
    """
    cik = _cik(ticker)
    if not cik:
        return {}
    filing = _key_form(ticker, "10-K", "10-Q")
    if not filing:
        return {}
    url = _segment_report_url(cik, filing["accn"])
    if not url:
        return {}
    html = _get(url, json=False)
    if not html:
        return {}
    out = _parse_segment_table(html)
    if not out.get("rows"):
        return {}
    out["form"] = filing["form"]
    out["filingDate"] = filing.get("filingDate")
    out["url"] = filing.get("url")
    return out


# --- subsidiaries (Exhibit 21 of the 10-K) -------------------------------------------------

# The accession's index.json lists filenames but types them by icon ("text.gif"), so it cannot
# tell an exhibit apart from the filing. The index-headers document carries the real SGML
# <TYPE>/<FILENAME> pairs -- but escaped, as &lt;TYPE&gt;, because it renders the header as
# visible text. It has to be unescaped before matching or nothing is found.
_EX21_DOC_RE = re.compile(
    r"<TYPE>(EX-21[^\s<]*).*?<FILENAME>\s*([^\s<]+)", re.S | re.I)
_EX21_MAX = 60
_JURIS_RE = re.compile(r"^[A-Za-z .,'()\-/&]+$")


def _exhibit21_url(cik: str, accn: str) -> str | None:
    txt = _get(f"{_accn_dir(cik, accn)}/{accn}-index-headers.html", json=False)
    if not txt:
        return None
    m = _EX21_DOC_RE.search(unescape(txt))
    return f"{_accn_dir(cik, accn)}/{m.group(2)}" if m else None


def _parse_exhibit21(html: str) -> list[dict]:
    """Pull subsidiary name/jurisdiction pairs out of an Ex-21.

    There is no schema here -- Ex-21 is prose, and filers render it as a two-column table, a
    three-column table, or a plain list. We only trust the table shape, and only when a row
    looks like (name, jurisdiction); anything else returns nothing rather than inventing rows.
    """
    out = []
    for raw in _ROW_RE.findall(html):
        cells = [_text(c) for c in _CELL_RE.findall(raw)]
        cells = [c for c in cells if c]
        if len(cells) < 2:
            continue
        name, juris = cells[0], cells[1]
        if len(name) < 2 or len(name) > 120 or _NUM_RE.match(name):
            continue
        if re.search(r"subsidiar|jurisdiction|entity|name of", name, re.I):
            continue  # header row
        if not _JURIS_RE.match(juris) or len(juris) > 60:
            continue
        out.append({"name": name, "jurisdiction": juris})
        if len(out) >= _EX21_MAX:
            break
    return out


def fetch_exhibit21(ticker: str) -> list[dict]:
    """Subsidiaries from the newest 10-K's Exhibit 21. On-demand; [] when absent or
    unparseable (many filers' exhibits are free text, which we deliberately do not guess at)."""
    cik = _cik(ticker)
    if not cik:
        return []
    filing = _key_form(ticker, "10-K")
    if not filing:
        return []
    url = _exhibit21_url(cik, filing["accn"])
    if not url:
        return []
    html = _get(url, json=False)
    return _parse_exhibit21(html) if html else []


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
    form4s = [f for f in _filings_for(ticker) if f.get("form") == "4"][:limit]

    out = []
    for f in form4s:
        xml_text = _form4_xml(cik, f["accn"], f.get("primaryDocument") or "")
        if xml_text:
            for row in _parse_form4(xml_text, f.get("filingDate", "")):
                row["link"] = f["url"]
                out.append(row)
        time.sleep(0.12)  # stay comfortably under the 10 req/sec cap on this burst path
    return out


def memoized(key: str, ticker: str, fetch):
    """Parse-once-per-ticker for the on-demand SEC surfaces.

    Segments and Ex-21 each cost two requests and a parse, and neither changes more than
    quarterly -- but they hang off a filing, so they cannot ride the daily sweep without adding
    ~2000 requests/day for companies nobody opens. Filling a cache dict lazily instead means
    only the first view of a ticker pays, and the sweep's request count is untouched.

    A miss is cached too: a filer whose exhibit we cannot parse will not become parseable on a
    retry, and re-deriving that on every panel open is the expensive way to learn nothing.

    Lives here rather than in routers/sec.py because the copilot's get_sec_detail tool needs
    the same memoization. Two copies would mean a ticker fetched through the panel is fetched
    again through the copilot -- the duplicated network cost this function exists to avoid.
    """
    store = cache.get(key)
    if not isinstance(store, dict):
        store = {}
        cache.set(key, store)
    if ticker not in store:
        store[ticker] = fetch(ticker)
    return store[ticker]
