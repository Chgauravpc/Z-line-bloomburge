"""A6 -- the filing diff agent.

The division of labour, which is the whole design: `server/filing_diff.py` computes what
changed, and the model is shown that computation and asked only to describe it. It cites each
passage by a numbered id and never writes the quotation itself -- the server holds the text and
renders it beside the note. A point citing an id that was not sent is dropped however well it
reads.

That goes one step further than A4's counter-case validator, and deliberately. There, a model
wrote a quote and the server checked it; here the model cannot write one at all. Two reasons,
both measured rather than anticipated. An invented "they added a new risk factor about tariffs"
is a fact about a public company that a reader would repeat -- worse than A4's bad argument. And
asking for verbatim quotes turned out to be fragile for a reason nobody would predict from the
prompt: filings are full of typographic quotation marks, and the model kept breaking its own
JSON string on them, so a correctly computed diff arrived with no summary at all.

The failure mode this router works hardest to avoid is not a wrong diff. It is an EMPTY diff
standing in for an unavailable one. "Nothing changed between these two 10-Ks" reads as a
finding -- a reassuring one -- and would be indistinguishable from "we could not fetch the
prior filing" if both rendered as an empty list. So `available` is a separate field from
whether any section changed, and the two are never collapsed.
"""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from server import (audit, config, filing_diff, llm, llm_budget, ratelimit,
                    sec_client)
from server.auth import get_current_user
from server.config import UNIVERSE

log = logging.getLogger("zlcg.filing_diff")

router = APIRouter()

# The same gate `get_peer_candidates` and the analyser use. The store below is bounded and
# evicts, so an unknown ticker is not the unbounded-key leak rule 3.7 warns about -- but it
# would still let an arbitrary string from a chat turn spend two EDGAR fetches.
_UNIVERSE_TICKERS = {t for _, t, _n, _s in UNIVERSE}

SUMMARY_PROMPT = (
    "You are the filing-change reviewer inside the Z-Line terminal. You are shown a COMPUTED "
    "comparison of two consecutive filings by the same company: which numbered items changed, "
    "and the exact sentences that were added, removed, edited or moved. The comparison was "
    "produced by a text diff, not by a model.\n\n"
    "HARD RULES:\n"
    "- Describe only what is in the material you were given. You have no other knowledge of "
    "this company and no access to either filing.\n"
    "- Every point MUST cite one passage by its numbered id. A point citing an id that was not "
    "in the material is DISCARDED by the server, so inventing one wastes the point.\n"
    "- Do NOT explain why the company made a change, what it signals, or what may follow. You "
    "cannot know any of that from a diff. Say what the text now says that it did not before.\n"
    "- Never say 'buy', 'sell' or 'hold', and never call a change positive or negative.\n"
    "- Numbers-only changes (a fiscal year rolling forward, a restated figure) are usually "
    "routine. Mention one only if the figure itself is the change worth seeing.\n"
    "- If the changes are entirely routine, say so and return few points or none. An empty "
    "points list is a valid and useful answer.\n"
    "- Return AT MOST 8 points, the ones that most change what the filing says. This is a hard "
    "limit: a longer answer is cut off in transit and the whole summary is lost, so twenty "
    "points is not a fuller answer, it is no answer.\n\n"
    "Respond with ONLY a JSON object, no prose outside it:\n"
    '{"headline": str, "points": [{"passage": <integer id>, "note": str}]}\n'
    "passage is the `id` of one of the numbered passages you were given. Do NOT copy the "
    "passage text into your answer -- the server already has it and will show it beside your "
    "note. note is one sentence, in plain language, saying what this change means the filing "
    "now says."
)


