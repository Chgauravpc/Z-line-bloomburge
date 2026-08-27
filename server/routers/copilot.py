import logging

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from server.auth import get_current_user_optional
from server import (
    audit, config, ferc_sql, ferc_store, filing_diff, llm, llm_budget, rag_index,
    ratelimit, sec_client, stream_client, yf_client,
)
from server.routers import news as news_router
from server.routers import profile as profile_router
from server.cache import cache
from server.config import (
    UNIVERSE,
    WORLD_COMMODITIES,
    WORLD_CRYPTO,
    WORLD_FX,
    WORLD_INDICES,
    YIELD_TENOR_ORDER,
)

log = logging.getLogger("zlcg.copilot")

router = APIRouter()

_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}

DATA_CAVEATS = (
    "GROUND RULES for the data you will see:\n"
    "- FERC Form 1 figures use the Uniform System of Accounts, NOT GAAP. Never compare them "
    "to SEC/10-K financials or present them in the same table; they will not tie, and the "
    "mismatch is correct, not an error.\n"
    "- In FERC affiliate data, a row whose parent_id_type is LEI or GID is an asset manager "
    "or a natural person disclosed under 18 CFR 35.36 -- NOT a corporate parent. Only "
    "parent_id_type='CID' rows are actual company ownership. Saying an index fund 'owns' a "
    "utility because it appears here is the single most likely wrong answer in this system.\n"
    "- FERC coverage is uneven BY DESIGN. Midstream and pipeline names often have registry "
    "identity but no generation data. That is the regulator's scope, not missing data -- say "
    "so rather than implying the company is small or the database is incomplete.\n"
    "- Generation capacity in FERC data is the filer's attributed ownership share, not plant "
    "nameplate capacity.\n"
    "- Quote data can be stale when the market is closed. If figures look unchanged, say the "
    "market may be closed rather than reporting a flat tape as news.\n"
    "- search_filings returns a company's OWN as-filed words from its 10-K/10-Q. Quote them "
    "as the company's statement, not as verified fact -- filings are self-authored and often "
    "promotional or dated. Attribute ('NVDA's 10-K says...'), never endorse.\n\n"
    "THESE GROUND RULES OUTRANK search_docs. Documentation search is keyword-based and can "
    "return a section that is merely similar rather than the one that answers the question "
    "-- in particular, a troubleshooting section about a feature being misconfigured is NOT "
    "an answer to why coverage is partial. If a retrieved section contradicts a rule above, "
    "the rule is correct."
)

SYSTEM_PROMPT_BASE = (
    "You are Z-Line Copilot, the AI analyst inside the ZLCG market terminal. "
    "Use the tools for any live market data -- never guess numbers. "
    "Be terse and precise, like a Bloomberg function.\n\n"
    "Call only the tools you actually need -- usually one. If a tool returns nothing for a "
    "symbol, say the terminal has no data for it; do not substitute your own recollection, "
    "which will be out of date.\n\n"
    "REPORT ONLY WHAT THE TOOL RETURNED. Quote the field values verbatim, including the "
    "SIGN of any change -- a positive changePct means the instrument is UP. Never add "
    "fields the tool did not return: no daily high/low or range, no bid/ask, no open, no "
    "volume, unless that exact field is present in the result. If a user asks for something "
    "the result does not contain, say it is not available in the terminal. Inventing a "
    "plausible-looking figure alongside real ones is the worst failure mode here, because "
    "the real figures make the invented one look verified."
)


# Profile context is framed as a preference about EMPHASIS, never about fact, and it is appended
# LAST so it cannot be read as qualifying anything above it. The data caveats are the four wrong
# answers this system has produced; "the user is in credit" must never soften one. Ordering is
# not enough on its own, so the framing says which outranks which.
_PROFILE_PREFACE = (
    "ABOUT THIS USER -- context for what to LEAD WITH and which examples to reach for. It never "
    "changes what is true, and it never relaxes the ground rules above. If it conflicts with a "
    "caveat, the caveat wins."
)


def _build_system_prompt(profile_lines: list[str] | None = None) -> str:
    parts = [SYSTEM_PROMPT_BASE, DATA_CAVEATS]

    if config.FERC_ENABLED:
        brief = ferc_store.ferc_schema_brief()
        if brief:
            parts.append(brief)

    # Default None rather than [] so an unpersonalised prompt is byte-identical to the one this
    # function returned before profiles existed -- which is what makes "a user who set nothing
    # sees no change" a property of the code rather than a claim in a commit message.
    if profile_lines:
        parts.append(_PROFILE_PREFACE + "\n" + "\n".join(profile_lines))

    return "\n\n".join(parts)


SYSTEM_PROMPT = SYSTEM_PROMPT_BASE


class Turn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    question: str
    history: list[Turn] = []
    context: str | None = None


