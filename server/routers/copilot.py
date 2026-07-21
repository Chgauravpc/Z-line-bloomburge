"""Z-Line Copilot -- the AI analyst behind the terminal's `AI <question>` command.

Answers questions using live terminal data rather than the model's own recollection: the
tools below read the same in-memory cache the quote and macro refresh loops fill, so the
numbers it quotes are the numbers on screen.

All model access goes through server/llm.py (OpenRouter). This router owns only the tool
definitions and the HTTP contract; it never talks to the LLM API directly.

The handler is a sync `def`, not `async def`, so FastAPI runs it in the threadpool -- the
underlying call is blocking, and a blocking call in an async handler would stall the event
loop that the quote sweeps and WebSocket push run on.
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from server import (
    config, embeddings, ferc_sql, ferc_store, llm, llm_budget, rag_index, sec_client,
    stream_client, yf_client,
)
from server.routers import news as news_router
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

# ticker -> (name, sector). Built once: UNIVERSE is a static list of 500+ tuples, and
# get_quote would otherwise scan it linearly on every tool call.
_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}

# House rules distilled from docs/DATA-CONTRACTS.md. Each one is a wrong answer this system
# has already produced or come within one step of producing, caught by a human reading the
# output rather than by any guard in the code. They live in the system prompt -- one message
# per question, not resent per tool round -- because the model cannot be trusted to infer
# them from a tool result that looks perfectly reasonable without them.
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


def _build_system_prompt() -> str:
    """Assemble the system prompt for one question.

    Built per request rather than defined as a constant because later phases interpolate
    live state into it (the FERC schema brief, which changes when migrations run). Keeping
    the assembly in one function now means those additions do not have to restructure the
    handler.

    Everything here is sent ONCE per question. Tool schemas, by contrast, are re-sent on
    every round of the agent loop (see llm.run_tools), so grounding text is much cheaper
    here than it would be stuffed into a tool description.
    """
    parts = [SYSTEM_PROMPT_BASE, DATA_CAVEATS]

    if config.FERC_ENABLED:
        # Read from the database's own data dictionary rather than hardcoded here, so a
        # migration that adds a column updates the prompt automatically. Empty when
        # ferc.db is missing or unmigrated, which degrades SQL accuracy without breaking
        # the copilot. Shipping it in the prompt rather than as a get_schema() tool saves
        # a whole metered round before the model can write any SQL.
        brief = ferc_store.ferc_schema_brief()
        if brief:
            parts.append(brief)

    return "\n\n".join(parts)


# Kept as a module attribute because tests and any external caller referenced it before it
# became dynamic. It is the static portion only -- the handler calls _build_system_prompt().
SYSTEM_PROMPT = SYSTEM_PROMPT_BASE


class Turn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    question: str
    # Prior conversation, for the AI tab's multi-turn context. Optional and defaulted, so the
    # command bar and any single-question caller keep working unchanged. Roles other than
    # user/assistant and empty content are dropped in ask() before they reach the model.
    history: list[Turn] = []


def get_quote(ticker: str) -> str:
    """Get live market data for a ticker symbol, e.g. AAPL. Returns price, change,
    volume, market cap, P/E ratio, dividend yield, 52-week high and low, beta, EPS, and
    the next earnings date where available."""
    # Widened 2026-07-19. This previously returned only the quotes cache -- price, change,
    # volume -- so the copilot answered "I cannot supply P/E without guessing" to questions
    # whose data was sitting one cache key away, and did so correctly, because the system
    # prompt forbids guessing. The fundamentals were never missing, just unreachable.
    #
    # Merged from the same four caches /api/universe reads, in the same precedence, so the
    # copilot and the screen cannot disagree: a user who sees P/E 40.5 in the panel and
    # asks the copilot must not get a different number.
    #
    # `or {}` throughout: a sweep may not have run yet and cache.get returns None on a cold
    # cache -- .get() on that raises AttributeError inside the tool loop.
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
        # SEC as-filed EPS wins over yfinance's, matching /api/universe.
        "eps": sf.get("eps") if sf.get("eps") is not None else e.get("eps"),
        "epsTTM": sf.get("epsTTM"),
        "revenueUSD": sf.get("rev"),
        "nextEarningsDate": e.get("eDate"),
    }
    # Dropping empties keeps the model from reading a NULL as "the value is zero" and
    # keeps the tool result short enough not to crowd the context.
    return str({k: v for k, v in out.items() if v is not None})


def get_macro() -> str:
    """Get the current macro backdrop: the full US Treasury yield curve (1M, 3M, 6M, 1Y,
    2Y, 5Y, 10Y, 20Y, 30Y), the 2s10s spread in basis points, VIX, the dollar index, the
    fed funds rate, PCE inflation, unemployment, and GDP growth. Call this for any question
    about rates, the yield curve, inflation, the economy, volatility, the dollar, or
    overall market conditions."""
    # Widened for the same reason get_quote was: /api/econ already renders all nine tenors
    # and all four FRED tiles to the screen, but the tool exposed four keys, so the copilot
    # answered "I don't have the 30Y" about a number visible in the panel behind it.
    #
    # One tool call returns the whole macro picture rather than making the model chain
    # calls to assemble a curve -- every extra round is another metered request.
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
        # Cache values are {"v": level, "c": change pct}; expand the terse wire keys here
        # because these names are prompt input, not bandwidth-sensitive UI payload.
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
        # Filings are news too, and for a quiet company they may be the only news there is.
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

    # NEWS_TOOL_MAX, not the UI's 200: this lands in the model's context window and is
    # re-sent on every subsequent round of the tool loop, where the UI's list is rendered
    # once and scrolled. Headlines only -- summaries are long and mostly restate the title.
    out: dict = {
        "headlines": [
            {"title": n["title"], "source": n["source"], "published": n.get("pubDate")}
            for n in items[:config.NEWS_TOOL_MAX]
        ]
    }

    if not ticker:
        # Movers give the wire context: "why is the market down" is better answered with
        # the tape alongside the headlines than with either on its own.
        quotes = stream_client.merged_quotes() or {}
        movers = [(t, q.get("chg")) for t, q in quotes.items()
                  if q.get("chg") is not None and abs(q["chg"]) >= config.ALERT_THRESHOLD_PCT]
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
        # Not memoized upstream (sec_client refetches each call) -- deliberate there, since
        # insider activity is the one SEC surface that changes daily.
        rows = sec_client.fetch_insider_form4(t, config.SEC_INSIDER_MAX)
        if not rows:
            return f"no recent Form 4 insider transactions for {t}"
        return str({"insiderTransactions": rows})

    if section == "segments":
        seg = sec_client.memoized("sec:segments", t, sec_client.fetch_segments)
        if not seg:
            # Filers shape segment disclosure however they like, so absence is a normal
            # outcome. Saying so beats letting the model infer the company has one segment.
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
    questions about utilities, power plants, generation capacity, regulatory filings,
    rate authority, or who owns an energy company."""
    if not config.FERC_ENABLED:
        return "FERC data is disabled on this deployment"

    try:
        data = ferc_store.company_overview(ticker)
    except Exception as exc:
        log.warning("FERC overview failed for %s: %s", ticker, exc)
        return f"FERC lookup failed for {ticker.upper()}"

    if not data["entities"]:
        # Not a defect. FERC regulates activities -- interstate transmission, wholesale
        # power sales, gas pipelines -- so most of the universe correctly has no nexus.
        # Saying WHY prevents the model reporting this as a gap in the data.
        return (f"{ticker.upper()} has no FERC-registered entities. FERC regulates specific "
                "activities (interstate transmission, wholesale power sales, gas and oil "
                "pipelines), not companies generally, so most listed companies correctly "
                "have no FERC nexus.")

    # Trimmed hard versus the panel's 200 rows/collection: a large holdco has hundreds of
    # affiliates and plants, and all of it would be re-sent on every subsequent round.
    fleet = data["genAssets"][:config.FERC_FLEET_TOOL_MAX]
    affiliates = data["affiliates"][:config.FERC_AFFILIATES_TOOL_MAX]

    out = {
        "ticker": data["ticker"],
        "fercEntities": [
            {"name": e["legal_name"], "cid": e["cid"], "program": e["program"]}
            for e in data["entities"][:config.FERC_ENTITIES_TOOL_MAX]
        ],
        "entityCount": len(data["entities"]),
        # parent_id_type is carried through verbatim and never flattened away. An LEI or
        # GID row is an asset manager or a natural person disclosed under 18 CFR 35.36, not
        # a corporate parent; dropping the type here is what would turn "Vanguard appears in
        # Duke's disclosure" into "Vanguard owns Duke". The system prompt explains the
        # distinction, but the model cannot apply it to a field it never sees.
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
    change, the high and low reached, and average volume. Valid periods are 1D, 5D, 1M,
    3M, 6M, YTD, 1Y, 5Y, MAX. Call this for questions about performance over time, whether
    a stock is up or down over a period, or its trading range."""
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
    refreshes, what the database schema means, known limitations and failure modes, and
    why things are built the way they are. Call this for questions about the terminal
    itself rather than about markets."""
    results = rag_index.search(query, kind="doc", top_k=config.DOCS_TOOL_MAX_SECTIONS)
    # Logged like ferc_sql logs its statements, and for the same reason: the model
    # reformulates the user's question before searching, and without the actual query a
    # wrong answer is undiagnosable. This is not hypothetical -- "why do SOME utilities
    # show no FERC capacity" was answered from the runbook's "empty for EVERY ticker"
    # section, and reproducing that took guesswork precisely because nothing logged it.
    log.info("docs search: %r -> %s", query[:120],
             ", ".join(r["source"] for r in results) or "(no match)")

    if not results:
        return "no documentation section matches that query"

    # Citations are mandatory, not decorative: they are what lets a reader check an answer
    # against the source instead of trusting it. See the REPORT ONLY rule in the prompt.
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
        # Returned as text, not raised: the tool loop feeds this back to the model, which
        # can correct the query and retry. Raising would end the whole request over a
        # fixable mistake.
        return f"query rejected: {exc}"
    except Exception as exc:
        log.warning("ferc sql failed unexpectedly: %s", exc)
        return "query failed -- check the schema in the system prompt"

    if not rows:
        return "query returned no rows"
    return str({"rowCount": len(rows), "rows": rows})


def search_filings(ticker: str, query: str) -> str:
    """Search the text of a company's recent SEC filings (its latest 10-K and 10-Q) for what
    it disclosed about a topic, e.g. 'data center demand', 'supply chain risk', 'stock
    buybacks'. Returns the most relevant passages with a citation to the form and filing date.
    Call this for questions about what a company SAID in its filings, its risk factors,
    strategy, or management discussion -- not for headline numbers, which get_quote and
    get_sec_detail already return."""
    rows = rag_index.ensure_ticker_filings(ticker)
    if not rows:
        # No embeddings key, or the company files nothing parseable. Say which is likelier
        # rather than implying the filing does not exist.
        return (f"no searchable filing text for {ticker.upper()} -- either its 10-K/10-Q "
                "could not be retrieved, or filing-text search is not configured on this "
                "deployment")
    results = rag_index.search(query, kind="sec", ticker=ticker, top_k=config.RAG_TOP_K)
    if not results:
        return (f"nothing in {ticker.upper()}'s recent filings matches that -- try different "
                "wording, or the topic may not be discussed")
    return str({
        "passages": results,
        "note": "these are the company's own as-filed words; cite the source and quote, "
                "do not endorse. e.g. (NVDA 10-K 2025-02-21)",
    })


# Hand-written JSON schemas. The previous Anthropic implementation derived these from the
# type hints via @beta_tool, with the description taken from the docstring; OpenRouter's
# OpenAI-shaped API has no such decorator, so both are written out here.
#
# The "description" fields are PROMPT TEXT, not documentation -- they are what the model
# reads to decide whether a tool is worth calling. A description that undersells a tool
# makes the model decline questions it could have answered, which is exactly what happened
# when get_quote advertised only "the live cached quote" while returning fundamentals too.
# They are kept verbatim in sync with the docstrings above -- and
# tests/test_copilot_tools.py now enforces that, because hand-sync had already drifted once.
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_quote",
            "description": (
                "Get live market data for a ticker symbol, e.g. AAPL. Returns price, "
                "change, volume, market cap, P/E ratio, dividend yield, 52-week high and "
                "low, beta, EPS, and the next earnings date where available."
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

# Advertised only when the subsystem is on. A tool whose data source is disabled is worse
# than a missing one: the model calls it, gets a refusal string back, and has spent a
# metered round learning what the schema could have told it for free.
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

# Filing-text search has no keyword fallback (unlike search_docs), so it is advertised only
# when it can actually run: SEC on, and an embeddings key present at startup. Gating on
# embeddings.available() keeps a keyless deployment from offering a tool that can only refuse.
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

_FILINGS_TOOL_ENABLED = config.SEC_ENABLED and embeddings.available()

if config.FERC_ENABLED:
    TOOL_SCHEMAS = TOOL_SCHEMAS + FERC_TOOL_SCHEMAS
if _FILINGS_TOOL_ENABLED:
    TOOL_SCHEMAS = TOOL_SCHEMAS + SEC_FILING_TOOL_SCHEMAS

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


@router.post("/api/copilot")
def ask(body: AskBody):
    """Answer one question. Always returns HTTP 200 with an {"answer": str} body -- the
    frontend renders whatever comes back as text, so failures are reported in-band rather
    than as an error status. A missing key is a normal, expected state (nobody has
    configured one yet), not an exception."""
    if not llm.available():
        return {"answer": "COPILOT OFFLINE: no API key configured yet. "
                          "Set OPENROUTER_API_KEY and restart the server."}

    # Checked before starting, not mid-loop: a question that runs out of budget halfway
    # has already spent those requests and returns nothing for them. Declining up front
    # with headroom to spare is the only way to fail cheaply. This is our own count and
    # only an approximation of OpenRouter's -- the 429 handler below is the real backstop.
    if llm_budget.soft_limit_reached():
        return {"answer": "COPILOT BUSY: near today's request quota "
                          f"({llm_budget.used()}/{config.LLM_DAILY_REQUEST_BUDGET} used). "
                          "Resets at midnight UTC, or add OpenRouter credit to raise it."}

    # System prompt as a message, not a kwarg -- see the note in server/llm.py. Prior turns
    # (if any) sit between the system prompt and the new question so a follow-up like "and its
    # gas capacity?" resolves against what was already discussed. Only user/assistant turns
    # with content survive -- a client cannot inject a second system message or a tool role --
    # and the transcript is capped as a backstop to the frontend's own trimming.
    prior = [{"role": t.role, "content": t.content} for t in body.history
             if t.role in ("user", "assistant") and t.content]
    prior = prior[-config.COPILOT_HISTORY_MAX_MSGS:]
    messages = [
        {"role": "system", "content": _build_system_prompt()},
        *prior,
        {"role": "user", "content": body.question},
    ]

    try:
        answer = llm.run_tools(messages, TOOL_SCHEMAS, TOOL_FNS)
    except llm.LLMRateLimitError:
        # The free tier is 50 requests/day per account (1,000 with credits), shared by
        # every user -- so this is a routine outcome, not an incident.
        return {"answer": "COPILOT BUSY: rate limited upstream. Try again shortly."}

    if answer is None:
        return {"answer": "COPILOT ERROR: the model call failed. Check server logs."}
    return {"answer": answer}
