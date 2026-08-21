"""Stock Analyser: HTTP surface over server/risk_analytics.py.

Only the scenario table depends on capital/horizon -- quant risk, ratios, scores, risk
factors and the news/filing narrative are all purely per-ticker, and that arithmetic is
cheap (no LLM). So the expensive part (one metered OpenRouter request) is cached per
TICKER ONLY in server/analysis_store.py, and the scenario table is recomputed fresh on
every request and merged in before the response goes out. This is also why capital/horizon
are never part of a cache key: capital is user-supplied input, and a cache keyed on it in
the unbounded, no-eviction server/cache.py dict would be a memory leak (see
docs/ARCHITECTURE.md §4).
"""

import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from server import analysis_store, config, llm, llm_budget, rag_index, risk_analytics
from server.auth import get_current_user
from server.cache import cache
from server.config import UNIVERSE
from server.routers.copilot import TOOL_FNS, TOOL_SCHEMAS

log = logging.getLogger("zlcg.analysis")
router = APIRouter()

_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}

DISCLAIMER = (
    "This report organizes public financial, market and filing data into a summary. It "
    "does not predict what will happen, does not recommend buying, selling or holding this "
    "or any security, and is not personalized investment advice. Estimates are illustrative "
    "and based on historical data; they do not guarantee future performance. Nothing here "
    "has been reviewed or approved by the SEC or any regulator."
)

ANALYSIS_SYSTEM_PROMPT = (
    "You are the risk/return narrator inside the Z-Line Stock Analyser. You are given "
    "already-computed numbers (quantitative risk measures, fundamental ratios, scores, a "
    "scenario table) and retrieved source material (SEC filing passages, news headlines). "
    "Your job is to explain and organize what you are given -- you never compute a new "
    "number, never override one you were given, and never invent one that is missing.\n\n"
    "HARD RULES:\n"
    "- Never say 'buy', 'sell', 'hold', or otherwise recommend a transaction.\n"
    "- Never state or imply a return, price, or outcome is likely, expected, or guaranteed. "
    "The scenario table is an illustrative historical-distribution estimate, not a forecast "
    "-- say so if you reference it.\n"
    "- Never claim this analysis is approved, endorsed, or reviewed by the SEC or any "
    "regulator.\n"
    "- Filing passages are the company's OWN as-filed words. Attribute them "
    "('the 10-K says...'), never present them as your own finding or as verified fact.\n"
    "- If the data given to you does not support a risk factor category, omit it. Do not "
    "fill out a category list for completeness.\n\n"
    "Respond with ONLY a JSON object, no prose outside it, matching this shape:\n"
    '{"riskFactors": [{"label": str, "severity": "low"|"moderate"|"high", '
    '"explanation": str, "source": "quant"|"fundamental"|"filing"|"news"}], '
    '"newsFactors": [{"index": int, "tone": "supporting"|"weakening"|"neutral"}], '
    '"narrative": str}\n'
    "newsFactors[].index is the 0-based position of the headline in the list you were "
    "given. narrative is 2-4 sentences of plain prose summarizing the scores and the most "
    "important risk factor -- still subject to every hard rule above."
)


class AnalysisTurn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    capital: float
    horizonMonths: int
    question: str
    history: list[AnalysisTurn] = []


def _strip_code_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"):
            t = t[4:]
    return t.strip()


def _news_for(ticker: str) -> list[dict]:
    t = ticker.upper()
    items = [n for n in (cache.get("news:ticker") or []) if t in (n.get("tickers") or [])]
    items.sort(key=lambda n: n.get("pubDate") or "", reverse=True)
    return items[:config.ANALYSIS_NEWS_MAX]


