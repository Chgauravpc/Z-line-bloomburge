"""Sector/industry peer ranking, shared by the comps builder (routers/model_copilot.py's
get_peer_candidates tool) and the Stock Analyser's peer-relative valuation score
(risk_analytics.py).

Extracted from routers/model_copilot.py's _get_peer_candidates so a second consumer
doesn't reimplement -- and risk drifting from -- the same notion of "peer". Both callers
should mean the same thing by it.
"""

from __future__ import annotations

from server.cache import cache
from server.config import UNIVERSE

_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}


def _sic_for(ticker: str) -> tuple[str, str]:
    """The filer's own SIC code and its description, from the SEC submissions cache."""
    meta = ((cache.get("sec:filings") or {}).get(ticker) or {}).get("meta") or {}
    return str(meta.get("sic") or ""), str(meta.get("sicDescription") or "")


def rank_for(ticker: str, max_peers: int = 8) -> dict | None:
    """Peers ranked by BUSINESS first, then by size. Same-sector-and-size is not a peer set.

    GICS sector is far too coarse to pick comparables from. "Industrials" holds 259 names in
    this universe -- airlines, defence primes, staffing firms, waste haulers and railroads -- so
    ranking it by market-cap proximity handed Norfolk Southern a peer set of Honeywell, Northrop
    Grumman, Cintas and Johnson Controls, while Union Pacific and CSX sat in the same universe
    and never surfaced. Every multiple in the resulting table would have been meaningless.

    So the primary key is the filer's own SIC code, taken from its SEC submissions rather than
    assigned by us: NSC, UNP, CSX, CP and CNI all report 4011, "Railroads, Line-Haul Operating".
    Exact SIC ranks first, then the 3-digit SIC group (a looser industry grouping, which keeps a
    candidate list usable for a filer with few exact matches), then sector as a last resort.
    Market-cap proximity only ever orders WITHIN a tier -- size breaks ties between comparable
    businesses; it does not make two businesses comparable.

    Market cap comes from the fundamentals cache (`mc`, in billions) -- the quotes cache holds
    price/change/volume only, so reading a market cap from it yields None for every name and
    the ranking silently degrades to dict order.

    Returns None if the ticker is not in the covered universe. Otherwise a dict with `target`
    (ticker/name/sector/industry/marketCapB), `candidates` (up to max_peers, ranked, each with
    ticker/name/marketCapB/industry), and `matchedOnIndustry` (how many candidates share the
    target's exact-or-3-digit SIC, as opposed to a sector-only fallback match).
    """
    t = (ticker or "").upper().strip()
    meta = _UNIVERSE_BY_TICKER.get(t)
    if not meta:
        return None
    _, sector = meta
    funds = cache.get("fundamentals") or {}
    target_mc = (funds.get(t) or {}).get("mc")
    target_sic, target_sic_desc = _sic_for(t)

    def tier(candidate_sic: str) -> int:
        """0 = same industry, 1 = same industry group, 2 = same sector only."""
        if target_sic and candidate_sic == target_sic:
            return 0
        if target_sic and candidate_sic[:3] and candidate_sic[:3] == target_sic[:3]:
            return 1
        return 2

    candidates = []
    for tk, (n, s) in _UNIVERSE_BY_TICKER.items():
        if tk == t:
            continue
        mc = (funds.get(tk) or {}).get("mc")
        if mc is None:
            continue
        sic, sic_desc = _sic_for(tk)
        rank = tier(sic)
        # A different sector AND a different industry is not a peer by any reading.
        if rank == 2 and s != sector:
            continue
        candidates.append({"ticker": tk, "name": n, "marketCapB": mc,
                           "industry": sic_desc or s, "_tier": rank})

    candidates.sort(key=lambda c: (c["_tier"],
                                   abs(c["marketCapB"] - target_mc) if target_mc
                                   else -c["marketCapB"]))
    shortlist = candidates[:max_peers]
    same_industry = sum(1 for c in shortlist if c["_tier"] == 0)
    for c in shortlist:
        c.pop("_tier", None)

    return {
        "target": {"ticker": t, "name": meta[0], "sector": sector,
                   "industry": target_sic_desc or sector, "marketCapB": target_mc},
        "candidates": shortlist,
        "matchedOnIndustry": same_industry,
    }
