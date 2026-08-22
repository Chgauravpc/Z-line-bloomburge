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

from server import (analysis_store, audit, config, llm, llm_budget, rag_index,
                    risk_analytics)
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


COUNTER_CASE_PROMPT = (
    "You are the counter-case reviewer inside the Z-Line Stock Analyser. You are shown scores "
    "this system computed, the figures behind them, and the narrative another model wrote. Your "
    "job is to find where the POSITIVE reading of each score is weakest, using only what you "
    "were given.\n\n"
    "HARD RULES:\n"
    "- Every counter-point MUST cite one piece of evidence from the material you were given, by "
    "its exact label, source or headline index. A point whose evidence does not match something "
    "in the payload is DISCARDED by the server, so inventing one wastes the point.\n"
    "- Never introduce a figure, event, competitor or risk that is not in the material. You have "
    "no other sources.\n"
    "- Never say 'buy', 'sell', 'hold', or recommend a transaction. A counter-case is not a sell "
    "case.\n"
    "- Never state or imply an outcome is likely, expected or guaranteed.\n"
    "- Attribute filing passages as the company's own words ('the 10-K says...').\n"
    "- If you cannot mount an evidence-backed case against a score, put its key in "
    "cannotChallenge. That is a USEFUL answer and the correct one -- an objection you had to "
    "invent is worse than none, and saying a score survives scrutiny is information.\n"
    "- An empty counterPoints list is a valid response.\n\n"
    "Respond with ONLY a JSON object, no prose outside it, matching this shape:\n"
    '{"counterPoints": [{"target": "<score key>", "claim": str, '
    '"evidence": {"kind": "quant"|"ratio"|"filing"|"news", "ref": str}, '
    '"strength": "weak"|"moderate"|"strong"}], '
    '"cannotChallenge": ["<score key>"]}\n'
    "target must be one of the score keys you were given. evidence.ref is the exact ratio label, "
    "quant measure label, filing passage source, or the 0-based index of a headline."
)


class AnalysisTurn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    capital: float
    horizonMonths: int
    question: str
    history: list[AnalysisTurn] = []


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
    parsed = llm.json_object(raw)
    if parsed is None:
        log.warning("analysis narration returned unparseable JSON: %s", raw[:300])
    return parsed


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


def _counter_case(ticker, quant, ratios, scores, narrative, filings, news, subject):
    """A second, INDEPENDENT metered request that argues against the scores.

    Independent rather than an extra field on the narrator's own JSON: the same model rebutting
    the narrative it just wrote is self-critique, which is the weakest form of this. It costs a
    second call per report, bounded by the per-ticker report cache -- the first requester pays and
    every later reader of the same ticker gets it free.

    Only runs when the primary narration succeeded. A counter-case to a narrative that was never
    produced is unanchored, and it keeps the extra spend strictly additive to a working path.

    Degrades exactly like `_narrate`: any failure returns None and the report still serves every
    server-computed number.
    """
    if not llm.available() or llm_budget.decline_reason(subject):
        return None

    payload = {
        "ticker": ticker,
        "scores": [{"key": s.get("key"), "label": s.get("label"), "value": s.get("value"),
                    "rationale": s.get("rationale")} for s in scores],
        "quantitativeRiskMeasures": quant,
        "fundamentalRatios": ratios,
        "primaryNarrative": narrative,
        "newsHeadlines": [{"index": i, "title": n.get("title"), "source": n.get("source")}
                          for i, n in enumerate(news)],
        "filingPassages": filings,
    }
    messages = [
        {"role": "system", "content": COUNTER_CASE_PROMPT},
        {"role": "user", "content": json.dumps(payload)},
    ]
    try:
        raw = llm.run_tools(messages, [], {}, subject=subject)
    except llm.LLMRateLimitError:
        return None
    if not raw:
        return None
    parsed = llm.json_object(raw)
    if parsed is None:
        log.warning("counter-case returned unparseable JSON: %s", raw[:300])
    return parsed


_EVIDENCE_KINDS = ("quant", "ratio", "filing", "news")


