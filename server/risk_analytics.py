"""Pure, server-side math for the Stock Analyser: quantitative risk measures, fundamental
ratios, historical-distribution return scenarios, and deterministic scores.

Same discipline as server/modeling/: every number here is computed from real data (price
history, SEC company facts, the fundamentals cache) or is None. Nothing is guessed, and a
missing driver drops the metric it feeds rather than being defaulted to zero -- a company
with no reported interest expense is not the same as a 0.0 interest coverage ratio.

The LLM layer (routers/analysis.py) narrates and cites these numbers. It never computes or
overrides one -- the same "no field for a derived figure" boundary modeling/ draws around
its own build_model() tool.
"""

from __future__ import annotations

import logging
import math

from server import config, peers, sec_client, yf_client
from server.cache import cache

log = logging.getLogger("zlcg.risk_analytics")


# ---------------------------------------------------------------------------
# Shared data access
# ---------------------------------------------------------------------------

def _sec_facts(ticker: str) -> dict:
    t = ticker.upper()
    return ((cache.get("sec:facts") or {}).get(t)
             or sec_client.memoized("sec:facts", t, sec_client.fetch_company_facts) or {})


def _mm(x) -> float | None:
    """Raw SEC facts are absolute USD; every driver here is normalised to USD millions."""
    return round(x / 1e6, 1) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# Driver name -> the key it is read from in sec:facts. One mapping rather than a literal dict
# inside _ratio_drivers, because A3 needs the same correspondence a second time to look each
# driver's provenance up in facts["sources"] -- and two hand-maintained copies of it would drift.
#
# The two renames are load-bearing: `revenue` and `netIncome` read the ANNUAL figures, because a
# margin that divided a quarter by a year would be wrong by roughly four.
_DRIVER_FACT = {
    "revenue": "revAnnual",
    "cogs": "cogs",
    "grossProfit": "grossProfit",
    "ebitda": "ebitda",
    "operatingIncome": "operatingIncome",
    "netIncome": "netIncomeAnnual",
    "interestExpense": "interestExpense",
    "taxExpense": "taxExpense",
    "pretaxIncome": "pretaxIncome",
    "assets": "assets",
    "currentAssets": "currentAssets",
    "inventory": "inventory",
    "receivables": "receivables",
    "payables": "payables",
    "currentLiabilities": "currentLiabilities",
    "equity": "equity",
    "totalDebt": "totalDebt",
    "cash": "cash",
    "assetsPrior": "assetsPrior",
    "equityPrior": "equityPrior",
}


def _ratio_drivers(ticker: str) -> tuple[dict, str | None, dict]:
    """Same driver set and the same annual-figures-only rule as
    routers/model_copilot.py::_build_ratios -- so the Analyser and the Ratio Analysis
    model can never disagree about what a company's margin or leverage is.

    Returns the drivers, the period they are as at, and the FILING PROVENANCE for each one.

    That third value used to be thrown away. This function already read `facts["sources"]` --
    it used it for exactly one thing, pulling a period date off `revAnnual` -- and dropped every
    per-driver entry on the floor. So a ratio on the Analyser was untraceable even though the
    fact underneath it carried its XBRL tag, its form, its accession number and a link to the
    filing index. A3 stops discarding it.
    """
    facts = _sec_facts(ticker)
    if not facts:
        return {}, None, {}

    src = facts.get("sources") or {}
    drivers = {}
    driver_src = {}
    for name, fact_key in _DRIVER_FACT.items():
        value = _mm(facts.get(fact_key))
        if value is None:
            continue
        drivers[name] = value
        driver_src[name] = src.get(fact_key) or {}

    annual_src = src.get("revAnnual") or src.get("netIncomeAnnual") or {}
    period = annual_src.get("end") or facts.get("asOf")
    return drivers, period, driver_src