def _filing_passages(ticker: str) -> list[dict]:
    if not config.SEC_ENABLED:
        return []
    passages: list[dict] = []
    for query in config.ANALYSIS_FILING_QUERIES:
        try:
            results = rag_index.search_filings(
                ticker, query, top_k=config.ANALYSIS_FILING_PASSAGES_PER_QUERY)
        except Exception:
            log.warning("search_filings failed for %s / %r", ticker, query, exc_info=True)
            continue
        passages.extend(results)
    # `str | None` because a passage without a "source" puts None in here. That is existing
    # behaviour and this only documents it -- worth knowing, though, that two sourceless
    # passages therefore dedupe against each other. Changing that is a behaviour decision, not
    # a typing one.
    seen: set[str | None] = set()
    out = []
    for p in passages:
        src = p.get("source")
        if src in seen:
            continue
        seen.add(src)
        out.append(p)
    return out


def _narrate(ticker, quant, ratios, news, filings, subject: str) -> dict | None:
    """One metered LLM request (no tools, so it is exactly one round-trip). On any
    failure -- offline, over budget, unparseable response -- this returns None and the
    caller still serves the full report with every server-computed number intact; only
    the narrative layer degrades, same as every other 'missing key disables the feature,
    not the terminal' subsystem here.

    Note: `analysis_store.reports` caches the finished report (including this narrative) per
    TICKER, so the first requester of a ticker pays for this call and every later reader of
    the same ticker gets it free. Per-user LLM-budget accounting for the analyser is therefore
    approximate by construction, not by accident -- it charges whoever happened to be first.
    """
    if not llm.available() or llm_budget.decline_reason(subject):
        return None

    payload = {
        "ticker": ticker,
        "quantitativeRiskMeasures": quant,
        "fundamentalRatios": ratios,
        "newsHeadlines": [{"title": n.get("title"), "source": n.get("source")} for n in news],
        "filingPassages": filings,
    }
    messages = [
        {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload)},
    ]
    try:
        raw = llm.run_tools(messages, [], {}, subject=subject)
    except llm.LLMRateLimitError:
        return None
    if not raw:
        return None
    try:
        return json.loads(_strip_code_fence(raw))
    except (ValueError, TypeError):
        log.warning("analysis narration returned unparseable JSON: %s", raw[:300])
        return None


def _ai_confidence(quant: list[dict], ratios: list[dict], narration_ok: bool) -> dict:
    """Rule-based, never self-reported by the model: degrade when inputs are thin or the
    narration call failed -- exactly the situations the product spec calls out (missing
    company data, unusual conditions, degraded sources).
    """
    reasons = []
    score = 10.0
    if len(quant) < 5:
        score -= 3
        reasons.append("limited price history")
    if len(ratios) < 6:
        score -= 3
        reasons.append("limited SEC financial data")
    if not narration_ok:
        score -= 3
        reasons.append("AI narrative unavailable this request")
    score = max(1.0, score)
    note = ("Full data and narrative available." if not reasons
            else "Reduced confidence: " + ", ".join(reasons) + ".")
    return {
        "key": "ai_confidence", "label": "AI Confidence",
        "value": round(score, 1), "category": risk_analytics.bucket_for(score),
        "rationale": note,
    }