def get_quote(ticker: str) -> str:
    """Get live market data for a ticker symbol, e.g. AAPL. Returns price, change, volume,
    market cap, P/E ratio, dividend yield, 52-week high and low, beta, reported EPS, the
    SEC's as-filed EPS, trailing-twelve-month EPS, and an earnings calendar date --
    eDatePast marks whether that date is upcoming or already reported -- where available."""
    t = ticker.upper()
    q = (stream_client.merged_quotes() or {}).get(t) or {}
    f = (cache.get("fundamentals") or {}).get(t) or {}
    e = (cache.get("earnings") or {}).get(t) or {}
    sf = (cache.get("sec:facts") or {}).get(t) or {}
    meta = _UNIVERSE_BY_TICKER.get(t)

    if not (q or f or meta):
        return "no data for this ticker"

    out = {
        "ticker": t,
        "name": meta[0] if meta else None,
        "sector": meta[1] if meta else None,
        "price": q.get("p"),
        "change": q.get("chg"),
        "volume": q.get("vol"),
        "marketCapB": f.get("mc"),
        "peRatio": f.get("pe"),
        "dividendYieldPct": f.get("div"),
        "high52w": f.get("hi52"),
        "low52w": f.get("lo52"),
        "beta": f.get("beta"),
        # `eps` is the yfinance-reported figure tied to `nextEarningsDate` -- None for a future
        # date, never filled in from SEC data. `epsFiled` is the SEC's latest as-filed quarterly
        # figure, a different period, kept separate so it can never stand in for a print that has
        # not happened yet. Same split as /api/universe (D3) -- the panel and this tool must not
        # be able to disagree about which figure is which.
        "eps": e.get("eps"),
        "epsFiled": sf.get("eps"),
        "epsTTM": sf.get("epsTTM"),
        "revenueUSD": sf.get("rev"),
        "nextEarningsDate": e.get("eDate"),
        # A misnomer without this: fetch_earnings only ever populates `eps` in the past-date
        # branch, so whenever `eps` is present, nextEarningsDate is NOT upcoming -- it is the
        # most recently reported date. UniverseItem carries eDatePast for the same reason; this
        # tool needs it too, or a model reading "nextEarningsDate" beside a real EPS print has
        # no way to know the date already happened.
        "eDatePast": e.get("eDatePast") if e.get("eDate") is not None else None,
    }
    out.update(_eps_basis_note(sf, out))
    return str({k: v for k, v in out.items() if v is not None})


def _eps_basis_note(sf: dict, out: dict) -> dict:
    """Tell the model what period each EPS figure covers, in words, beside the figures.

    The panel handed 2.02 and 8.71 to the model as two bare numbers, which is the same confusion
    the product review raised about the human-facing panel -- aimed at a reader that will restate
    it confidently and cite nothing. The free model is already documented as inventing plausible
    detail beside real tool data; two unlabelled earnings figures is an invitation.

    Prose rather than a nested provenance object on purpose. This return value is stringified
    into a tool result the model reads as text, so a `{"basis": "ltm"}` buried in a dict is
    another token to be paraphrased. A sentence naming the period cannot be misread as a third
    figure.

    Says nothing it does not know: a basis absent from the payload -- which since the flow-basis
    fix means a duration this system cannot name -- produces no note for that figure rather than
    a guessed one.
    """
    src = sf.get("sources") or {}
    notes = {}

    eps_basis = (src.get("eps") or {}).get("basis")
    eps_end = (src.get("eps") or {}).get("end")
    if out.get("epsFiled") is not None and eps_basis:
        period = {"quarterly": "one fiscal quarter", "annual": "one fiscal year"}.get(
            eps_basis, eps_basis)
        notes["epsFiledBasis"] = (f"as-filed with the SEC, covering {period}"
                                  + (f", ended {eps_end}" if eps_end else ""))

    ttm = src.get("epsTTM") or {}
    if out.get("epsTTM") is not None and ttm.get("basis"):
        if ttm["basis"] == "ltm":
            notes["epsTTMBasis"] = ("four contiguous quarters summed"
                                    + (f", ended {ttm['end']}" if ttm.get("end") else ""))
        else:
            notes["epsTTMBasis"] = (
                "NOT a trailing twelve months -- the filer's quarters do not support one, so "
                "this is the latest fiscal year"
                + (f", ended {ttm['end']}" if ttm.get("end") else ""))

    if "epsFiledBasis" in notes and "epsTTMBasis" in notes:
        notes["epsComparability"] = (
            "epsFiled and epsTTM cover DIFFERENT periods and are not a beat/miss pair; do not "
            "subtract or compare them without saying which period each covers")

    if out.get("eps") is not None and out.get("epsFiled") is not None:
        notes["epsVsEpsFiled"] = (
            "eps is the reported print for nextEarningsDate (eDatePast=True there, since eps "
            "is only ever populated for an already-reported date); epsFiled is the SEC's "
            "latest as-filed quarterly figure and may be a different period -- they are not "
            "interchangeable")

    return notes