def driver_coverage(ticker: str) -> dict:
    """How much of the driver set this filer actually supplies, and how much of that is traceable.

    The denominator is DECLARED -- `_DRIVER_FACT`, the drivers the Analyser's ratios are built
    from -- rather than counted from whatever happened to arrive. That distinction is the whole
    point. `sources` drops falsy entries, so "no provenance" and "no figure" are the same absence
    in the payload; a coverage figure whose denominator came from `len(sources)` would score a
    filer that supplied three drivers exactly as well as one that supplied twenty.

    Declared here rather than borrowed from `schema.RATIO_DRIVERS`, which is the same pattern for
    the Ratio Analysis model: that tuple adds capex and two prior balances the Analyser's ratios
    never consume, and counting drivers nobody wanted as "missing" would understate coverage for
    every filer.
    """
    facts = _sec_facts(ticker)
    if not facts:
        return {"declared": len(_DRIVER_FACT), "supplied": 0, "traced": 0,
                "notSupplied": sorted(_DRIVER_FACT)}

    src = facts.get("sources") or {}
    supplied, traced, missing = [], [], []
    for name, fact_key in _DRIVER_FACT.items():
        if facts.get(fact_key) is None:
            missing.append(name)
            continue
        supplied.append(name)
        entry = src.get(fact_key) or {}
        if entry.get("tag") or entry.get("accn"):
            traced.append(name)

    return {
        "declared": len(_DRIVER_FACT),
        "supplied": len(supplied),
        "traced": len(traced),
        "notSupplied": sorted(missing),
        # Supplied but with no filing reference -- a figure the payload carries and cannot source.
        "suppliedButUntraced": sorted(set(supplied) - set(traced)),
    }


def _avg(a, b):
    if a is not None and b is not None:
        return (a + b) / 2
    return a if a is not None else b


def _safe_div(num, den):
    if num is None or den is None or den == 0:
        return None
    return num / den


# ---------------------------------------------------------------------------
# Fundamentals (ratios)
# ---------------------------------------------------------------------------