def _provenance(ratios: list[dict], quant: list[dict], period: str | None,
                coverage: dict | None = None) -> dict:
    """Where this report's numbers came from -- counted per category, never as one percentage.

    NOT a second confidence score. `_ai_confidence` above answers "how much data did we have";
    this answers "where did each number come from". Two numbers on one panel have to be
    obviously about different things or the screen contradicts itself, which is why this is
    called provenance and reports counts rather than a rating out of ten.

    THE DENOMINATOR IS THE WHOLE DESIGN. The obvious version of this feature is a single
    headline -- "92% primary-sourced" -- and it cannot be computed honestly here, because the
    report mixes three kinds of number with three different relationships to a source document:

      * fundamental ratios, built from SEC facts that carry an XBRL tag, a form, a period and an
        accession number, so every input is a line an auditor can open;
      * quantitative risk, computed from daily closes -- real, but there is no filing to cite and
        never will be;
      * market data from an unofficial feed documented as having no contract and no SLA.

    Averaging those into one figure would produce exactly what this feature exists to argue
    against: a plausible number with no defensible basis. So each category reports its own
    counts, and a percentage is only ever formed where the denominator means something.

    "14 of 14 ratios traced to filings, 4 resting on a figure we derived" is also a stronger
    claim than a rounded 92%, because a reader can click into any one of them.
    """
    traced = 0
    derived = 0
    untraced_labels = []
    mixed_labels = []
    for r in ratios:
        prov = r.get("provenance") or {}
        drivers = prov.get("drivers") or []
        # Traced only if EVERY input carries a filing reference. Counting a ratio as sourced
        # because one of its four inputs was would overstate precisely the thing being claimed.
        if drivers and all(dr.get("tag") or dr.get("accn") for dr in drivers):
            traced += 1
        else:
            untraced_labels.append(r.get("label"))
        if prov.get("derived"):
            derived += 1
        if prov.get("mixedPeriods"):
            mixed_labels.append(r.get("label"))

    return {
        "fundamentalRatios": {
            "total": len(ratios),
            "everyInputTracedToAFiling": traced,
            "restingOnADerivedInput": derived,
            "untraced": untraced_labels,
            # Coverage against the DECLARED driver set, so a filer supplying three drivers cannot
            # score the same as one supplying twenty. `sources` drops falsy entries, which makes
            # "no provenance" and "no figure" the same absence -- a denominator taken from the
            # payload would hide exactly that.
            "drivers": coverage or {},
            # Ratios whose flow inputs are as at different period ends. Reported, not repaired:
            # choosing which basis wins changes a displayed figure and belongs to whoever owns
            # that ratio. See risk_analytics._mixed_periods for the case that found this.
            "builtOnMixedPeriods": mixed_labels,
            "asOf": period,
            "basis": "SEC company facts -- XBRL tag, form and accession number per input",
        },
        "quantitativeRisk": {
            "total": len(quant),
            "everyInputTracedToAFiling": 0,
            "basis": "computed from daily closing prices -- no filing to cite",
        },
        "marketData": {
            "basis": "unofficial market feed -- no contract and no SLA",
        },
        "note": ("Counted per category rather than as one percentage: filing-sourced ratios, "
                 "price-derived risk measures and unofficial market data are not comparable, "
                 "and averaging them would produce a figure with no defensible basis."),
    }


def _build_report(ticker: str, subject: str) -> dict:
    """The per-ticker, capital/horizon-independent half of a report. Cached by the caller."""
    quant = risk_analytics.compute_quant_risk(ticker)
    ratios, period = risk_analytics.compute_ratios(ticker)
    fundamentals = (cache.get("fundamentals") or {}).get(ticker) or {}
    peer_valuation = risk_analytics.compute_peer_valuation(ticker)
    scores = risk_analytics.compute_scores(quant, ratios, fundamentals, peer_valuation)
    news = _news_for(ticker)
    filings = _filing_passages(ticker)

    narration = _narrate(ticker, quant, ratios, news, filings, subject)

    risk_factors = []
    news_factors = []
    narrative = None
    if narration:
        for i, f in enumerate(narration.get("riskFactors") or []):
            if not isinstance(f, dict) or not f.get("label") or not f.get("explanation"):
                continue
            risk_factors.append({
                "id": f"rf-{i}",
                "label": str(f["label"])[:120],
                "severity": f.get("severity") if f.get("severity") in ("low", "moderate", "high") else "moderate",
                "explanation": str(f["explanation"])[:2000],
                "source": f.get("source") if f.get("source") in ("quant", "fundamental", "filing", "news") else "fundamental",
            })
        tone_by_idx = {
            nf["index"]: nf.get("tone") for nf in (narration.get("newsFactors") or [])
            if isinstance(nf, dict) and isinstance(nf.get("index"), int)
        }
        narrative = narration.get("narrative")
    else:
        tone_by_idx = {}

    for i, n in enumerate(news):
        tone = tone_by_idx.get(i)
        news_factors.append({
            "id": n.get("id") or f"news-{i}",
            "title": n.get("title"),
            "link": n.get("link"),
            "source": n.get("source"),
            "pubDate": n.get("pubDate"),
            "tone": tone if tone in ("supporting", "weakening", "neutral") else "neutral",
        })

    scores.append(_ai_confidence(quant, ratios, narration is not None))

    return {
        "ticker": ticker,
        "provenance": _provenance(ratios, quant, period,
                                  risk_analytics.driver_coverage(ticker)),
        "companyName": _UNIVERSE_BY_TICKER.get(ticker, (None,))[0],
        "asOf": period or datetime.now(timezone.utc).date().isoformat(),
        "scores": scores,
        "riskFactors": risk_factors,
        "quantRisk": quant,
        "ratios": ratios,
        "newsFactors": news_factors,
        "narrative": narrative,
        "disclaimer": DISCLAIMER,
    }


