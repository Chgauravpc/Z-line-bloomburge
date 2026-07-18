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

from server import llm, stream_client
from server.cache import cache
from server.config import UNIVERSE

log = logging.getLogger("zlcg.copilot")

router = APIRouter()

# ticker -> (name, sector). Built once: UNIVERSE is a static list of 500+ tuples, and
# get_quote would otherwise scan it linearly on every tool call.
_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}

SYSTEM_PROMPT = (
    "You are Z-Line Copilot, the AI analyst inside the ZLCG market terminal. "
    "Use the tools for any live market data -- never guess numbers. "
    "Be terse and precise, like a Bloomberg function."
)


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
    """Get the current macro backdrop: 10Y and 2Y Treasury yields, VIX, and the dollar
    index. Call this for any question about rates, volatility, the dollar, or overall
    market conditions."""
    out = {}
    for key in ("yield:10Y", "yield:2Y", "vix", "dxy"):
        out[key] = cache.get(key)
    return str(out)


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
                "Get the current macro backdrop: 10Y and 2Y Treasury yields, VIX, and the "
                "dollar index. Call this for any question about rates, volatility, the "
                "dollar, or overall market conditions."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

TOOL_FNS = {"get_quote": get_quote, "get_macro": get_macro}


@router.post("/api/copilot")
def ask(body: AskBody):
    """Answer one question. Always returns HTTP 200 with an {"answer": str} body -- the
    frontend renders whatever comes back as text, so failures are reported in-band rather
    than as an error status. A missing key is a normal, expected state (nobody has
    configured one yet), not an exception."""
    if not llm.available():
        return {"answer": "COPILOT OFFLINE: no API key configured yet. "
                          "Set OPENROUTER_API_KEY and restart the server."}

    # System prompt as a message, not a kwarg -- see the note in server/llm.py.
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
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