def get_macro() -> str:
    """Get the current macro backdrop: the full US Treasury yield curve (1M, 3M, 6M, 1Y, 2Y,
    5Y, 10Y, 20Y, 30Y), the 2s10s spread in basis points, VIX, the dollar index, the fed
    funds rate, PCE inflation, unemployment, and GDP growth. Call this for any question
    about rates, the yield curve, inflation, the economy, volatility, the dollar, or overall
    market conditions."""
    out: dict = {}

    curve = {t: cache.get(f"yield:{t}") for t in YIELD_TENOR_ORDER}
    curve = {t: v for t, v in curve.items() if v is not None}
    if curve:
        out["treasuryYieldsPct"] = curve

    for label, key in (
        ("spread2s10sBps", "macro:2/10 SPREAD"),
        ("vix", "vix"),
        ("dollarIndexDXY", "dxy"),
        ("fedFundsRatePct", "macro:FED FUNDS"),
        ("pceInflationYoYPct", "macro:PCE INFL"),
        ("unemploymentRatePct", "macro:UNEMPLOY"),
        ("gdpGrowthQoQPct", "macro:GDP Q/Q"),
    ):
        val = cache.get(key)
        if val is not None:
            out[label] = val

    if not out:
        return "no macro data loaded yet -- the econ refresh may not have run"
    return str(out)


def get_world() -> str:
    """Get global market levels: major stock indices worldwide (S&P 500, Dow, Nasdaq,
    Russell, FTSE, DAX, CAC, Nikkei, Hang Seng, Shanghai, ASX), foreign exchange rates,
    commodities (WTI and Brent crude, gold, silver, natural gas, copper), and major
    cryptocurrencies. Each returns its level and percent change. Call this for questions
    about world markets, overseas trading, currencies, commodities, oil, gold, or crypto."""
    quotes = cache.get("world") or {}
    if not quotes:
        return "no world market data loaded yet -- the world refresh may not have run"

    def section(pairs):
        return {
            name: {"level": q["v"], "changePct": q["c"]}
            for name, sym in pairs
            if (q := quotes.get(sym))
        }

    out = {
        "indices": section(WORLD_INDICES),
        "fx": section(WORLD_FX),
        "commodities": section(WORLD_COMMODITIES),
        "crypto": section(WORLD_CRYPTO),
    }
    return str({k: v for k, v in out.items() if v})


def get_news(ticker: str | None = None) -> str:
    """Get recent news headlines. Pass a ticker symbol for that company's news plus its
    recent SEC filings; omit it for the broad market wire and today's biggest movers.
    Returns headlines with their source and publication date. Call this for any question
    about what is happening, recent events, why a stock moved, or market sentiment."""
    if ticker:
        t = ticker.upper()
        items = [n for n in (cache.get("news:ticker") or []) if t in (n.get("tickers") or [])]
        filings = [f for f in news_router._sec_filing_items() if t in f["tickers"]]
        items = items + filings
        if not items:
            return f"no recent news or filings for {t}"
    else:
        items = list(cache.get("news:wire") or [])
        if not items:
            return "no wire headlines loaded yet -- the news refresh may not have run"

    items.sort(key=lambda x: news_router.parse_pubdate(x.get("pubDate")) or news_router._MIN_DT,
               reverse=True)

    out: dict = {
        "headlines": [
            {"title": n["title"], "source": n["source"], "published": n.get("pubDate")}
            for n in items[:config.NEWS_TOOL_MAX]
        ]
    }

    if not ticker:
        quotes = stream_client.merged_quotes() or {}
        # Bound once with a walrus rather than three lookups of the same key. Identical values
        # and identical filtering -- it also lets the None check narrow the type, which two
        # separate .get() calls cannot do.
        movers = [(t, chg) for t, q in quotes.items()
                  if (chg := q.get("chg")) is not None and abs(chg) >= config.ALERT_THRESHOLD_PCT]
        movers.sort(key=lambda x: abs(x[1]), reverse=True)
        if movers:
            out["biggestMoversPct"] = {t: chg for t, chg in movers[:config.MOVERS_TOOL_MAX]}

    return str(out)