def _summary_material(sections: list[dict]) -> tuple[list[dict], list[str]]:
    """The subset shown to the model, largest genuine change first, inside a character budget.

    Every passage carries a numeric `id`. The model cites an id and never reproduces the text,
    which is what makes the evidence server-owned: it cannot quote a passage it was not given,
    because it does not write the quote at all.

    Returns the material and the keys that did not fit, so the response can say what the
    summary did not look at instead of implying it saw everything.
    """
    ranked = sorted([s for s in sections if s["status"] not in ("unchanged", "reordered")],
                    key=lambda s: -filing_diff._significance(s))
    material: list[dict] = []
    omitted: list[str] = []
    spent = 0
    next_id = 1
    for s in ranked:
        if len(material) >= config.FILING_DIFF_SUMMARY_MAX_SECTIONS:
            omitted.append(s["key"])
            continue
        # Capped the same way the API response is. Without this a single section -- Coca-Cola's
        # financial statements run to 413 added sentences -- exceeds the whole budget on its
        # own, and the `and material` guard below would wave the first one through uncapped.
        labelled = ([("added", x) for x in filing_diff._passage_cap(s["added"])]
                    + [("removed", x) for x in filing_diff._passage_cap(s["removed"])]
                    + [("edited", f"BEFORE: {e['before']}\nAFTER: {e['after']}")
                       for e in s["edits"][:config.FILING_DIFF_MAX_PASSAGES_PER_SECTION]])
        passages = [{"id": next_id + i, "kind": k, "text": v}
                    for i, (k, v) in enumerate(labelled)]
        entry = {"section": s["key"], "title": s["title"], "status": s["status"],
                 "passages": passages}
        cost = len(json.dumps(entry))
        if spent + cost > config.FILING_DIFF_SUMMARY_MAX_CHARS and material:
            omitted.append(s["key"])
            continue
        spent += cost
        next_id += len(passages)
        material.append(entry)
    return material, omitted


