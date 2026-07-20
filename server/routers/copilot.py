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

from server import config, llm, llm_budget, stream_client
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
    "market may be closed rather than reporting a flat tape as news."
)

SYSTEM_PROMPT_BASE = (
    "You are Z-Line Copilot, the AI analyst inside the ZLCG market terminal. "
    "Use the tools for any live market data -- never guess numbers. "
    "Be terse and precise, like a Bloomberg function.\n\n"
    "Call only the tools you actually need -- usually one. If a tool returns nothing for a "
    "symbol, say the terminal has no data for it; do not substitute your own recollection, "
    "which will be out of date."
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
    return f"{SYSTEM_PROMPT_BASE}\n\n{DATA_CAVEATS}"


# Kept as a module attribute because tests and any external caller referenced it before it
# became dynamic. It is the static portion only -- the handler calls _build_system_prompt().
SYSTEM_PROMPT = SYSTEM_PROMPT_BASE


class AskBody(BaseModel):
    question: str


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
]

TOOL_FNS = {"get_quote": get_quote, "get_macro": get_macro, "get_world": get_world}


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

    # System prompt as a message, not a kwarg -- see the note in server/llm.py.
    messages = [
        {"role": "system", "content": _build_system_prompt()},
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