def get_sec_detail(ticker: str, section: str) -> str:
    """Get detailed SEC EDGAR filing data for a company. Sections: 'filings' for recent
    filings and company profile, 'insider' for Form 4 insider buys and sells by officers
    and directors, 'segments' for revenue broken out by business segment, 'subsidiaries'
    for the Exhibit 21 list of subsidiary companies. Use get_quote instead for headline
    financials like revenue and EPS."""
    t = ticker.upper()

    if section == "filings":
        subs = (cache.get("sec:filings") or {}).get(t) or {}
        filings = subs.get("filings") or []
        if not filings and not subs.get("meta"):
            return f"no SEC filing data for {t}"
        meta = subs.get("meta") or {}
        return str({
            "company": meta.get("name"),
            "sic": meta.get("sicDescription"),
            "exchanges": meta.get("exchanges"),
            "stateOfIncorporation": meta.get("stateOfIncorporation"),
            "fiscalYearEnd": meta.get("fiscalYearEnd"),
            "recentFilings": [
                {"form": f.get("form"), "filed": f.get("filingDate"), "desc": f.get("desc")}
                for f in filings[:config.SEC_FILINGS_TOOL_MAX]
            ],
        })

    if section == "insider":
        rows = sec_client.fetch_insider_form4(t, config.SEC_INSIDER_MAX)
        if not rows:
            return f"no recent Form 4 insider transactions for {t}"
        return str({"insiderTransactions": rows})

    if section == "segments":
        seg = sec_client.memoized("sec:segments", t, sec_client.fetch_segments)
        if not seg:
            return (f"no segment breakdown available for {t} -- filers are not required to "
                    "present segments in a parseable form, so this is often absent")
        return str(seg)

    if section == "subsidiaries":
        subs21 = sec_client.memoized("sec:exhibit21", t, sec_client.fetch_exhibit21)
        if not subs21:
            return f"no Exhibit 21 subsidiary list available for {t}"
        return str({"subsidiaries": subs21[:config.SEC_SUBSIDIARIES_TOOL_MAX],
                    "totalCount": len(subs21)})

    return (f"unknown section '{section}' -- valid sections are: "
            "filings, insider, segments, subsidiaries")


def get_ferc_overview(ticker: str) -> str:
    """Get FERC regulatory data for a utility, pipeline, or energy company: its registered
    FERC entities, disclosed affiliates, market-based rate authorizations with docket
    numbers, generation fleet with capacity and fuel type, and FERC Form 1 annual
    financials. Only energy companies regulated by FERC have this data. Call this for
    questions about utilities, power plants, generation capacity, regulatory filings, rate
    authority, or who owns an energy company."""
    if not config.FERC_ENABLED:
        return "FERC data is disabled on this deployment"

    try:
        data = ferc_store.company_overview(ticker)
    except Exception as exc:
        log.warning("FERC overview failed for %s: %s", ticker, exc)
        return f"FERC lookup failed for {ticker.upper()}"

    if not data["entities"]:
        return (f"{ticker.upper()} has no FERC-registered entities. FERC regulates specific "
                "activities (interstate transmission, wholesale power sales, gas and oil "
                "pipelines), not companies generally, so most listed companies correctly "
                "have no FERC nexus.")

    fleet = data["genAssets"][:config.FERC_FLEET_TOOL_MAX]
    affiliates = data["affiliates"][:config.FERC_AFFILIATES_TOOL_MAX]

    out = {
        "ticker": data["ticker"],
        "fercEntities": [
            {"name": e["legal_name"], "cid": e["cid"], "program": e["program"]}
            for e in data["entities"][:config.FERC_ENTITIES_TOOL_MAX]
        ],
        "entityCount": len(data["entities"]),
        "disclosedAffiliates": [
            {"parent": a["parent_name"], "parentIdType": a["parent_id_type"],
             "subsidiary": a["child_name"], "relationship": a["relationship"]}
            for a in affiliates
        ],
        "affiliateCount": len(data["affiliates"]),
        "affiliateNote": ("parentIdType CID = corporate parent; LEI = institutional holder; "
                          "GID = natural person. Only CID rows indicate company ownership."),
    }

    if data["totalCapacityMw"] is not None:
        out["totalAttributedCapacityMw"] = round(data["totalCapacityMw"], 1)
    if fleet:
        out["generationFleet"] = [
            {"plant": g["asset_name"], "capacityMw": g["capacity_mw"],
             "fuel": g["fuel"], "region": g["region"]}
            for g in fleet
        ]
        out["fleetCount"] = len(data["genAssets"])
    if data["authorizations"]:
        out["rateAuthorizations"] = [
            {"docket": a["docket_no"], "effective": a["tariff_eff_date"],
             "status": a["category_status"], "region": a["region"]}
            for a in data["authorizations"][:config.FERC_AUTHS_TOOL_MAX]
        ]
    if data["form1"]:
        out["form1Annual"] = data["form1"][:config.FERC_FORM1_TOOL_MAX]
        out["form1Note"] = data["form1Note"]

    out["disclaimer"] = data["disclaimer"]
    out["asOf"] = data["asOf"]
    return str(out)


def get_history(ticker: str, period: str) -> str:
    """Get how a stock has performed over a period: starting and ending price, percent
    change, the high and low reached, and average volume. Valid periods are 1D, 5D, 1M, 3M,
    6M, YTD, 1Y, 5Y, MAX. Call this for questions about performance over time, whether a
    stock is up or down over a period, or its trading range."""
    t = ticker.upper()
    p = period.upper()
    if p not in config.PERIOD_MAP:
        return (f"unknown period '{period}' -- valid periods are: "
                f"{', '.join(config.PERIOD_MAP)}")

    summary = yf_client.history_summary(t, p)
    if summary is None:
        return f"no price history for {t} over {p}"
    return str(summary)