def compute_ratios(ticker: str) -> tuple[list[dict], str | None]:
    """Profitability, liquidity, leverage and efficiency ratios for one ticker.

    A ratio whose drivers the filing does not provide is omitted entirely, never shown
    as zero -- a bank's missing cost-of-revenue means its gross margin is genuinely
    uncomputable, not 0%.
    """
    d, period, driver_src = _ratio_drivers(ticker)
    if not d:
        return [], None

    revenue = d.get("revenue")
    gross_profit = d.get("grossProfit")
    if gross_profit is None and revenue is not None and d.get("cogs") is not None:
        gross_profit = revenue - d["cogs"]

    avg_equity = _avg(d.get("equity"), d.get("equityPrior"))
    avg_assets = _avg(d.get("assets"), d.get("assetsPrior"))

    tax_rate = _safe_div(d.get("taxExpense"), d.get("pretaxIncome"))
    nopat = None
    if d.get("operatingIncome") is not None and tax_rate is not None:
        nopat = d["operatingIncome"] * (1 - tax_rate)
    invested_capital = None
    if d.get("totalDebt") is not None and d.get("equity") is not None:
        invested_capital = d["totalDebt"] + d["equity"] - (d.get("cash") or 0)

    # Bound once instead of three .get("currentAssets") calls inside the Quick Ratio expression,
    # which is what stopped the None check from narrowing. Same two branches as before: no
    # current assets means no ratio at all, and absent inventory counts as zero rather than
    # dropping the metric.
    current_assets = d.get("currentAssets")
    quick_assets = None if current_assets is None else current_assets - (d.get("inventory") or 0)

    # The fourth element is the drivers the ratio actually consumed, declared rather than
    # inferred from the expression beside it. Gross Margin's list depends on which road it took:
    # a filed gross-profit line, or revenue minus cost of revenue computed here.
    gross_margin_drivers = (("grossProfit", "revenue") if d.get("grossProfit") is not None
                            else ("revenue", "cogs"))
    rows = [
        ("Gross Margin", _pct(_safe_div(gross_profit, revenue)), "profitability",
         gross_margin_drivers),
        ("EBITDA Margin", _pct(_safe_div(d.get("ebitda"), revenue)), "profitability",
         ("ebitda", "revenue")),
        ("Net Margin", _pct(_safe_div(d.get("netIncome"), revenue)), "profitability",
         ("netIncome", "revenue")),
        ("Return on Equity", _pct(_safe_div(d.get("netIncome"), avg_equity)), "profitability",
         ("netIncome", "equity", "equityPrior")),
        ("Return on Assets", _pct(_safe_div(d.get("netIncome"), avg_assets)), "profitability",
         ("netIncome", "assets", "assetsPrior")),
        ("Return on Invested Capital", _pct(_safe_div(nopat, invested_capital)), "profitability",
         ("operatingIncome", "taxExpense", "pretaxIncome", "totalDebt", "equity", "cash")),
        ("Current Ratio", _mult(_safe_div(d.get("currentAssets"), d.get("currentLiabilities"))),
         "liquidity", ("currentAssets", "currentLiabilities")),
        ("Quick Ratio", _mult(_safe_div(quick_assets, d.get("currentLiabilities"))),
         "liquidity", ("currentAssets", "inventory", "currentLiabilities")),
        ("Debt / EBITDA", _mult(_safe_div(d.get("totalDebt"), d.get("ebitda"))), "leverage",
         ("totalDebt", "ebitda")),
        ("Debt / Equity", _mult(_safe_div(d.get("totalDebt"), d.get("equity"))), "leverage",
         ("totalDebt", "equity")),
        ("Interest Coverage",
         _mult(_safe_div(d.get("operatingIncome"), d.get("interestExpense"))), "leverage",
         ("operatingIncome", "interestExpense")),
        ("Days Sales Outstanding", _days(_safe_div(d.get("receivables"), revenue)), "efficiency",
         ("receivables", "revenue")),
        ("Days Inventory Outstanding", _days(_safe_div(d.get("inventory"), d.get("cogs"))),
         "efficiency", ("inventory", "cogs")),
        ("Days Payables Outstanding", _days(_safe_div(d.get("payables"), d.get("cogs"))),
         "efficiency", ("payables", "cogs")),
    ]

    # Inputs this module computed rather than read off a filing line. Named per ratio so the
    # disclosure is specific -- "rests on a gross profit we derived" is actionable, "some inputs
    # are derived" is not.
    local_derivations = {}
    if d.get("grossProfit") is None and gross_profit is not None:
        local_derivations["Gross Margin"] = ["gross profit, computed as revenue - cost of revenue"]
    if nopat is not None and invested_capital is not None:
        local_derivations["Return on Invested Capital"] = [
            "NOPAT, computed as operating income x (1 - tax expense / pretax income)",
            "invested capital, computed as total debt + equity - cash",
        ]
    if quick_assets is not None:
        local_derivations["Quick Ratio"] = ["quick assets, computed as current assets - inventory"]

    metrics = []
    dio = next((v for label, v, _, _ in rows if label == "Days Inventory Outstanding"), None)
    dso = next((v for label, v, _, _ in rows if label == "Days Sales Outstanding"), None)
    dpo = next((v for label, v, _, _ in rows if label == "Days Payables Outstanding"), None)
    for label, value, group, driver_names in rows:
        if value is None:
            continue
        metrics.append({
            "label": label, "value": round(value["v"], 2), "unit": value["u"], "group": group,
            "provenance": _ratio_provenance(driver_names, driver_src,
                                            local_derivations.get(label, [])),
        })

    if dio is not None and dso is not None and dpo is not None:
        ccc = dio["v"] + dso["v"] - dpo["v"]
        metrics.append({
            "label": "Cash Conversion Cycle", "value": round(ccc, 1), "unit": " days",
            "group": "efficiency",
            "provenance": _ratio_provenance(
                ("inventory", "cogs", "receivables", "revenue", "payables"), driver_src,
                ["the cycle itself, computed as DIO + DSO - DPO"]),
        })

    return metrics, period