@router.get("/api/analysis/{ticker}")
def get_analysis(ticker: str, request: Request, capital: float = Query(..., gt=0),
                  horizonMonths: int = Query(..., ge=1, le=120),
                  user=Depends(get_current_user)):
    if not config.ANALYSIS_ENABLED:
        raise HTTPException(404, "analysis is disabled on this deployment")
    t = ticker.upper().strip()
    if t not in _UNIVERSE_BY_TICKER:
        raise HTTPException(404, f"{t} is not in this terminal's universe")

    report = analysis_store.reports.get(t)
    if report is None:
        subject = llm_budget.subject_for(user, request)
        report = _build_report(t, subject)
        analysis_store.reports.set(t, report)

    scenarios = risk_analytics.compute_scenarios(t, capital, horizonMonths)
    return {
        **report,
        "capital": capital,
        "horizonMonths": horizonMonths,
        "methodology": risk_analytics.SCENARIO_METHODOLOGY,
        "scenarios": scenarios,
    }


@router.post("/api/analysis/{ticker}/ask")
def ask(ticker: str, body: AskBody, request: Request, user=Depends(get_current_user)):
    if not config.ANALYSIS_ENABLED:
        raise HTTPException(404, "analysis is disabled on this deployment")
    if not llm.available():
        return {"answer": "ANALYSER OFFLINE: no API key configured yet."}
    subject = llm_budget.subject_for(user, request)
    decline = llm_budget.decline_reason(subject)
    if decline:
        return {"answer": f"ANALYSER BUSY: {decline}"}

    t = ticker.upper().strip()
    report = analysis_store.reports.get(t)

    context = (
        f"The user is looking at a generated Stock Analyser report for {t}, capital "
        f"${body.capital:,.0f}, horizon {body.horizonMonths} months. "
        + (f"Report JSON: {json.dumps(report)}" if report else
           "No report is cached for this ticker yet -- use your tools to answer.")
    )
    prior = [{"role": h.role, "content": h.content} for h in body.history
             if h.role in ("user", "assistant") and h.content]
    prior = prior[-config.ANALYSIS_ASK_HISTORY_MAX_MSGS:]
    followup_prompt = ANALYSIS_SYSTEM_PROMPT.replace(
        "Respond with ONLY a JSON object, no prose outside it, matching this shape:",
        "For this follow-up question, respond in plain prose (markdown allowed), not JSON. "
        "Every hard rule above still applies. Ignore the JSON shape below:",
    )
    messages = [
        {"role": "system", "content": followup_prompt},
        {"role": "system", "content": context},
        *prior,
        {"role": "user", "content": body.question},
    ]
    try:
        answer = llm.run_tools(messages, TOOL_SCHEMAS, TOOL_FNS, subject=subject)
    except llm.LLMRateLimitError:
        return {"answer": "ANALYSER BUSY: rate limited upstream. Try again shortly."}
    if answer is None:
        return {"answer": "ANALYSER ERROR: the model call failed. Check server logs."}
    return {"answer": answer}