def search_docs(query: str) -> str:
    """Search this terminal's own engineering documentation to answer questions about how
    the system works: its data sources and where each number comes from, how often data
    refreshes, what the database schema means, known limitations and failure modes, and why
    things are built the way they are. Call this for questions about the terminal itself
    rather than about markets."""
    results = rag_index.search(query, kind="doc", top_k=config.DOCS_TOOL_MAX_SECTIONS)
    log.info("docs search: %r -> %s", query[:120],
             ", ".join(r["source"] for r in results) or "(no match)")

    if not results:
        return "no documentation section matches that query"

    return str({
        "sections": results,
        "note": "cite the source field when answering, e.g. (ARCHITECTURE.md#4. The cache)",
    })


def query_ferc_sql(sql: str) -> str:
    """Run a read-only SQL SELECT against the FERC database for questions that compare or
    rank across many companies, such as which utilities have the most gas capacity, or
    which companies hold authorizations in a region. The schema is given in the system
    prompt. Only SELECT is permitted, results are capped, and only the listed tables and
    views can be read. Use get_ferc_overview instead for a single named company."""
    if not config.FERC_ENABLED:
        return "FERC data is disabled on this deployment"

    try:
        rows = ferc_sql.run_query(sql)
    except ferc_sql.SqlRejected as exc:
        return f"query rejected: {exc}"
    except Exception as exc:
        log.warning("ferc sql failed unexpectedly: %s", exc)
        return "query failed -- check the schema in the system prompt"

    if not rows:
        return "query returned no rows"
    return str({"rowCount": len(rows), "rows": rows})


def search_filings(ticker: str, query: str) -> str:
    """Search the text of a company's recent SEC filings (its latest 10-K and 10-Q) for
    what it disclosed about a topic, e.g. 'data center demand', 'supply chain risk', 'stock
    buybacks'. Returns the most relevant passages with a citation to the form and filing
    date. Call this for questions about what a company SAID in its filings, its risk
    factors, strategy, or management discussion -- not for headline numbers, which
    get_quote and get_sec_detail already return."""
    results = rag_index.search_filings(ticker, query)
    if not results:
        return (f"no searchable filing text for {ticker.upper()} -- its recent 10-K/10-Q "
                "could not be retrieved")
    return str({
        "passages": results,
        "note": "these are the company's own as-filed words; cite the source and quote, "
                "do not endorse. e.g. (NVDA 10-K 2025-02-21)",
    })


def _record_answer(user, request, context: str | None, tools_used: list[str]) -> None:
    """One audit row per answered question (A7).

    Records what was asked ABOUT -- the panel in view and the tools that ran -- and never the
    question or the answer. `context` is a short panel name the frontend sends, not free text
    the user typed, so it is safe to store as-is; it is truncated regardless.
    """
    user_id, username = audit.identity(user)
    audit.record(
        "copilot_answered",
        user_id=user_id,
        username=username,
        ip=ratelimit.client_ip(request),
        detail=f"context={(context or 'none')[:60]}; tools={','.join(tools_used) or 'none'}",
    )


def _fit_sections(sections: list[dict]) -> tuple[list[dict], int]:
    """Sections that fit the tool-result budget, and how many were left out.

    Greedy over the already-significance-sorted list, so what survives is what changed most. The
    first section is always kept even if it alone exceeds the budget -- returning nothing at all
    would read as "no sections changed", which is the one thing this tool must never imply.
    """
    kept: list[dict] = []
    used = 0
    for s in sections:
        size = len(str(s))
        if kept and used + size > config.FILING_DIFF_COPILOT_MAX_CHARS:
            break
        kept.append(s)
        used += size
    return kept, len(sections) - len(kept)