def _ratio_provenance(driver_names, driver_src: dict, local_derivations: list[str]) -> dict:
    """Where one ratio's inputs came from.

    `drivers` lists only the inputs the ratio actually used -- a driver absent from the filing
    was never in the arithmetic, so listing it would overstate what was consulted. Each entry
    carries the XBRL tag, the form, the period end and a link to the filing index, which is what
    turns "sourced" from an assertion into something a reader can click.

    `derived` names the inputs that were COMPUTED rather than read, from either side of the
    boundary: sec_client marks its own (EBITDA is operating income + D&A, and since A1 an
    `epsTTM` on an `annual` basis says so), and `local_derivations` carries the ones this module
    performs. An empty list is the strong case -- every input is a line an auditor can open.

    It deliberately does NOT emit a percentage. A ratio is arithmetic by definition, so "how
    computed is it" has no honest scalar; what a reader can act on is which inputs were read and
    which were built.
    """
    drivers = []
    derived = list(local_derivations)
    for name in driver_names:
        src = driver_src.get(name)
        if src is None:
            continue
        entry = {"driver": name}
        for key in ("tag", "form", "end", "accn", "url", "basis"):
            if src.get(key):
                entry[key] = src[key]
        if src.get("derived"):
            entry["derived"] = src["derived"]
            derived.append(f"{name}, {src['derived']}")
        drivers.append(entry)
    return {"drivers": drivers, "derived": derived,
            "mixedPeriods": _mixed_periods(drivers)}


# A flow is measured OVER a period; an instant is measured AT one. Only flows can disagree about
# which period they cover, so only flows are compared.
_FLOW_BASES = ("annual", "ltm", "quarterly")


def _mixed_periods(drivers: list[dict]) -> list[dict]:
    """Flow inputs to one ratio that are as at DIFFERENT period ends.

    Found by this function on its first run against real data, which is the argument for it
    existing: Apple's Gross Margin divides a gross profit tagged for fiscal 2025 (ending
    2025-09-27) by a revenue built on a trailing twelve months ending 2026-06-27 -- three
    quarters later. It reads 41.8%; on a consistent fiscal-2025 basis it is nearer 46.9%. The
    number was never flagged because nothing compared the two ends, and both inputs are
    individually correct as-filed figures.

    Deliberately reports rather than repairs. Choosing which basis wins is a data-correctness
    decision with a visible effect on a displayed figure, and it belongs to whoever owns that
    ratio -- not to a provenance pass. What this can honestly do is stop the mismatch being
    invisible.

    Balance-sheet inputs are excluded on purpose. Return on Equity pairing a trailing-twelve-month
    profit with a period-end equity is the correct construction, not a mismatch, and flagging it
    would train the reader to ignore the flag.
    """
    flows = [d for d in drivers if d.get("basis") in _FLOW_BASES and d.get("end")]
    if len({d["end"] for d in flows}) < 2:
        return []
    return [{"driver": d["driver"], "basis": d["basis"], "end": d["end"]} for d in flows]


def _pct(x):
    return None if x is None else {"v": x * 100, "u": "%"}


def _mult(x):
    return None if x is None else {"v": x, "u": "x"}


def _days(x):
    return None if x is None else {"v": x * 365, "u": " days"}


# ---------------------------------------------------------------------------
# Quantitative risk measures (price history)
# ---------------------------------------------------------------------------