def _passages_by_id(material: list[dict]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for entry in material:
        for passage in entry["passages"]:
            out[passage["id"]] = {"section": entry["section"], "title": entry["title"],
                                  "change": passage["kind"], "quote": passage["text"]}
    return out


def _validated_points(raw: dict, material: list[dict]) -> list[dict]:
    """Keep only points citing a passage the server actually sent, and attach the SERVER's copy
    of that passage.

    Citing by id rather than by quotation is what removes the fabrication surface entirely: the
    model does not write the evidence, so it cannot invent it, mis-transcribe it, or -- measured
    against the real model on a real Apple diff -- break its own JSON on the typographic quotes
    inside a passage it was faithfully copying. That last one is not hypothetical: asked for
    verbatim quotes, the model emitted an unescaped quotation mark mid-string and the whole
    response failed to parse, so a diff that had been computed correctly arrived with no
    summary at all.

    The limit, stated because it is not obvious and is the same one A4 carries: this proves the
    cited passage is real, not that the note describes it correctly. A model can attach a wrong
    reading to a right quote. What it cannot do is produce the quote itself, so the filing's own
    words always sit beside the claim and a reader can judge the fit.
    """
    by_id = _passages_by_id(material)
    out = []
    for p in (raw.get("points") or []):
        if not isinstance(p, dict):
            continue
        try:
            pid = int(p["passage"])
        except (KeyError, TypeError, ValueError):
            log.info("filing diff: discarded a point with a non-numeric passage id")
            continue
        cited = by_id.get(pid)
        if cited is None:
            log.info("filing diff: discarded a point citing unknown passage %r", pid)
            continue
        out.append({**cited, "note": str(p.get("note") or "")[:400]})
    return out


def _summarise(ticker: str, form: str, material: list[dict], subject: str) -> dict | None:
    """One metered LLM request. Returns None on any failure -- offline, over budget,
    unparseable -- and the caller still serves the whole computed diff. The narrative layer
    degrades; the comparison does not.

    The `decline_reason` gate is what makes "over budget" true rather than merely claimed.
    `llm_budget.note_request` counts a request but does NOT refuse one -- it ignores the
    decision `ratelimit.take` hands back -- so the caller-side check is the only thing that
    stops an exhausted budget from spending anyway. Every other LLM caller here has it
    (`analysis._narrate`, `analysis._counter_case`, `copilot.ask`, `model_copilot.chat`); a new
    metered consumer without it silently exempts itself from the ceiling A5 exists to enforce.

    Caching caveat, the same one the analyser documents: the summary is attached to the cached
    comparison, so the first reader of a (ticker, form) pays for it and every later reader gets
    it free. Per-user accounting is therefore approximate by construction -- it charges whoever
    happened to be first.
    """
    if not material or not llm.available() or llm_budget.decline_reason(subject):
        return None
    payload = {"ticker": ticker, "form": form, "sections": material}
    messages = [
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": json.dumps(payload)},
    ]
    try:
        raw = llm.run_tools(messages, [], {}, subject=subject)
    except Exception:
        log.warning("filing diff summary failed for %s %s", ticker, form, exc_info=True)
        return None
    if not raw:
        return None
    parsed = llm.json_object(raw)
    if parsed is None:
        log.info("filing diff summary was not JSON for %s %s: %s", ticker, form, raw[:300])
        return None
    points = _validated_points(parsed, material)
    shown = points[:config.FILING_DIFF_SUMMARY_MAX_POINTS]
    return {"headline": str(parsed.get("headline") or "")[:400],
            "points": shown,
            "proposed": len(parsed.get("points") or []),
            "discarded": len(parsed.get("points") or []) - len(points),
            "withheld": len(points) - len(shown)}


def _record_view(user, request, ticker: str, form: str, built: dict) -> None:
    """A7. Recorded on every view, not only on the build -- `build_diff` caches per
    (ticker, form), so auditing the build alone would capture whoever happened to be first.

    An UNAVAILABLE comparison is recorded too, and says so. That is the whole point here: the
    audit trail must not let "we could not fetch the prior 10-K" read later as "nothing
    changed", which is exactly the confusion this feature is built to prevent at every layer.
    """
    if built.get("available"):
        pair = built.get("comparing") or {}
        detail = (f"ticker={ticker}; form={form}; "
                  f"comparing={(pair.get('old') or {}).get('filed')}"
                  f"..{(pair.get('new') or {}).get('filed')}; "
                  f"sectionsChanged={built.get('sectionsChanged')}"
                  f"/{built.get('sectionsCompared')}")
    else:
        detail = f"ticker={ticker}; form={form}; unavailable={built.get('reason', '')[:200]}"
    viewer_id, viewer_name = audit.identity(user)
    audit.record(
        "filing_diff_viewed",
        user_id=viewer_id,
        username=viewer_name,
        ip=ratelimit.client_ip(request),
        detail=detail,
    )


@router.get("/api/sec/{ticker}/diff")
def get_filing_diff(ticker: str, request: Request, form: str = Query("10-K"),
                    user=Depends(get_current_user)):
    if not config.FILING_DIFF_ENABLED:
        raise HTTPException(404, "filing diff is disabled on this deployment")
    t = ticker.upper().strip()
    if t not in _UNIVERSE_TICKERS:
        raise HTTPException(404, f"{t} is not in this terminal's universe")
    if form not in config.FILING_DIFF_FORMS:
        raise HTTPException(status_code=400,
                            detail=f"form must be one of {list(config.FILING_DIFF_FORMS)}")
    if not sec_client.available():
        raise HTTPException(status_code=503, detail="SEC access is not configured")

    # Charged per user, and BEFORE the cache is consulted on purpose. A limit that only counted
    # misses would let a caller walk the universe at full speed: the store holds 60 entries, so
    # by the time they came back round every one of those would be a miss again.
    limit, window = config.RL_FILING_DIFF_PER_USER
    actor_id, actor_name = audit.identity(user)
    decision = ratelimit.take(f"filing_diff:user:{actor_id}", limit=limit, window_sec=window)
    if not decision.allowed:
        audit.record("rate_limited", user_id=actor_id, username=actor_name,
                     detail="filing_diff")
        raise HTTPException(429, "too many filing comparisons -- slow down",
                            headers={"Retry-After": str(decision.retry_after_sec)})

    built = filing_diff.build_diff(t, form)

    # The summary is attached to the cached comparison the first time anyone asks for it, so a
    # second reader of the same filer neither re-fetches two filings nor spends a second metered
    # request. `raw` stays on the cached object and is stripped from the response below.
    if built["available"] and "summary" not in built:
        material, omitted = _summary_material(built["raw"])
        # The caller, not the ticker. A per-TICKER subject keys the per-user bucket by
        # the wrong thing entirely: one user viewing twelve tickers would get twelve
        # separate allowances, and two users viewing the same one would share a single
        # allowance -- defeating the ceiling in both directions at once.
        subject = llm_budget.subject_for(user, request)
        summary = _summarise(t, form, material, subject=subject)
        # Only a summary that EXISTS is cached. Writing None created the key, so the guard above
        # never retried it -- one offline moment, or one over-budget caller, and the panel said
        # "no written summary for this comparison" for the whole six-hour TTL, long after the
        # LLM was answering again.
        if summary is not None:
            built["summary"] = summary
            built["summaryCovered"] = [m["section"] for m in material]
            built["summaryOmitted"] = omitted

    _record_view(user, request, t, form, built)
    # A copy, because `raw` must not be popped off the object still sitting in the cache -- the
    # next request would find the comparison already stripped of the passages it needs.
    response = {k: v for k, v in built.items() if k != "raw"}
    # The wire contract always carries the key, even when the cache deliberately does not.
    response.setdefault("summary", None)
    return response