def get_filing_changes(ticker: str, form: str = "10-K") -> str:
    """Compare a company's two most recent filings of the same form and report what changed
    between them, section by section (Business, Risk Factors, MD&A and the rest). Returns the
    sentences that were added, removed or reworded, computed by a text diff rather than by a
    model. Call this for 'what changed', 'what is new in the latest 10-K', 'did they add a
    risk factor' questions. It says plainly when a filer has only one filing of that form,
    which is NOT the same as nothing having changed."""
    t = ticker.upper().strip()
    if t not in _UNIVERSE_BY_TICKER:
        return f"{t} is not in this terminal's universe, so its filings are not fetched here"
    if form not in config.FILING_DIFF_FORMS:
        return f"form must be one of {list(config.FILING_DIFF_FORMS)}"

    result = filing_diff.build_diff(t, form)
    if not result["available"]:
        # Spelled out for the model because this is the one answer it is most likely to soften
        # into "no material changes", which would turn every outage into a reassuring finding.
        return str({
            "available": False,
            "reason": result["reason"],
            "note": "a comparison could NOT be made. Say so plainly. This is not a finding "
                    "that the filing is unchanged and must not be reported as one.",
        })

    changed = [s for s in result["sections"]
               if s["status"] not in ("unchanged", "reordered")]
    changed.sort(key=lambda s: -(s["counts"]["added"] + s["counts"]["removed"]
                                 + s["counts"]["edited"]))
    sections, dropped = _fit_sections(changed[:config.FILING_DIFF_COPILOT_MAX_SECTIONS])
    out = {
        "available": True,
        "comparing": result["comparing"],
        "sectionsChanged": result["sectionsChanged"],
        "sectionsCompared": result["sectionsCompared"],
        "sections": sections,
        # ONE terse clause, matching search_filings above, and that is a correctness
        # requirement rather than tidiness. Driven against the real model, the previous
        # three-sentence version was echoed VERBATIM as the closing line of the user's answer
        # -- so the reader was told to "quote it and cite the section and both filing dates",
        # which is an instruction to the model and nonsense addressed to a person. The longer
        # and more imperative a note, the more it reads to the model like prose worth
        # reproducing. The truncation caveat moved out entirely: every section already carries
        # a `truncated` boolean, so explaining it in prose was both redundant and echo-bait.
        "note": "as-filed text from a text diff; attribute to the filing and both dates, "
                "never endorse it",
    }
    if dropped:
        # Named rather than silent: a list capped for size that does not say so reads to the
        # model as the complete set of changed sections. One key, no prose -- the note above
        # stays one clause for the echo-bait reason it documents.
        out["sectionsOmittedForSize"] = dropped
    return str(out)


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_quote",
            "description": (
                "Get live market data for a ticker symbol, e.g. AAPL. Returns price, "
                "change, volume, market cap, P/E ratio, dividend yield, 52-week high and "
                "low, beta, reported EPS, the SEC's as-filed EPS, trailing-twelve-month "
                "EPS, and an earnings calendar date -- eDatePast marks whether that date "
                "is upcoming or already reported -- where available."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": "Ticker symbol, e.g. AAPL",
                    },
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_macro",
            "description": (
                "Get the current macro backdrop: the full US Treasury yield curve (1M, 3M, "
                "6M, 1Y, 2Y, 5Y, 10Y, 20Y, 30Y), the 2s10s spread in basis points, VIX, the "
                "dollar index, the fed funds rate, PCE inflation, unemployment, and GDP "
                "growth. Call this for any question about rates, the yield curve, inflation, "
                "the economy, volatility, the dollar, or overall market conditions."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_world",
            "description": (
                "Get global market levels: major stock indices worldwide (S&P 500, Dow, "
                "Nasdaq, Russell, FTSE, DAX, CAC, Nikkei, Hang Seng, Shanghai, ASX), foreign "
                "exchange rates, commodities (WTI and Brent crude, gold, silver, natural "
                "gas, copper), and major cryptocurrencies. Each returns its level and "
                "percent change. Call this for questions about world markets, overseas "
                "trading, currencies, commodities, oil, gold, or crypto."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_news",
            "description": (
                "Get recent news headlines. Pass a ticker symbol for that company's news "
                "plus its recent SEC filings; omit it for the broad market wire and today's "
                "biggest movers. Returns headlines with their source and publication date. "
                "Call this for any question about what is happening, recent events, why a "
                "stock moved, or market sentiment."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": "Optional ticker symbol, e.g. AAPL. Omit for the "
                                       "broad market wire.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sec_detail",
            "description": (
                "Get detailed SEC EDGAR filing data for a company. Sections: 'filings' for "
                "recent filings and company profile, 'insider' for Form 4 insider buys and "
                "sells by officers and directors, 'segments' for revenue broken out by "
                "business segment, 'subsidiaries' for the Exhibit 21 list of subsidiary "
                "companies. Use get_quote instead for headline financials like revenue and "
                "EPS."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": "Ticker symbol, e.g. AAPL",
                    },
                    "section": {
                        "type": "string",
                        "enum": ["filings", "insider", "segments", "subsidiaries"],
                        "description": "Which SEC surface to return",
                    },
                },
                "required": ["ticker", "section"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_history",
            "description": (
                "Get how a stock has performed over a period: starting and ending price, "
                "percent change, the high and low reached, and average volume. Valid "
                "periods are 1D, 5D, 1M, 3M, 6M, YTD, 1Y, 5Y, MAX. Call this for questions "
                "about performance over time, whether a stock is up or down over a period, "
                "or its trading range."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Ticker symbol, e.g. AAPL"},
                    "period": {
                        "type": "string",
                        "enum": list(config.PERIOD_MAP),
                        "description": "Lookback window",
                    },
                },
                "required": ["ticker", "period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_docs",
            "description": (
                "Search this terminal's own engineering documentation to answer questions "
                "about how the system works: its data sources and where each number comes "
                "from, how often data refreshes, what the database schema means, known "
                "limitations and failure modes, and why things are built the way they are. "
                "Call this for questions about the terminal itself rather than about "
                "markets."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What to look up, in a few words",
                    },
                },
                "required": ["query"],
            },
        },
    },
]