def compute_quant_risk(ticker: str) -> list[dict]:
    """Historical volatility, drawdown, VaR, downside deviation, Sharpe, and momentum,
    from up to config.ANALYSIS_HISTORY_PERIOD of daily closes. Beta is read from the
    fundamentals cache (yfinance's own beta) rather than recomputed, so this can never
    disagree with the figure the Universe/company panels already show.
    """
    t = ticker.upper()
    yf_period, yf_interval = config.PERIOD_MAP[config.ANALYSIS_HISTORY_PERIOD]
    df = yf_client.fetch_history(t, yf_period, yf_interval)
    if df.empty or "Close" not in df:
        return []

    closes = [float(v) for v in df["Close"].dropna()]
    if len(closes) < 20:
        return []

    returns = [(closes[i] / closes[i - 1]) - 1 for i in range(1, len(closes))]
    n = len(returns)
    mean_r = sum(returns) / n
    variance = sum((r - mean_r) ** 2 for r in returns) / n
    daily_vol = math.sqrt(variance)
    annual_vol = daily_vol * math.sqrt(252)

    downside = [r for r in returns if r < 0]
    downside_dev = math.sqrt(sum(r ** 2 for r in downside) / n) * math.sqrt(252) if downside else 0.0

    peak = closes[0]
    max_dd = 0.0
    for c in closes:
        peak = max(peak, c)
        if peak > 0:
            max_dd = min(max_dd, (c - peak) / peak)

    sorted_returns = sorted(returns)
    var_idx = max(0, int(0.05 * n) - 1)
    var_95 = sorted_returns[var_idx]

    rf_daily = config.ANALYSIS_RISK_FREE_RATE_ANNUAL / 252
    sharpe = ((mean_r - rf_daily) / daily_vol) * math.sqrt(252) if daily_vol else None

    momentum_days = min(63, len(closes) - 1)  # ~3 trading months
    momentum_pct = ((closes[-1] / closes[-1 - momentum_days]) - 1) * 100 if momentum_days > 0 else None

    beta = ((cache.get("fundamentals") or {}).get(t) or {}).get("beta")

    # Annotated because the values are mixed -- str, float and None -- so the inferred element
    # type collapses to object and the `r["value"] is not None` filter below stops type-checking.
    rows: list[dict] = [
        {"label": "Historical Volatility (ann.)", "value": round(annual_vol * 100, 1), "unit": "%"},
        {"label": "Beta (vs. market)", "value": round(beta, 2) if beta is not None else None, "unit": "x"},
        {"label": "Max Drawdown", "value": round(max_dd * 100, 1), "unit": "%"},
        {"label": "Value at Risk (95%, 1-day)", "value": round(var_95 * 100, 1), "unit": "%"},
        {"label": "Downside Deviation (ann.)", "value": round(downside_dev * 100, 1), "unit": "%"},
        {"label": "Sharpe Ratio", "value": round(sharpe, 2) if sharpe is not None else None, "unit": "x"},
        {"label": "Price Momentum (~3mo)", "value": round(momentum_pct, 1) if momentum_pct is not None else None, "unit": "%"},
    ]
    return [r for r in rows if r["value"] is not None]


# ---------------------------------------------------------------------------
# Return scenarios -- historical distribution, explicitly not a forecast
# ---------------------------------------------------------------------------

SCENARIO_METHODOLOGY = (
    "Illustrative only, not a forecast. Base Case assumes no net price change; Bear and "
    "Bull show how far this stock's own historical volatility (scaled to the chosen "
    "horizon, assuming a normal distribution of returns) suggests it could realistically "
    "move in either direction. This is a volatility-implied range, not a prediction of "
    "direction, and is not a guarantee of what this investment will actually do."
)

_Z_95 = 1.645  # one-sided 95th percentile of a standard normal


def compute_scenarios(ticker: str, capital: float, horizon_months: int) -> list[dict]:
    """Bear/Base/Bull sized entirely from this stock's own historical VOLATILITY, never
    from its historical MEAN RETURN. A trailing-period mean return is a notoriously noisy
    estimator of future drift, and centering "Base Case" on it would extrapolate whatever
    momentum happened to hold over the lookback window -- which reads as a forecast rather
    than a range, and is exactly the "predicting the future" framing this feature must
    avoid. Volatility is a far more stable statistic and is legitimately this stock's own
    history, so Base Case assumes no net drift and Bear/Bull are a symmetric-in-log-space
    band around it, sized by volatility alone.
    """
    t = ticker.upper()
    yf_period, yf_interval = config.PERIOD_MAP[config.ANALYSIS_HISTORY_PERIOD]
    df = yf_client.fetch_history(t, yf_period, yf_interval)
    if df.empty or "Close" not in df:
        return []

    closes = [float(v) for v in df["Close"].dropna()]
    if len(closes) < 20:
        return []

    log_returns = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    n = len(log_returns)
    mean_r = sum(log_returns) / n
    var_daily = sum((r - mean_r) ** 2 for r in log_returns) / n
    sigma_daily = math.sqrt(var_daily)

    horizon_days = max(1, round(horizon_months * 21))
    sigma_h = sigma_daily * math.sqrt(horizon_days)

    cases = {
        "bear": -_Z_95 * sigma_h,
        "base": 0.0,
        "bull": _Z_95 * sigma_h,
    }

    rows = []
    for case, log_ret in cases.items():
        simple_ret = math.exp(log_ret) - 1
        est_value = capital * (1 + simple_ret)
        rows.append({
            "case": case,
            "estReturnPct": round(simple_ret * 100, 1),
            "estValue": round(est_value, 2),
            "gainLoss": round(est_value - capital, 2),
        })
    return rows