def _validated_counter_points(counter, scores, quant, ratios, filings, news):
    """Drop every counter-point whose evidence does not resolve against the material given.

    This is the whole design, and it is the difference between A4 and a machine for generating
    plausible objections. The free model in this repo is documented as inventing fields beside
    real tool data; asking it in the prompt to cite only what it was shown is an instruction, and
    an instruction is not a control. The control is here: a `ref` that matches no ratio label, no
    quant measure, no passage source and no headline index means the point is discarded, however
    well argued.

    `target` is checked against the SCORE KEYS for a related reason. A counter-point aimed at
    anything else is not a counter-case, it is a second list of risk factors -- which the report
    already has, written by a model that was given the same inputs.
    """
    allowed = {
        "ratio": {r.get("label") for r in ratios if r.get("label")},
        "quant": {q.get("label") for q in quant if q.get("label")},
        "filing": {p.get("source") for p in filings if p.get("source")},
        "news": {str(i) for i in range(len(news))},
    }
    score_keys = {s.get("key") for s in scores if s.get("key")}

    out = []
    for i, cp in enumerate((counter or {}).get("counterPoints") or []):
        if not isinstance(cp, dict):
            continue
        target, claim = cp.get("target"), cp.get("claim")
        evidence = cp.get("evidence")
        if target not in score_keys or not claim or not isinstance(evidence, dict):
            continue
        kind, ref = evidence.get("kind"), evidence.get("ref")
        if kind not in _EVIDENCE_KINDS or not isinstance(ref, str):
            continue
        if ref not in allowed[kind]:
            log.info("counter-point discarded: %s evidence %r matches nothing given", kind, ref)
            continue
        out.append({
            "id": f"cp-{i}",
            "target": target,
            "claim": str(claim)[:2000],
            "evidence": {"kind": kind, "ref": ref},
            "strength": (cp.get("strength")
                         if cp.get("strength") in ("weak", "moderate", "strong") else "moderate"),
        })
    return out


def _validated_cannot_challenge(counter, scores, challenged):
    """Scores the model could not mount an evidence-backed case against.

    The honesty valve, and the reason it is a feature rather than a fallback: a model asked to
    argue the other side will ALWAYS produce something, which is precisely what makes this
    dangerous. Naming what survived scrutiny is information; an objection someone had to invent
    is not. A key that was also challenged is dropped -- it cannot be both.
    """
    score_keys = {s.get("key") for s in scores if s.get("key")}
    named = [k for k in ((counter or {}).get("cannotChallenge") or [])
             if isinstance(k, str) and k in score_keys and k not in challenged]
    return sorted(set(named))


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

    counter = (_counter_case(ticker, quant, ratios, scores, narrative, filings, news, subject)
               if narration is not None else None)
    counter_points = _validated_counter_points(counter, scores, quant, ratios, filings, news)
    cannot_challenge = _validated_cannot_challenge(
        counter, scores, {cp["target"] for cp in counter_points})

    return {
        "ticker": ticker,
        "provenance": _provenance(ratios, quant, period,
                                  risk_analytics.driver_coverage(ticker)),
        "companyName": _UNIVERSE_BY_TICKER.get(ticker, (None,))[0],
        "asOf": period or datetime.now(timezone.utc).date().isoformat(),
        "scores": scores,
        "riskFactors": risk_factors,
        # The counter-case (A4). Separate from riskFactors on purpose: a risk factor describes
        # the COMPANY, a counter-point argues against one of this system's own SCORES.
        "counterPoints": counter_points,
        "cannotChallenge": cannot_challenge,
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
    cached = report is not None
    if report is None:
        subject = llm_budget.subject_for(user, request)
        report = _build_report(t, subject)
        analysis_store.reports.set(t, report)

    # A7. Recorded on every VIEW, not only on the build: the store is keyed by ticker alone,
    # so auditing the build would capture whoever happened to be first and no one who read it
    # afterwards. `source` keeps the distinction the LLM budget cares about.
    prov = (report.get("provenance") or {}) if isinstance(report, dict) else {}
    viewer_id, viewer_name = audit.identity(user)
    audit.record(
        "analysis_report_viewed",
        user_id=viewer_id,
        username=viewer_name,
        ip=getattr(getattr(request, "client", None), "host", None),
        detail=(f"ticker={t}; source={'cached' if cached else 'built'}; "
                f"filingSourced={prov.get('filingSourced', '?')}; "
                f"period={prov.get('period') or 'none'}"),
    )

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