FERC_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_ferc_overview",
            "description": (
                "Get FERC regulatory data for a utility, pipeline, or energy company: its "
                "registered FERC entities, disclosed affiliates, market-based rate "
                "authorizations with docket numbers, generation fleet with capacity and "
                "fuel type, and FERC Form 1 annual financials. Only energy companies "
                "regulated by FERC have this data. Call this for questions about utilities, "
                "power plants, generation capacity, regulatory filings, rate authority, or "
                "who owns an energy company."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Ticker symbol, e.g. DUK"},
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_ferc_sql",
            "description": (
                "Run a read-only SQL SELECT against the FERC database for questions that "
                "compare or rank across many companies, such as which utilities have the "
                "most gas capacity, or which companies hold authorizations in a region. "
                "The schema is given in the system prompt. Only SELECT is permitted, "
                "results are capped, and only the listed tables and views can be read. Use "
                "get_ferc_overview instead for a single named company."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "A single SQLite SELECT statement. No comments, no "
                                       "semicolons, no DDL or DML.",
                    },
                },
                "required": ["sql"],
            },
        },
    },
]

SEC_FILING_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_filings",
            "description": (
                "Search the text of a company's recent SEC filings (its latest 10-K and "
                "10-Q) for what it disclosed about a topic, e.g. 'data center demand', "
                "'supply chain risk', 'stock buybacks'. Returns the most relevant passages "
                "with a citation to the form and filing date. Call this for questions about "
                "what a company SAID in its filings, its risk factors, strategy, or "
                "management discussion -- not for headline numbers, which get_quote and "
                "get_sec_detail already return."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Ticker symbol, e.g. NVDA"},
                    "query": {"type": "string",
                              "description": "The topic to search the filings for"},
                },
                "required": ["ticker", "query"],
            },
        },
    },
]

# Its own list, gated by its own flag, because the roster test asserts every DECLARED tool has
# an implementation -- advertising this one while ZLCG_FILING_DIFF_ENABLED is off would offer
# the model a tool that fails inside the loop as a string it has to interpret.
FILING_DIFF_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_filing_changes",
            "description": (
                "Compare a company's two most recent filings of the same form and report "
                "what changed between them, section by section (Business, Risk Factors, "
                "MD&A and the rest). Returns the sentences that were added, removed or "
                "reworded, computed by a text diff rather than by a model. Call this for "
                "'what changed', 'what is new in the latest 10-K', 'did they add a risk "
                "factor' questions. It says plainly when a filer has only one filing of "
                "that form, which is NOT the same as nothing having changed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Ticker symbol, e.g. NVDA"},
                    "form": {"type": "string", "enum": ["10-K", "10-Q"],
                             "description": "Which form to compare. Defaults to 10-K."},
                },
                "required": ["ticker"],
            },
        },
    },
]

_FILINGS_TOOL_ENABLED = sec_client.available()

if config.FERC_ENABLED:
    TOOL_SCHEMAS = TOOL_SCHEMAS + FERC_TOOL_SCHEMAS
if _FILINGS_TOOL_ENABLED:
    TOOL_SCHEMAS = TOOL_SCHEMAS + SEC_FILING_TOOL_SCHEMAS
    if config.FILING_DIFF_ENABLED:
        TOOL_SCHEMAS = TOOL_SCHEMAS + FILING_DIFF_TOOL_SCHEMAS

TOOL_FNS = {
    "get_quote": get_quote,
    "get_macro": get_macro,
    "get_world": get_world,
    "get_news": get_news,
    "get_sec_detail": get_sec_detail,
    "get_history": get_history,
    "search_docs": search_docs,
}

if config.FERC_ENABLED:
    TOOL_FNS["get_ferc_overview"] = get_ferc_overview
    TOOL_FNS["query_ferc_sql"] = query_ferc_sql
if _FILINGS_TOOL_ENABLED:
    TOOL_FNS["search_filings"] = search_filings
    if config.FILING_DIFF_ENABLED:
        TOOL_FNS["get_filing_changes"] = get_filing_changes