# ---------------------------------------------------------------------------
# Deterministic scores
# ---------------------------------------------------------------------------

def bucket_for(score: float) -> str:
    if score >= 8:
        return "strong_positive"
    if score >= 6:
        return "moderate_positive"
    if score >= 4:
        return "neutral"
    if score >= 2:
        return "moderate_negative"
    return "strong_negative"


def _clamp(x, lo=0.0, hi=10.0):
    return max(lo, min(hi, x))


def _ratio_value(ratios: list[dict], label: str) -> float | None:
    for r in ratios:
        if r["label"] == label:
            return r["value"]
    return None


def _quant_value(quant: list[dict], label: str) -> float | None:
    for r in quant:
        if r["label"] == label:
            return r["value"]
    return None


def compute_peer_valuation(ticker: str) -> dict | None:
    """This company's P/E against the median P/E of its own industry peers -- reusing
    server/peers.py's SIC-code-first ranking, the exact same "peer" server/routers/
    model_copilot.py's comps builder uses, so this never quietly means something different.

    Returns None (not a guess) when the ticker isn't in the covered universe, or fewer than
    config.ANALYSIS_VALUATION_MIN_PEERS have a usable positive P/E -- a median of two names
    is not a peer comparison, and compute_scores falls back to a plain fixed-band judgement
    when this returns None, same as every other "missing data degrades the feature, not the
    terminal" path in this app.
    """
    ranked = peers.rank_for(ticker, max_peers=config.ANALYSIS_VALUATION_MAX_PEERS)
    if ranked is None:
        return None

    funds = cache.get("fundamentals") or {}
    peer_pes = [pe for c in ranked["candidates"]
                if (pe := (funds.get(c["ticker"]) or {}).get("pe")) is not None and pe > 0]
    if len(peer_pes) < config.ANALYSIS_VALUATION_MIN_PEERS:
        return None

    peer_pes.sort()
    n = len(peer_pes)
    median = peer_pes[n // 2] if n % 2 else (peer_pes[n // 2 - 1] + peer_pes[n // 2]) / 2
    return {
        "peerMedianPe": round(median, 1),
        "peerCount": n,
        "sameIndustryCount": ranked["matchedOnIndustry"],
    }


def compute_scores(quant: list[dict], ratios: list[dict], fundamentals: dict,
                    peer_valuation: dict | None = None) -> list[dict]:
    """Financial Strength, Valuation, Risk and Momentum -- each 0-10, each computed from
    real inputs with an explicit rule, never asserted by the LLM. A score built on fewer
    than its usual inputs is not flagged here; that gap is what AI Confidence (computed by
    the caller, which also knows whether the LLM narrative succeeded) is for.

    Higher is always better/safer, including for Risk, so the five badges read consistently
    left to right -- "Risk" here means "how safe", not "how much risk".
    """
    scores = []

    net_margin = _ratio_value(ratios, "Net Margin")
    roe = _ratio_value(ratios, "Return on Equity")
    current_ratio = _ratio_value(ratios, "Current Ratio")
    debt_ebitda = _ratio_value(ratios, "Debt / EBITDA")
    interest_cov = _ratio_value(ratios, "Interest Coverage")

    fs_parts = []
    if net_margin is not None:
        fs_parts.append(_clamp(5 + net_margin / 4))
    if roe is not None:
        fs_parts.append(_clamp(5 + roe / 6))
    if current_ratio is not None:
        fs_parts.append(_clamp(current_ratio * 4))
    if debt_ebitda is not None:
        fs_parts.append(_clamp(10 - debt_ebitda))
    fs_value = round(sum(fs_parts) / len(fs_parts), 1) if fs_parts else None
    scores.append({
        "key": "financial_strength", "label": "Financial Strength",
        "value": fs_value, "category": bucket_for(fs_value) if fs_value is not None else "neutral",
        "rationale": (f"Net margin {net_margin:.1f}%, ROE {roe:.1f}%" if net_margin is not None and roe is not None
                       else "Built from whichever of margin, ROE, liquidity and leverage the filing supports.")
                      if fs_value is not None else "Not enough SEC financial data to score.",
    })

    pe = fundamentals.get("pe")
    val_value = None
    val_rationale = "No P/E available to judge valuation."
    if pe is not None and pe > 0:
        if peer_valuation and peer_valuation.get("peerMedianPe"):
            peer_median = peer_valuation["peerMedianPe"]
            ratio = pe / peer_median
            # ratio==1 (in line with peers) -> neutral 5; cheaper than peers -> higher;
            # pricier than peers -> lower. Never a value in isolation, always relative.
            val_value = _clamp(5 + (1 - ratio) * 10)
            basis = ("same-industry" if peer_valuation["sameIndustryCount"] == peer_valuation["peerCount"]
                     else "sector-matched")
            val_rationale = (f"P/E of {pe:.1f} vs a {basis} peer median of {peer_median:.1f} "
                              f"across {peer_valuation['peerCount']} peers -- "
                              f"{'cheaper' if ratio < 1 else 'pricier'} than peers by "
                              f"{abs(1 - ratio) * 100:.0f}%. Not yet compared to this "
                              "company's own valuation history.")
        else:
            # Still no real peer data (fewer than ANALYSIS_VALUATION_MIN_PEERS with a usable
            # P/E) -- degrade to a fixed, admittedly crude band rather than block the score.
            val_value = _clamp(10 - (pe - 10) / 4)
            val_rationale = (f"P/E of {pe:.1f}, judged on a fixed band -- not enough peer P/E "
                              "data to compare against sector peers, and no comparison to "
                              "this company's own valuation history yet.")
    scores.append({
        "key": "valuation", "label": "Valuation",
        "value": round(val_value, 1) if val_value is not None else None,
        "category": bucket_for(val_value) if val_value is not None else "neutral",
        "rationale": val_rationale,
    })

    vol = _quant_value(quant, "Historical Volatility (ann.)")
    beta = _quant_value(quant, "Beta (vs. market)")
    max_dd = _quant_value(quant, "Max Drawdown")
    risk_parts = []
    if vol is not None:
        risk_parts.append(_clamp(10 - vol / 6))
    if beta is not None:
        risk_parts.append(_clamp(10 - abs(beta - 1) * 4))
    if max_dd is not None:
        risk_parts.append(_clamp(10 - abs(max_dd) / 6))
    if debt_ebitda is not None:
        risk_parts.append(_clamp(10 - debt_ebitda))
    if interest_cov is not None:
        risk_parts.append(_clamp(interest_cov))
    risk_value = round(sum(risk_parts) / len(risk_parts), 1) if risk_parts else None
    scores.append({
        "key": "risk", "label": "Risk",
        "value": risk_value, "category": bucket_for(risk_value) if risk_value is not None else "neutral",
        "rationale": "Higher = lower risk. From volatility, beta, drawdown and leverage." if risk_value is not None
                     else "Not enough price history or leverage data to score.",
    })

    momentum = _quant_value(quant, "Price Momentum (~3mo)")
    mom_value = _clamp(5 + momentum / 4) if momentum is not None else None
    scores.append({
        "key": "momentum", "label": "Momentum",
        "value": round(mom_value, 1) if mom_value is not None else None,
        "category": bucket_for(mom_value) if mom_value is not None else "neutral",
        "rationale": f"~3-month price momentum of {momentum:+.1f}%." if momentum is not None
                     else "Not enough price history to score momentum.",
    })

    return scores