def _bound_tools(user) -> dict:
    """`TOOL_FNS` with the caller's identity bound into the tools that need it.

    `TOOL_FNS` holds bare functions, so a tool cannot see who is asking -- which is why the
    filing diff went unmetered through this path. Binding per request rather than threading a
    context through `run_tools` keeps the change to this router, and mirrors what
    `model_copilot._tools(session)` already does.

    The key is built from `audit.identity`, NOT `llm_budget.subject_for`: the HTTP route spells
    its bucket `filing_diff:user:<uuid>` and a `user:<uuid>` subject would spell a DIFFERENT
    bucket, which is two half-limits rather than one shared one.
    """
    fns = dict(TOOL_FNS)
    if "get_filing_changes" in fns:
        actor_id, _ = audit.identity(user)
        fns["get_filing_changes"] = _metered_filing_changes(actor_id)
    return fns


def _metered_filing_changes(actor_id):
    """`get_filing_changes`, with the caller's share of the EDGAR budget charged first.

    Metering sits HERE rather than inside the tool for two reasons. The tool is a pure function
    of (ticker, form) and stays testable without a database -- putting `ratelimit.take` inside it
    gave four existing tests a Postgres dependency they had no reason to want. And this is the
    only layer that knows who is asking, which is the thing being metered.

    The bucket is spelled exactly as `routers/filing_diff.py` spells it, `filing_diff:user:<id>`,
    because the point is that the two entry points share ONE allowance. Charged before the cache
    is consulted, matching the route: a miss is what costs EDGAR two complete filings, and a
    caller walking fresh (ticker, form) pairs misses every time.
    """
    def call(ticker: str, form: str = "10-K") -> str:
        limit, window = config.RL_FILING_DIFF_PER_USER
        decision = ratelimit.take(f"filing_diff:user:{actor_id}",
                                  limit=limit, window_sec=window)
        if not decision.allowed:
            # Phrased for the model, which will otherwise soften a refusal into a finding.
            return ("filing comparisons are rate-limited for this account right now; try again "
                    f"in {decision.retry_after_sec}s. This is NOT a finding about the filing.")
        return get_filing_changes(ticker, form)
    return call


@router.post("/api/copilot")
def ask(body: AskBody, request: Request, user=Depends(get_current_user_optional)):
    """One question, one answer.

    `user` selects the profile context appended to the system prompt (§6.4). Resolving to
    None -- nobody logged in -- yields the prompt this endpoint has always sent.

    The OPTIONAL dependency, never `get_current_user`, at THIS layer -- P1-c's own design goal
    was a personalisation layer that never turns the AI console into a 401 for an anonymous
    user, since that would be a worse product than no personalisation at all. **AUTH10: that
    goal has not been reachable in production since A1.** `server/main.py` wires this whole
    router through the strict `AUTHENTICATED` dependency at `include_router()`, so an
    anonymous request is refused before it ever reaches this function -- `user` can no longer
    actually resolve to `None` here when this router is mounted the way production mounts it.
    The optional dependency stays declared (harmless, and correct if that router-level wiring
    is ever revisited) but `None` is not a state a live caller can currently produce. See
    `tests/test_copilot_identity.py`'s own note on why it still tests this handler in isolation
    despite that, and `tests/test_auth_authorization.py` for what an anonymous caller actually
    gets today.
    """
    if not llm.available():
        return {"answer": "COPILOT OFFLINE: no API key configured yet. "
                          "Set OPENROUTER_API_KEY and restart the server."}

    subject = llm_budget.subject_for(user, request)
    decline = llm_budget.decline_reason(subject)
    if decline:
        return {"answer": f"COPILOT BUSY: {decline}"}

    prior = [{"role": t.role, "content": t.content} for t in body.history
             if t.role in ("user", "assistant") and t.content]
    prior = prior[-config.COPILOT_HISTORY_MAX_MSGS:]
    system_prompt = _build_system_prompt(profile_router.prompt_lines_for(user))
    if body.context:
        system_prompt += (
            f"\n\nThe user is currently looking at the '{body.context}' panel of the "
            "terminal. When they ask a vague question ('explain this', 'what does this "
            "mean'), resolve it against that panel and call the matching tool "
            "(get_macro for Econ/Macro, get_quote for a ticker detail page, get_world for "
            "World Markets, etc.) rather than asking what they mean."
        )
    messages = [
        {"role": "system", "content": system_prompt},
        *prior,
        {"role": "user", "content": body.question},
    ]

    # A7: which tools ran is the only server-side evidence of what the answer was grounded in.
    # The question and the answer are deliberately NOT recorded -- see audit.EVENTS.
    tools_used: list[str] = []

    def note_tool(name):
        if name and name not in tools_used:
            tools_used.append(name)

    try:
        answer = llm.run_tools(messages, TOOL_SCHEMAS, _bound_tools(user), subject=subject,
                               on_tool_call=note_tool)
    except llm.LLMRateLimitError:
        return {"answer": "COPILOT BUSY: rate limited upstream. Try again shortly."}

    if answer is None:
        return {"answer": "COPILOT ERROR: the model call failed. Check server logs."}
    _record_answer(user, request, body.context, tools_used)
    return {"answer": answer}
