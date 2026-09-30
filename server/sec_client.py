import logging
import re
import time
from collections import Counter
from datetime import date, timedelta
from html import unescape
from urllib.parse import quote

import requests
from defusedxml import ElementTree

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

_CIK: dict[str, str] = {}


def available() -> bool:
    """No API key is required, only a real contact string -- SEC 403s a request without one.
    Mirrors ferc_client.available()/eia_client.available() so a subsystem with no usable
    configuration degrades the same way theirs do, rather than sending a made-up address."""
    return bool(config.SEC_ENABLED and config.SEC_USER_AGENT)


class SECUnavailableError(Exception):
    """EDGAR could not be reached or did not answer usefully -- as distinct from answering.

    `_get` returns None for a timeout, a connection error, a 403 and every non-200 except 429,
    so a caller that only sees an empty list cannot tell "this filer has no 10-K" from "EDGAR
    was down for thirty seconds". That distinction decides whether an unavailable answer is safe
    to CACHE for six hours, which is why it needs a type of its own rather than a falsy return.
    """


class SECRateLimitError(Exception):
    pass


def _get(url: str, *, json: bool = True):
    if not available():
        return None
    try:
        resp = _session.get(url, timeout=(10, 30))
    except Exception as exc:
        log.warning("SEC request failed for %s (%s)", url, type(exc).__name__)
        return None
    if resp.status_code == 429:
        raise SECRateLimitError(url)
    if resp.status_code != 200:
        if resp.status_code == 403:
            log.error("SEC returned 403 for %s -- is config.SEC_USER_AGENT a real contact?", url)
        return None
    try:
        return resp.json() if json else resp.text
    except ValueError:
        return None


def load_cik_map() -> int:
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


_CIK_REPAIRED: set[str] = set()
_ATOM_CIK_RE = re.compile(r"CIK=(\d{1,10})")


def _edgar_cik_by_ticker(ticker: str) -> str | None:
    txt = _get(f"{_WWW}/cgi-bin/browse-edgar?action=getcompany&ticker={quote(ticker)}"
               "&type=10-K&dateb=&owner=include&count=1&output=atom", json=False)
    if not isinstance(txt, str):
        return None
    m = _ATOM_CIK_RE.search(txt)
    return m.group(1).zfill(10) if m else None


def _repair_cik(ticker: str, current: str) -> str:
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


_REV_TAGS = ("RevenuesNetOfInterestExpense", "RevenueFromContractWithCustomerExcludingAssessedTax",
             "Revenues", "SalesRevenueNet")
_EPS_TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")
_SHARE_TAGS = ("CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding")
# Weighted-average DILUTED shares, for disclosure beside the basic count.
#
# Deliberately NOT used for market cap. Market cap wants shares outstanding TODAY against a price
# today; this tag is a weighted AVERAGE over the reporting period, so substituting it would trade
# a small dilution error for a period-mixing one. Measured across large caps the gap is 0.2-0.7%
# -- far less than the 2-6% a treasury-stock-method calculation would show for an option-heavy
# name, because the real TSM inputs (option counts and strikes) are reported on a dimensional
# axis and are therefore absent from companyfacts entirely. So the honest move is to show both
# counts and the gap, and say what a full dilution would need.
_DILUTED_SHARE_TAGS = ("WeightedAverageNumberOfDilutedSharesOutstanding",
                       "WeightedAverageNumberOfDilutedSharesOutstandingAdjustment")

# Comps drivers. EBITDA = operating income + D&A; enterprise value = market cap + total debt
# - cash. Each is a fallback list because filers tag the same line differently (D&A alone has
# four common spellings), tried in order of how cleanly they map to the concept we want.
_OPINC_TAGS = ("OperatingIncomeLoss",)
_DA_TAGS = ("DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
            "DepreciationAndAmortization", "DepreciationAmortizationAndOther",
            "DepreciationDepletionAndAmortizationExcludingNuclearFuel",
            # Last resort: filers that report only a depreciation line and split amortization
            # out (Microsoft, Alphabet). This understates D&A slightly, but the provenance note
            # records that the tag used was 'Depreciation' so the approximation is visible.
            "Depreciation")
# DIFFERENT CONCEPTS, not synonyms -- read with synonyms=False so tuple order decides. The
# fallback here folds in RESTRICTED cash, which is not available to repay debt, so it is a last
# resort rather than an equal alternative.
_CASH_TAGS = ("CashAndCashEquivalentsAtCarryingValue",
              "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents")
# Short-term investments are netted against debt alongside cash, and leaving them out is the
# single most disputable number the engine produced. Every large-cap tech, pharma and insurer
# parks most of its liquidity here: a company with 1bn of cash and 4bn of marketable securities
# had its enterprise value overstated by 4bn, which on 2bn of EBITDA is two full turns.
_STI_TAGS = ("ShortTermInvestments", "MarketableSecuritiesCurrent",
             "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
             "OtherShortTermInvestments")
# `LongTermDebt` is the TOTAL carrying amount including current maturities; `LongTermDebtNoncurrent`
# excludes them. Adding the current portion on top of the former double-counts it, so which tag was
# used has to be known -- see the assembly in fetch_company_facts.
#
# `LongTermDebtAndCapitalLeaseObligations` is the balance-sheet caption a lease-heavy filer uses,
# and it is NONCURRENT (its current maturities carry the matching ...Current tag). Leaving it out
# was not a rounding matter: measured across the rails, NSC and CSX reported no total debt at all
# -- so no enterprise value and n/m on every EV multiple -- and UNP was built off a `LongTermDebt`
# balance seven months stale. All three tag their current balance sheet only this way.
_LTDEBT_TAGS = ("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
                "LongTermDebt")
_CURDEBT_TAGS = ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
                 "DebtCurrent")
# Single-line totals: noncurrent AND current in one tag. Verified against the two halves rather
# than assumed -- CSX reports DebtAndCapitalLeaseObligations 18,864 against 17,162 + 1,702, to
# the million.
_DEBT_COMBINED_TAGS = ("DebtLongtermAndShorttermCombinedAmount",
                       "DebtAndCapitalLeaseObligations")
# The two claims that sit above the common equity and belong IN enterprise value. Omitting them
# understates EV, which understates every EV multiple -- and asymmetrically across a peer set,
# because only some peers have them, so the median is dragged down too.
_MINORITY_TAGS = ("MinorityInterest",
                  "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
_PREFERRED_TAGS = ("PreferredStockValue", "PreferredStockLiquidationPreferenceValue")

# Interest expense. Needed to calibrate a debt schedule's cost of debt against what the company
# actually pays, and later for interest coverage and a WACC build. Filers put it in several
# places: an operating line, a non-operating line, or netted against interest income -- the net
# variants come later because a net figure understates the gross cost.
#
# InterestPaidNet is last and is a DIFFERENT CONCEPT: cash interest paid, off the cash flow
# statement, rather than the accrual in the P&L. They diverge with capitalised interest and
# accruals. It is included because Caterpillar and NextEra tag nothing else non-dimensionally,
# and excluding it would report "no interest" for companies that plainly pay some -- but the
# provenance records the tag actually used, so an auditor sees which concept they were handed.
# Tax-examination interest tags are deliberately not here; they are not a cost of borrowing.
_INTEREST_TAGS = ("InterestExpense", "InterestExpenseDebt", "InterestExpenseNonoperatingNet",
                  "InterestIncomeExpenseNet", "InterestPaidNet")

# Ratio drivers. Every one of these is already inside the companyfacts JSON this module downloads
# whole -- they were simply never pulled -- so a ratio layer costs no extra request.
_COGS_TAGS = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices",
              "CostOfSales")
_GROSS_PROFIT_TAGS = ("GrossProfit",)
_TAX_TAGS = ("IncomeTaxExpenseBenefit",)
# Pre-tax income, so ROIC's NOPAT uses an EFFECTIVE tax rate the filing supports rather than a
# statutory rate someone typed. The first tag is the mouthful US GAAP actually uses.
_PRETAX_TAGS = ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign")
_CUR_ASSETS_TAGS = ("AssetsCurrent",)
_CUR_LIAB_TAGS = ("LiabilitiesCurrent",)
_INVENTORY_TAGS = ("InventoryNet", "InventoryFinishedGoodsNetOfReserves")
_AR_TAGS = ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent",
            "AccountsNotesAndLoansReceivableNetCurrent")
_AP_TAGS = ("AccountsPayableCurrent", "AccountsPayableTradeCurrent",
            "AccountsPayableAndAccruedLiabilitiesCurrent")
_PPE_TAGS = ("PropertyPlantAndEquipmentNet",)
_CAPEX_TAGS = ("PaymentsToAcquirePropertyPlantAndEquipment",
               "PaymentsToAcquireProductiveAssets")

# The three cash-flow sections, for the spreading agent's cash_flow statement. The
# "ContinuingOperations" variants are the filer's alternate tag when there is a discontinued
# operation to strip out; either way the number is the section total the 10-K itself reports.
_CFO_TAGS = ("NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")
_CFI_TAGS = ("NetCashProvidedByUsedInInvestingActivities",
             "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations")
_CFF_TAGS = ("NetCashProvidedByUsedInFinancingActivities",
             "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations")

# The maturity ladder: how much principal falls due in each of the next five years, and beyond.
# These are NOT dimensional -- unlike per-tranche debt detail, which lives on a DebtInstrumentAxis
# and is therefore absent from companyfacts entirely -- so they read through the ordinary _pick
# path. Most filers tag only some of them, so every rung is independently optional.
_MATURITY_TAGS = {
    "y1": ("LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",),
    "y2": ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",),
    "y3": ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",),
    "y4": ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",),
    "y5": ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",),
    "beyond": ("LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive",),
}


def _filing_index_url(accn: str | None) -> str | None:
    """EDGAR folder for a filing. The accession's first 10 digits are the CIK the document
    actually lives under, which sidesteps the ticker-vs-archive CIK mismatch _archive_cik
    exists to resolve."""
    if not accn or not accn[:10].isdigit():
        return None
    return f"{_WWW}/Archives/edgar/data/{int(accn[:10])}/{accn.replace('-', '')}/"


# `tag` is `str | None` because _flow_prov already declares it that way and passes it straight
# through -- the narrower annotation here described the other callers, not this one.
def _prov(p: dict | None, tag: str | None, *, basis: str | None = None) -> dict | None:
    """Filing provenance for one fact point, so a comps driver traces to its source line.

    `basis` is `annual`, `quarterly` or `instant` -- see _pick for why a flow driver has to say
    which. `derived` marks a figure this module computed from other drivers rather than read from a
    filing; claiming a filing line for it would point an auditor at something that is not there.
    """
    if not p:
        return None
    out = {"tag": tag, "form": p.get("form"), "fy": p.get("fy"), "fp": p.get("fp"),
           "end": p.get("end"), "accn": p.get("accn"), "url": _filing_index_url(p.get("accn"))}
    if basis:
        out["basis"] = basis
    return out


def _derived_prov(inputs: tuple[str, ...], how: str) -> dict:
    """Provenance for a figure computed here, naming the drivers it came from."""
    return {"derived": how, "from": list(inputs)}


def _tag_for(facts: dict, tags: tuple[str, ...], unit: str, p: dict | None) -> str:
    """Which of `tags` actually produced point `p`.

    The value paths use _concept_series, which picks whichever tag carries the most recent data
    rather than the first one listed -- so naming a representative tag in the provenance would
    mislabel any filer that reports under one of the alternates. A company using SalesRevenueNet
    would have been traced to "Revenues", pointing an auditor at a line its filing does not have.
    """
    if not p:
        return tags[0]
    for tag in tags:
        for q in _concept_points(facts, (tag,), unit):
            if (q.get("end") == p.get("end") and q.get("val") == p.get("val")
                    and q.get("accn") == p.get("accn")):
                return tag
    return tags[0]


# How far behind a filer's own most recent reporting a figure may be and still be offered as
# current. Two years is deliberately generous -- a full year plus filing lag plus room -- because
# the target is abandoned data, not merely lagging data.
_STALE_MONTHS = 24

# The same test against the calendar. A live filer is never near this -- it exists to stop a
# company that stopped filing from serving its last-ever figures as though they were current.
# Wider than the relative window because a slow annual filer can legitimately be well behind.
_ABSOLUTE_STALE_MONTHS = 30


def _latest_end(facts: dict) -> str | None:
    """The most recent period this filer reported anything for: the yardstick for staleness.

    Anchored on more than revenue. A filer whose revenue tags we happen not to match would
    otherwise yield no reference at all, and the staleness check below would silently do nothing
    for that company -- a guard that quietly stops guarding is worse than no guard, because the
    payload looks identically trustworthy either way. `Assets` is the backstop: every filer tags
    it, every period.
    """
    ends = [p["end"] for p in _concept_points(facts, _REV_TAGS, "USD") if p.get("end")]
    if not ends:
        ends = [p["end"] for p in _concept_points(facts, ("Assets",), "USD") if p.get("end")]
    return max(ends, default=None)


def _months_apart(earlier: str, later: str) -> int:
    try:
        ey, em = int(earlier[:4]), int(earlier[5:7])
        ly, lm = int(later[:4]), int(later[5:7])
    except (ValueError, IndexError):
        return 0
    return (ly - ey) * 12 + (lm - em)


def _prior_instant(facts: dict, tags: tuple[str, ...], *, synonyms: bool = True,
                   unit: str = "USD"):
    """The same balance a year earlier, for averaging.

    A return ratio pairs a FLOW earned across the year with a STOCK measured at one instant, so
    the denominator belongs on an AVERAGE balance -- every CFA text, every credit committee, every
    bank's ratio page. Using the closing balance understates ROE for a company that grew its book
    value and overstates it for one that bought back stock, by 5-15% in ordinary cases and far
    more after a large buyback.

    Returns None when no balance roughly a year back exists, so the caller can fall back to
    period-end and SAY so rather than silently averaging against a figure from the wrong date.
    """
    latest_val, latest_src = _pick(facts, tags, instant=True, unit=unit, synonyms=synonyms)
    if latest_val is None or not (latest_src or {}).get("end"):
        return None, None
    tag, latest_end = latest_src.get("tag"), latest_src["end"]
    points = _concept_points(facts, (tag,), unit) if tag else []
    # 9 to 15 months back: wide enough for a 52/53-week calendar and a shifted quarter end,
    # narrow enough that it cannot pick up the year before that.
    candidates = [p for p in points
                  if p.get("end") and 9 <= _months_apart(p["end"], latest_end) <= 15]
    if not candidates:
        return None, None
    prior = max(candidates, key=lambda p: p["end"])
    return prior.get("val"), _prov(prior, tag, basis="instant")


def _pick_at(facts: dict, tags: tuple[str, ...], end: str, unit: str = "USD"):
    """The first tag in strict order reporting a balance AS AT `end`.

    A balance sheet is struck at one date, so the two halves of a debt total have to come from
    the same one. Picking each half independently is how AT&T ended up pairing a June noncurrent
    balance with a December current portion -- a sum of two dates, presented as a balance.
    """
    for tag in tags:
        for p in _concept_points(facts, (tag,), unit):
            if p.get("end") == end and p.get("val") is not None:
                return p["val"], _prov(p, tag, basis="instant")
    return None, None


def _flow_prov(annual_point: dict | None, tag: str | None, ltm: tuple[float, str] | None):
    """Provenance for a flow that is trailing where possible and annual otherwise.

    The basis and the period end are the whole point: "revenue" on a stale fiscal year and
    "revenue" on a trailing twelve months are different claims, and a reader cannot tell them
    apart from the number alone.
    """
    prov = _prov(annual_point, tag, basis="annual")
    if not prov or ltm is None:
        return prov
    prov = dict(prov)
    prov.update(basis="ltm", end=ltm[1],
                note="trailing twelve months, summed from the filer's own quarters")
    return prov


def _pick_ltm(facts: dict, tags: tuple[str, ...], *, unit: str = "USD", synonyms: bool = True):
    """A flow driver on a TRAILING TWELVE MONTH basis, falling back to the fiscal year.

    This is what a comps table should quote. The provenance says which basis was used and the
    period it runs to, because "revenue" on a stale fiscal year and "revenue" on a trailing twelve
    months are different claims and a reader cannot tell them apart from the number.

    Falls back rather than failing: a filer with too few tagged quarters still gets its annual
    figure, labelled `annual` so the sheet can say so.
    """
    # Which tag to read is settled on the annual basis first, so a tag migration is resolved by
    # the same ranking as everywhere else -- then LTM is built from that tag's own quarters.
    annual_val, annual_src = _pick(facts, tags, instant=False, unit=unit, synonyms=synonyms)
    if annual_val is None:
        return None, None
    tag = (annual_src or {}).get("tag")
    ltm = _ltm(_concept_points(facts, (tag,), unit)) if tag else None
    if ltm is None:
        return annual_val, annual_src
    value, end = ltm
    src = dict(annual_src or {})
    src.update(basis="ltm", end=end,
               note="trailing twelve months, summed from the filer's own quarters")
    return value, src


def _pick(facts: dict, tags: tuple[str, ...], *, instant: bool, unit: str = "USD",
          synonyms: bool = True):
    """Best value across `tags`, with its provenance: freshest data wins, not first tag listed.

    `instant` picks a point-in-time balance-sheet figure (cash, debt); otherwise the latest annual
    flow, falling back to the latest flow of any duration when a filer tags no full year.

    That fallback is why the provenance carries a `basis`. A flow driver can silently be a single
    QUARTER, and pairing a quarterly operating income with an annual revenue understates a margin
    roughly fourfold -- an error that looks entirely plausible on the page. Consumers can now see
    which they were handed instead of assuming.

    **Why this ranks rather than taking the first tag with data.** Filers migrate tags, and the old
    one keeps its history forever: Microsoft reported `CostOfRevenue` through FY2017 and has used
    `CostOfGoodsAndServicesSold` since, so a first-match loop returned 34.3bn -- an eight-year-old
    figure -- beside FY2025 revenue of 281.7bn. Nothing in the payload said the two were years
    apart, and gross margin came out 28% too high while looking entirely ordinary. Every
    multi-tag driver had this, not just cost of revenue.

    Ranking is (annual before quarterly, then most recent period, then tag order). Tag order still
    decides between tags a filer reports for the SAME period, which is the preference the tuple was
    written to express; it just no longer outranks being current.

    **`synonyms=False` turns the ranking off, and some lists need that.** Freshness-first is right
    when the alternates name the SAME concept and the filer simply migrated between them. It is
    wrong when they name DIFFERENT concepts, because then which one is fresher is an accident of
    filing mechanics and it silently changes what the figure means:

      * `_CASH_TAGS` -- the fallback includes RESTRICTED cash, which cannot be used to retire debt.
      * `_LTDEBT_TAGS` -- `LongTermDebt` already includes current maturities; `LongTermDebtNoncurrent`
        does not. Picking the wrong one double-counts or omits the current portion.
      * `_EPS_TAGS` -- diluted and basic are different numbers, and the tuple order is the answer.

    For those, the first tag with data wins, which is what the tuple order was always meant to say.
    """
    if not synonyms:
        for tag in tags:
            val, prov = _pick(facts, (tag,), instant=instant, unit=unit)
            if val is not None:
                return val, prov
        return None, None

    best = None
    for i, tag in enumerate(tags):
        pts = _concept_points(facts, (tag,), unit)
        if not pts:
            continue
        basis: str | None
        if instant:
            p, basis = _latest(pts), "instant"
        else:
            annual = _latest(_annual(pts))
            if annual is not None:
                p, basis = annual, "annual"
            else:
                p, basis = _latest_flow(pts)
        if p is None or p.get("val") is None:
            continue
        # `basis == "annual"` rather than `!= "quarterly"`: identical while basis had only two
        # values, but _flow_basis can now return None for a duration it cannot name, and an
        # unnamed one must not outrank a real quarter the way an annual figure does.
        # -i so that, at equal freshness, the EARLIER tag in the tuple sorts higher.
        key = (basis == "annual", p.get("end") or "", -i)
        if best is None or key > best[0]:
            best = (key, p["val"], _prov(p, tag, basis=basis))
    if best is None:
        return None, None

    # Abandoned concepts, dropped rather than served. Caterpillar tagged GrossProfit only
    # QUARTERLY and stopped in 2020, so the quarterly fallback offered a Q4-2020 figure beside
    # FY2025 revenue: a 4% gross margin against a real ~34%, with a `basis` of "quarterly" that
    # was true and still told the reader nothing about it being five years old. Absent is the
    # honest answer -- the engine's rule is that a missing driver becomes a question, never a
    # guess, and a stale number is a guess wearing a citation.
    ref, end = _latest_end(facts), best[0][1]
    if ref and end and _months_apart(end, ref) > _STALE_MONTHS:
        return None, None
    # And against TODAY, not only against the filer. Measuring staleness relative to a company's
    # own last report means a company that was acquired, delisted or went dark in 2019 has all of
    # its 2018-2019 figures within two years of ITSELF -- so they pass cleanly and get served
    # against a 2026 share price with full provenance and no warning.
    if end and _months_apart(end, date.today().isoformat()) > _ABSOLUTE_STALE_MONTHS:
        return None, None
    return best[1], best[2]


def _supersede(points: list[dict]) -> tuple[list[dict], list[dict]]:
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
                "start": _start,
                "end": end,
                "from": prior[-1].get("val"),
                "to": winner.get("val"),
                "filed": winner.get("filed"),
            })
    kept.sort(key=lambda p: p["end"])
    restated.sort(key=lambda r: r["end"])
    return kept, restated


def _concept_points(facts: dict, tags: tuple[str, ...], unit: str) -> list[dict]:
    return _concept_series(facts, tags, unit)[0]


def _concept_series(facts: dict, tags: tuple[str, ...], unit: str) -> tuple[list[dict], list[dict]]:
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
    s, e = p.get("start"), p.get("end")
    if not s or not e:
        return None
    try:
        return (date.fromisoformat(e) - date.fromisoformat(s)).days
    except ValueError:
        return None


# `(_dur_days(p) or 0) and ...` called _dur_days twice, so the None check could not narrow the
# second call. Bound once with a walrus: `d` falsy covers both None (unparseable or missing
# dates) and 0 (a zero-length period), which is exactly what `or 0` covered before.
def _quarterly(points: list[dict]) -> list[dict]:
    return [p for p in points if (d := _dur_days(p)) and 80 <= d <= 100]


def _annual(points: list[dict]) -> list[dict]:
    return [p for p in points if (d := _dur_days(p)) and 340 <= d <= 380]


def _flow_basis(p: dict | None) -> str | None:
    """`annual`, `quarterly`, or None when the point is neither.

    Three-way on purpose. The two-way version -- anything that is not annual is quarterly --
    has no honest answer for a half-year point, and a 6-K H1 figure labelled `quarterly` is a
    figure claiming to be a quarter of the year it actually covers half of.

    None means the duration is not one this system can name, and `_prov` writes no `basis` key
    at all in that case. An absent basis is a question the renderer can ask; a wrong one is a
    claim it will repeat.

    Reuses _quarterly/_annual rather than restating their day ranges, so a boundary can only
    ever be changed in one place.
    """
    if not p:
        return None
    if _quarterly([p]):
        return "quarterly"
    if _annual([p]):
        return "annual"
    return None


def _instant_basis(p: dict | None) -> str | None:
    """`instant` only when the point really is one -- a balance-sheet value measured AT a date.

    Same class of bug as the flow basis, one notch smaller. `assets`, `liabilities` and `equity`
    were labelled `basis="instant"` unconditionally, having been taken by `_latest(...)` with no
    check on what they were. In practice the exposure is theoretical rather than live: filers tag
    Assets and StockholdersEquity as instants, so the points carry no `start` and the assertion
    happens to be true. It is still an assertion, and it is the one that would be wrong the day a
    duration-bearing point appeared under a balance-sheet tag.

    A point with no `start` is an instant. A point with one covers a span and is not, whatever
    the tag is called.
    """
    if not p or not p.get("end"):
        return None
    return None if p.get("start") else "instant"


def _latest_flow(points: list[dict]) -> tuple[dict | None, str | None]:
    """The most recent flow point, and the basis it ACTUALLY covers.

    The basis used to be asserted by the caller rather than detected here, and it was wrong for
    a whole class of filer. `_latest(_quarterly(points)) or _latest(points)` falls through to
    the second arm for anyone who tags no quarters -- a 20-F filer, say -- and returns a 365-day
    annual point. fetch_company_facts then labelled it `basis="quarterly"` unconditionally, so
    an annual EPS shipped as a quarterly one, in the same payload where `revAnnual` -- built
    from the same points through a detecting path -- correctly said `annual`. The dict
    contradicted itself.

    `_pick` had already been forced to fix exactly this: its own comment records a Caterpillar
    figure whose wrong basis produced "a 4% gross margin against a real ~34%". That fix never
    propagated here, and this function had no tests at all.
    """
    p = _latest(_quarterly(points)) or _latest(points)
    return p, _flow_basis(p)


# How far apart two consecutive quarter-ends may be and still count as contiguous. Fiscal quarters
# run 13 weeks but 52/53-week calendars and month-end conventions move the boundary around.
_QUARTER_GAP_DAYS = 110


def _ltm(points: list[dict]) -> tuple[float, str] | None:
    """Trailing twelve months, and the period end it runs to. None when it cannot be built.

    This is the figure a comps table needs and the one the engine did not have. Every income
    driver was the last completed FISCAL YEAR, so on 26 July a December filer was quoted on
    FY2025 -- seven months stale -- and a June filer on figures thirteen months old, both against
    a live share price and a current-quarter balance sheet. `epsTTM` claimed to be trailing and
    was not: it returned the latest annual figure whenever one existed, which for a 10-K filer is
    always.

    Construction is the standard one, and it works around the fact that **filers do not tag a
    standalone Q4**: they tag the full year. So each year's Q4 is DERIVED as
    `FY - (Q1 + Q2 + Q3)`, the derived quarters are merged with the reported ones, and the last
    four contiguous quarters are summed.

    Returns None rather than guessing when the quarters do not line up -- a caller that cannot
    have LTM should fall back to the fiscal year and SAY so, not receive a number assembled from
    a gap.
    """
    quarters = {p["end"]: p for p in _quarterly(points) if isinstance(p.get("val"), (int, float))}

    # Derive the missing Q4 of each fiscal year from the year less its first three quarters.
    for year in _annual(points):
        y_start, y_end = year.get("start"), year.get("end")
        if not (y_start and y_end) or y_end in quarters:
            continue
        inside = [p for p in quarters.values()
                  if p.get("start") and y_start <= p["start"] < y_end and p["end"] <= y_end]
        if len(inside) != 3:
            continue
        q4_start = max(p["end"] for p in inside)
        quarters[y_end] = {**year, "start": q4_start, "end": y_end,
                           "val": year["val"] - sum(p["val"] for p in inside),
                           "derived": "Q4 = fiscal year less Q1-Q3"}

    ordered = sorted(quarters.values(), key=lambda p: p["end"])
    if len(ordered) < 4:
        return _ltm_from_ytd(points)
    window = ordered[-4:]
    for earlier, later in zip(window, window[1:]):
        try:
            gap = (date.fromisoformat(later["end"]) - date.fromisoformat(earlier["end"])).days
        except ValueError:
            return _ltm_from_ytd(points)
        if gap > _QUARTER_GAP_DAYS:
            return _ltm_from_ytd(points)
    return sum(p["val"] for p in window), window[-1]["end"]


def _ltm_from_ytd(points: list[dict]) -> tuple[float, str] | None:
    """The other standard construction: prior fiscal year + this year to date - last year to date.

    Needed because a large minority of filers tag their cash-flow lines ONLY cumulatively. Norfolk
    Southern is the case that surfaced it: it reports D&A as 3, 6 and 9-month year-to-date figures
    and never as a discrete quarter, so the quarter-stitching path above found two points where it
    needs four and gave up -- leaving NSC with no D&A, therefore no EBITDA, therefore n/m EV/EBITDA
    in a rail peer set where EV/EBITDA is the multiple that matters.

    Where both constructions are available they agree: CSX reports discrete quarters as well, and
    both routes return 1,654 to 2026-06-30 to the million. So this is a second road to the same
    place, not a looser approximation, and it stays a FALLBACK so the primary path's behaviour is
    unchanged.
    """
    annuals = sorted(_annual(points), key=lambda p: p["end"])
    if not annuals:
        return None
    fy = annuals[-1]
    if not (fy.get("start") and fy.get("end")):
        return None
    try:
        next_start = (date.fromisoformat(fy["end"]) + timedelta(days=1)).isoformat()
        fy_start = date.fromisoformat(fy["start"])
    except ValueError:
        return None

    def _span(p):
        try:
            return (date.fromisoformat(p["end"]) - date.fromisoformat(p["start"])).days
        except (ValueError, TypeError, KeyError):
            return None

    # This year to date: the cumulative point that starts the day the fiscal year did. That start
    # date is what distinguishes it from a discrete quarter ending on the same day.
    ytd = [p for p in points
           if p.get("start") and abs(_months_apart(p["start"], next_start)) == 0
           and p["start"][8:10] == next_start[8:10] and (_span(p) or 0) > 0
           and isinstance(p.get("val"), (int, float))]
    if not ytd:
        return None
    cur = max(ytd, key=lambda p: p["end"])
    cur_span = _span(cur)
    if cur_span is None or cur_span >= 350:      # a full year is not a year TO DATE
        return None

    # Last year's same stretch: same fiscal-year start, and the same number of days give or take
    # a 52/53-week calendar's drift.
    prior = [p for p in points
             if p.get("start") == fy["start"] and isinstance(p.get("val"), (int, float))
             and _span(p) is not None and abs(_span(p) - cur_span) <= 7]
    if not prior:
        return None
    last = max(prior, key=lambda p: p["end"])
    if _months_apart(last["end"], cur["end"]) not in (11, 12, 13):
        return None
    if fy_start.year >= date.fromisoformat(cur["end"]).year:
        return None
    return fy["val"] + cur["val"] - last["val"], cur["end"]


def _restatements_for(restated: list[dict], ends: set) -> list[dict]:
    if not ends:
        return []
    seen, out = set(), []
    for r in restated:
        if r["end"] in ends and r["end"] not in seen:
            seen.add(r["end"])
            out.append(r)
    return out


def _eps_ttm(points: list[dict]) -> tuple[float, str, str] | None:
    """EPS on a genuinely trailing basis, falling back to the latest annual figure.

    Returns `(value, basis, end)` -- basis being `ltm` or `annual`, end the period it closes on.

    This used to check for an annual point FIRST and return it, so for any 10-K filer -- which is
    every operating company in the universe -- `epsTTM` was simply the last fiscal year. The name
    asserted trailing and the value was not, which is worse than not having the field: a reviewer
    reading the payload stops looking.

    `_ltm` derives the untagged Q4 from the fiscal year, so a December filer can now produce a
    real trailing figure rather than falling straight through to the annual one.

    The fallback still exists, though, and used to be invisible: it returned a bare float, and the
    provenance beside it was one fixed sentence naming BOTH routes without saying which had been
    taken. So a fiscal year could ship under a field called `epsTTM` with nothing in the payload
    able to contradict it -- the same defect this function was written to fix, moved one layer out
    into the metadata. Reporting the basis is what makes the fallback honest rather than silent,
    and it is what lets the panel label the figure instead of guessing at it.

    The period end travels for the same reason `_flow_prov` carries one: "trailing twelve months"
    is not a claim a reader can check without knowing which twelve.
    """
    if not points:
        return None
    ltm = _ltm(points)
    if ltm is not None:
        return ltm[0], "ltm", ltm[1]
    annual = _annual(points)
    if not annual:
        return None
    last = annual[-1]
    val = last.get("val")
    return (val, "annual", last.get("end") or "") if val is not None else None


def _eps_ttm_prov(ttm: tuple[float, str, str] | None) -> dict | None:
    """Provenance for `epsTTM` that states the route actually taken, not the routes available.

    Two figures with different meanings ship under one field name, so one fixed description cannot
    serve both: `ltm` is four contiguous quarters and is what the field name promises, while
    `annual` is a single fiscal year the field name misdescribes. The reader is entitled to know
    which one they are looking at -- and this is the field the panel reads to decide whether it may
    print the words "trailing twelve months" beside the number.
    """
    if ttm is None:
        return None
    _, basis, end = ttm
    if basis == "ltm":
        prov = _derived_prov(
            ("eps",),
            "trailing twelve months, summed from the filer's own quarters with Q4 derived from "
            "the fiscal year")
    else:
        prov = _derived_prov(
            ("eps",),
            "the latest fiscal year -- the filer's quarters do not support a trailing twelve "
            "month figure, so this is NOT one")
    prov["basis"] = basis
    if end:
        prov["end"] = end
    return prov


def _assemble_debt(facts: dict):
    """Total debt as at ONE balance-sheet date, with provenance for every line it came from.

    Three shapes of filing, and the engine has to tell them apart because each is wrong when
    read as another:

      * a single combined tag (noncurrent AND current in one line);
      * `LongTermDebt`, which ALREADY includes current maturities;
      * a noncurrent caption plus a separate current-maturities line, which must be summed.

    Returns (total, source) or (None, None) when the filer tags none of them recently enough --
    which is the honest answer, and renders as n/m rather than as an enterprise value built on a
    figure from another decade.
    """
    combined_debt, combined_src = _pick(facts, _DEBT_COMBINED_TAGS, instant=True)
    lt_debt, lt_debt_src = _pick(facts, _LTDEBT_TAGS, instant=True, synonyms=False)
    cur_debt, cur_src = _pick(facts, _CURDEBT_TAGS, instant=True, synonyms=False)

    # Two ways to reach total debt, and the fresher one wins. Combined-first was wrong for the
    # rails: NSC still tags DebtAndCapitalLeaseObligations at its fiscal year end while the two
    # halves are current to the last 10-Q, so the single-line total was seven months behind a
    # live share price.
    built_debt, built_src = None, None
    if lt_debt is not None:
        # `LongTermDebt` is the TOTAL including current maturities, so adding the current portion
        # on top double-counts it -- and because the tag chosen could flip between refreshes, the
        # debt figure changed definition without the filing changing at all.
        lt_tag = (lt_debt_src or {}).get("tag")
        lt_end = (lt_debt_src or {}).get("end")
        if lt_tag == "LongTermDebt":
            built_debt = lt_debt
            built_src = dict(lt_debt_src or {})
            built_src["note"] = ("LongTermDebt already includes current maturities, so the "
                                 "current portion is NOT added on top")
        else:
            # The current portion AS AT the same date. `cur_debt` was picked independently and
            # can sit on a different balance sheet; summing the two would be a total as at no
            # date at all.
            matched, matched_src = ((cur_debt, cur_src) if lt_end is None
                                    else _pick_at(facts, _CURDEBT_TAGS, lt_end))
            built_debt = lt_debt + (matched or 0)
            # A sum of two filing lines must trace to both. Naming only the long-term half sent an
            # auditor to a figure smaller than the one in the workbook, with nothing saying why.
            built_src = dict(lt_debt_src or {})
            if matched is not None and matched_src:
                built_src["plus"] = {k: matched_src.get(k)
                                     for k in ("tag", "form", "fy", "fp", "accn", "end")}
                built_src["note"] = "long-term debt plus the current portion; both lines listed"
            elif cur_debt is not None:
                # There IS a current portion, on another date, and it is deliberately left out
                # rather than summed across balance sheets. Total debt is understated, and the
                # note says so instead of the reader discovering it from the filing.
                built_src["note"] = (
                    f"noncurrent balance only -- the current portion is tagged as at "
                    f"{(cur_src or {}).get('end')}, not {lt_end}, and summing two balance-sheet "
                    f"dates would not be a total as at either")

    candidates = [(v, s) for v, s in ((combined_debt, combined_src), (built_debt, built_src))
                  if v is not None]
    if candidates:
        total_debt, debt_src = max(candidates, key=lambda c: (c[1] or {}).get("end") or "")
    else:
        total_debt, debt_src = None, None

    return total_debt, debt_src


# Containers and metadata rather than measurements, so they are not part of any count.
_NON_FIGURE_KEYS = frozenset({"asOf", "trend", "sources", "restated", "debtMaturities",
                              "sourcing"})


def _sourcing_summary(out: dict, sources: dict) -> dict:
    """How much of this payload traces to a filing -- counted, not asserted.

    Distinct from the per-ratio counts `analysis.py` reports: this one is about the `/api/sec`
    payload the company page renders, so the panel can state its own sourcing rather than leaving
    the reader to expand every row.

    **The denominator is the whole difficulty.** `sources` drops falsy entries, so "we hold no
    provenance for this figure" and "the filer does not report this figure" are the same absence
    in it. A percentage over `len(sources)` would therefore score a filer that reports ten fewer
    drivers HIGHER than one that reports them all -- coverage read as traceability, which is
    exactly backwards. This counts over the payload's own fields instead: `fetch_company_facts`
    returns every key whether or not the filer supplied it, so the set cannot drift as figures are
    added, and a `None` is recorded as not reported rather than quietly leaving the count.

    **`reported` and `derived`, never "estimated".** Nothing here is estimated. A derived figure is
    arithmetic over reported ones -- EBITDA is operating income plus D&A -- and it names its
    inputs. Calling that an estimate would overstate its uncertainty and imply a model that does
    not exist.

    **`reportedPct` is not a confidence score and must not be presented as one.** It says what
    share of the figures served were read from a filing rather than computed here. It says nothing
    about whether the filer's own number is right, whether the tag was the one an analyst would
    have picked, or how old it is -- `asOf`, `basis` and `restated` carry those, separately.

    `untraced` is the number worth watching: a figure served with NO provenance entry at all.
    Writing this function is what found the last three (see the call site above); it should stay
    zero, and a non-zero value is a bug here rather than a property of the filer.
    """
    reported = derived = untraced = with_basis = 0
    not_reported = []
    for key, val in out.items():
        if key in _NON_FIGURE_KEYS:
            continue
        if val is None:
            not_reported.append(key)
            continue
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        src = sources.get(key)
        if not src:
            untraced += 1
        elif src.get("derived"):
            derived += 1
        else:
            reported += 1
        if src and src.get("basis"):
            with_basis += 1

    served = reported + derived + untraced
    restated = out.get("restated") or {}
    return {
        "figuresServed": served,
        "reported": reported,
        "derived": derived,
        "untraced": untraced,
        # Named, not counted, so a consumer can say WHICH figures the filing does not provide --
        # the same answer `_build_ratios` gives as `driversTheFilingDoesNotProvide`.
        "notReported": sorted(not_reported),
        # A separate number from `reported`, and not a substitute for it: a figure can be read
        # from a filing and still not identify the period it covers.
        "basisStated": with_basis,
        "reportedPct": round(100 * reported / served, 1) if served else None,
        # Bounded on purpose. Restatement history is built for revenue and EPS only, so an empty
        # `restatedFigures` must not be read as "nothing in this payload was ever restated".
        "restatementCheckedFor": sorted(restated),
        "restatedFigures": sorted(k for k, v in restated.items() if v),
    }


def fetch_company_facts(ticker: str) -> dict:
    cik = _cik(ticker)
    if not cik:
        return {}

    def _facts_for(c):
        d = _get(f"{_SEC}/api/xbrl/companyfacts/CIK{c}.json")
        return d.get("facts") or {} if isinstance(d, dict) else None

    facts = _facts_for(cik)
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
    # A year-earlier balance for each stock a return ratio divides by, so the denominator can be
    # an AVERAGE rather than a point-in-time closing figure.
    equity_prior, equity_prior_src = _prior_instant(facts, ("StockholdersEquity",))
    assets_prior, assets_prior_src = _prior_instant(facts, ("Assets",))
    debt_prior, debt_prior_src = _prior_instant(facts, _LTDEBT_TAGS, synonyms=False)
    cash_prior, cash_prior_src = _prior_instant(facts, _CASH_TAGS, synonyms=False)

    rev, rev_basis = _latest_flow(rev_pts)
    ni, ni_basis = _latest_flow(ni_pts)
    eps, eps_basis = _latest_flow(eps_pts)
    shares = _latest(share_pts)
    diluted_shares, diluted_src = _pick(facts, _DILUTED_SHARE_TAGS, instant=False, unit="shares")

    # Comps drivers, each with provenance. EBITDA and net debt are only formed when both of
    # their components are present -- a missing piece leaves the field None so comps can render
    # n/m rather than a fabricated multiple (banks, for instance, tag none of these cleanly).
    # Comps quote a live price, so the income figures beside it must be TRAILING, not the last
    # completed fiscal year. Each falls back to the year when the quarters do not support an
    # LTM, and the provenance records which basis was used.
    op_inc, op_inc_src = _pick_ltm(facts, _OPINC_TAGS)
    da, da_src = _pick_ltm(facts, _DA_TAGS)
    # synonyms=False: these tuples hold DIFFERENT concepts, so tuple order must decide rather than
    # whichever tag the filer happened to update most recently.
    cash_amt, cash_src = _pick(facts, _CASH_TAGS, instant=True, synonyms=False)
    sti, sti_src = _pick(facts, _STI_TAGS, instant=True)
    minority, minority_src = _pick(facts, _MINORITY_TAGS, instant=True, synonyms=False)
    preferred, preferred_src = _pick(facts, _PREFERRED_TAGS, instant=True, synonyms=False)

    # Cash available to retire debt: cash equivalents plus short-term investments. Both are netted
    # in the enterprise value bridge, and omitting the second overstated EV for every company that
    # holds its liquidity in marketable securities rather than in the bank.
    if cash_amt is not None and sti is not None:
        cash_total = cash_amt + sti
        cash_total_src = dict(cash_src or {})
        cash_total_src["plus"] = {k: (sti_src or {}).get(k)
                                  for k in ("tag", "form", "fy", "fp", "accn")}
        cash_total_src["note"] = "cash and equivalents plus short-term investments"
    else:
        cash_total, cash_total_src = cash_amt, cash_src

    total_debt, debt_src = _assemble_debt(facts)

    interest, interest_src = _pick(facts, _INTEREST_TAGS, instant=False)

    # Ratio drivers. Flows are annual where the filer tags a year (the basis is recorded either
    # way); balance-sheet items are the latest instant.
    cogs, cogs_src = _pick(facts, _COGS_TAGS, instant=False)
    gross_profit, gross_profit_src = _pick(facts, _GROSS_PROFIT_TAGS, instant=False)
    tax_expense, tax_src = _pick(facts, _TAX_TAGS, instant=False)
    pretax, pretax_src = _pick(facts, _PRETAX_TAGS, instant=False)
    cur_assets, cur_assets_src = _pick(facts, _CUR_ASSETS_TAGS, instant=True)
    cur_liab, cur_liab_src = _pick(facts, _CUR_LIAB_TAGS, instant=True)
    inventory, inventory_src = _pick(facts, _INVENTORY_TAGS, instant=True)
    receivables, receivables_src = _pick(facts, _AR_TAGS, instant=True)
    payables, payables_src = _pick(facts, _AP_TAGS, instant=True)
    ppe, ppe_src = _pick(facts, _PPE_TAGS, instant=True)
    capex, capex_src = _pick(facts, _CAPEX_TAGS, instant=False)
    cfo, cfo_src = _pick(facts, _CFO_TAGS, instant=False)
    cfi, cfi_src = _pick(facts, _CFI_TAGS, instant=False)
    cff, cff_src = _pick(facts, _CFF_TAGS, instant=False)
    maturities, maturity_src = {}, {}
    for rung, tags in _MATURITY_TAGS.items():
        val, src = _pick(facts, tags, instant=True)
        if val is not None:
            maturities[rung] = val
            maturity_src[rung] = src

    ebitda = op_inc + da if (op_inc is not None and da is not None) else None
    net_debt = (total_debt - cash_total
                if (total_debt is not None and cash_total is not None) else None)

    # Comps multiply against a consistent ANNUAL basis. The headline rev/ni above are the
    # latest quarterly flow (what the terminal displays); pairing quarterly revenue with annual
    # EBITDA in a multiple would overstate EV/Revenue ~4x, so pull the latest full-year figures
    # from the same series for the comps drivers.
    # revAnnual/netIncomeAnnual keep their names -- consumers depend on them -- but now carry
    # the trailing figure where one can be built, with the basis stated in `sources`. Quoting
    # a fiscal-year revenue against a live share price is the single least defensible thing a
    # comps table can do, and it was doing it by up to thirteen months.
    rev_annual_p = _latest(_annual(rev_pts))
    ni_annual_p = _latest(_annual(ni_pts))
    rev_ltm = _ltm(rev_pts)
    ni_ltm = _ltm(ni_pts)
    rev_annual = rev_ltm[0] if rev_ltm else (rev_annual_p["val"] if rev_annual_p else None)
    ni_annual = ni_ltm[0] if ni_ltm else (ni_annual_p["val"] if ni_annual_p else None)

    trend = [{"end": p["end"], "rev": p["val"]} for p in _quarterly(rev_pts)[-5:]]

    eps_ttm = _eps_ttm(eps_pts)

    # Every figure the payload carries gets an entry: read from a filing, or explicitly marked as
    # computed here. A driver with no entry at all reads as untraceable, which is the state ROE and
    # ROA denominators were in before -- present in the payload, absent from the audit trail.
    sources = {k: v for k, v in {
        "rev": _prov(rev, _tag_for(facts, _REV_TAGS, "USD", rev), basis=rev_basis),
        "revAnnual": _flow_prov(rev_annual_p, _tag_for(facts, _REV_TAGS, "USD", rev_annual_p),
                                rev_ltm),
        "netIncome": _prov(ni, "NetIncomeLoss", basis=ni_basis),
        "netIncomeAnnual": _flow_prov(ni_annual_p, "NetIncomeLoss", ni_ltm),
        "eps": _prov(eps, _tag_for(facts, _EPS_TAGS, "USD/shares", eps), basis=eps_basis),
        "shares": _prov(shares, _tag_for(facts, _SHARE_TAGS, "shares", shares),
                        basis="instant"),
        "dilutedShares": diluted_src,
        "equityPrior": equity_prior_src,
        "assetsPrior": assets_prior_src,
        # These two had their source computed at the call site and thrown away behind a leading
        # underscore, so the payload served a prior-year debt and cash balance that traced to
        # nothing. A return-ratio denominator with no provenance is the state the comment below
        # says this block exists to prevent.
        "totalDebtPrior": debt_prior_src,
        "cashPrior": cash_prior_src,
        "assets": _prov(assets, "Assets", basis=_instant_basis(assets)),
        "liabilities": _prov(liab, "Liabilities", basis=_instant_basis(liab)),
        "equity": _prov(equity, "StockholdersEquity", basis=_instant_basis(equity)),
        "operatingIncome": op_inc_src,
        "da": da_src,
        "cash": cash_total_src,
        # The component, distinct from the combined `cash` entry above: that one's `plus` block
        # describes the sum, and `cashAndEquivalents` is served as its own figure.
        "cashAndEquivalents": cash_src,
        "shortTermInvestments": sti_src,
        "minorityInterest": minority_src,
        "preferredStock": preferred_src,
        "totalDebt": debt_src,
        "interestExpense": interest_src,
        "debtMaturities": ({"rungs": maturity_src} if maturity_src else None),
        "cogs": cogs_src,
        "grossProfit": gross_profit_src,
        "taxExpense": tax_src,
        "pretaxIncome": pretax_src,
        "currentAssets": cur_assets_src,
        "currentLiabilities": cur_liab_src,
        "inventory": inventory_src,
        "receivables": receivables_src,
        "payables": payables_src,
        "ppe": ppe_src,
        "capex": capex_src,
        "cfo": cfo_src,
        "cfi": cfi_src,
        "cff": cff_src,
        "ebitda": (_derived_prov(("operatingIncome", "da"), "operating income + D&A")
                   if ebitda is not None else None),
        "netDebt": (_derived_prov(("totalDebt", "cash"), "total debt - cash")
                    if net_debt is not None else None),
        "epsTTM": _eps_ttm_prov(eps_ttm),
    }.items() if v}

    out = {
        "rev": rev["val"] if rev else None,
        "netIncome": ni["val"] if ni else None,
        "eps": eps["val"] if eps else None,
        "epsTTM": eps_ttm[0] if eps_ttm else None,
        "shares": shares["val"] if shares else None,
        "dilutedShares": diluted_shares,
        "equityPrior": equity_prior,
        "assetsPrior": assets_prior,
        "totalDebtPrior": debt_prior,
        "cashPrior": cash_prior,
        "assets": assets["val"] if assets else None,
        "liabilities": liab["val"] if liab else None,
        "equity": equity["val"] if equity else None,
        "revAnnual": rev_annual,
        "netIncomeAnnual": ni_annual,
        "operatingIncome": op_inc,
        "da": da,
        "ebitda": ebitda,
        "cash": cash_total,
        "cashAndEquivalents": cash_amt,
        "shortTermInvestments": sti,
        "minorityInterest": minority,
        "preferredStock": preferred,
        "totalDebt": total_debt,
        "netDebt": net_debt,
        "interestExpense": interest,
        # Empty rather than absent when a filer tags no rung, so a consumer can tell "this filer
        # does not disclose a ladder" from "we never looked".
        "debtMaturities": maturities,
        "cogs": cogs,
        "grossProfit": gross_profit,
        "taxExpense": tax_expense,
        "pretaxIncome": pretax,
        "currentAssets": cur_assets,
        "currentLiabilities": cur_liab,
        "inventory": inventory,
        "receivables": receivables,
        "payables": payables,
        "ppe": ppe,
        "capex": capex,
        "cfo": cfo,
        "cfi": cfi,
        "cff": cff,
        "asOf": rev["end"] if rev else (eps["end"] if eps else None),
        "trend": trend,
        "sources": sources,
        "restated": {
            "rev": _restatements_for(rev_restated, {t["end"] for t in trend}),
            "eps": _restatements_for(eps_restated, {eps["end"]} if eps else set()),
        },
    }
    if not any(out[k] is not None for k in ("rev", "netIncome", "eps", "shares")):
        return {}
    out["sourcing"] = _sourcing_summary(out, sources)
    return out


def _archive_url(cik: str, accn: str, doc: str) -> str:
    return f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"


_ARCHIVE_CIK: dict[str, str] = {}


def _archive_cik(ticker: str, cik: str, accessions: list[str]) -> str:
    key = ticker.upper()
    prefixes = [str(int(a[:10])) for a in accessions if a[:10].isdigit()]
    if not prefixes or str(int(cik)) in prefixes:
        return cik
    if key in _ARCHIVE_CIK:
        return _ARCHIVE_CIK[key]
    resolved = _edgar_cik_by_ticker(ticker) or Counter(prefixes).most_common(1)[0][0]
    _ARCHIVE_CIK[key] = resolved or cik
    log.info("SEC archive CIK for %s: ticker maps to %s but documents live under %s",
             key, int(cik), int(_ARCHIVE_CIK[key]))
    return _ARCHIVE_CIK[key]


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

_KEY_FORMS = ("10-K", "10-Q", "8-K", "DEF 14A", "S-1")

_RECENT_MAX = 40


def _base_form(form: str) -> str:
    return form[:-2] if form.endswith("/A") else form


def _key_form_slot(form: str) -> str | None:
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
    cik = _cik(ticker)
    if not cik:
        return {}
    data = _get(f"{_SEC}/submissions/CIK{cik}.json")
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
        vals = recent.get(name) or []
        return list(vals) + [""] * (len(forms) - len(vals))

    archive_cik = _archive_cik(ticker, cik, recent.get("accessionNumber") or [])

    rows = [
        _filing_row(archive_cik, form, date, accn, doc, rdate, acc, items, desc)
        for form, date, accn, doc, rdate, acc, items, desc in zip(
            forms, col("filingDate"), col("accessionNumber"), col("primaryDocument"),
            col("reportDate"), col("acceptanceDateTime"), col("items"),
            col("primaryDocDescription"))
    ]

    key_forms: dict[str, dict] = {}
    for r in rows:
        slot = _key_form_slot(r["form"])
        if slot and slot not in key_forms:
            key_forms[slot] = r

    return {"filings": rows[:_RECENT_MAX], "keyForms": key_forms, "meta": _company_meta(data)}


def _submissions_for(ticker: str) -> dict:
    from server.cache import cache
    cached = (cache.get("sec:filings") or {}).get(ticker.upper())
    if isinstance(cached, dict) and cached.get("filings"):
        return cached
    return fetch_recent_filings(ticker) or {}


def _filings_for(ticker: str) -> list[dict]:
    return _submissions_for(ticker).get("filings") or []


def _key_form(ticker: str, *slots: str) -> dict | None:
    key_forms = _submissions_for(ticker).get("keyForms") or {}
    for slot in slots:
        if key_forms.get(slot):
            return key_forms[slot]
    return None


def _accn_dir(cik: str, accn: str) -> str:
    return f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}"


_SCRIPT_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_BLOCK_RE = re.compile(r"(?i)</(p|div|h[1-6]|li|tr|table|section|article|header|footer)>|<br\s*/?>")
_WS_LINE_RE = re.compile(r"[ \t]+")
_BLANKS_RE = re.compile(r"\n{3,}")


def _filing_to_text(html: str) -> str:
    html = _SCRIPT_RE.sub(" ", html)
    html = _BLOCK_RE.sub("\n\n", html)
    text = unescape(_TAG_RE.sub(" ", html)).replace("\xa0", " ")
    lines = [_WS_LINE_RE.sub(" ", ln).strip() for ln in text.split("\n")]
    return _BLANKS_RE.sub("\n\n", "\n".join(lines)).strip()


def rag_filing_docs(ticker: str, forms) -> list[dict]:
    cik = _cik(ticker)
    if not cik:
        return []
    key_forms = _submissions_for(ticker).get("keyForms") or {}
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
    html = _get(_archive_url(doc["cik"], doc["accession"], doc["doc"]), json=False)
    if not html:
        return ""
    return _filing_to_text(html)


# --- Consecutive filings of one form (the corpus a diff needs) ------------------------------
#
# `rag_filing_docs` above returns `keyForms`, which holds exactly ONE row per form slot. That is
# right for search -- one representative 10-K is what a passage lookup wants -- and structurally
# useless for a comparison, which needs two. Nor does the cached `filings` list help: it is
# capped at _RECENT_MAX (40) rows, and measured against live EDGAR, 40 rows contained ZERO 10-Ks
# for AAPL, NVDA, JPM and XOM alike. JPMorgan files so heavily that 40 rows spans a single day.
#
# So this reads the FULL `recent` list, and falls back to EDGAR's form-filtered browse endpoint
# for filers whose `recent` window is shorter than their filing cycle. Measured: `recent` holds
# four consecutive 10-Ks for Apple (no extra request), and exactly one for JPMorgan, whose prior
# 10-K sits in one of 69 paginated chunk files.
_FORM_SERIES_ATOM_MAX = 10


def _series_from_recent(data: dict, form: str, limit: int) -> list[dict]:
    recent = ((data.get("filings") or {}).get("recent")) or {}
    forms = recent.get("form") or []

    def col(name):
        vals = recent.get(name) or []
        return list(vals) + [""] * (len(forms) - len(vals))

    out = []
    for f, filed, accn, doc in zip(forms, col("filingDate"), col("accessionNumber"),
                                   col("primaryDocument")):
        # Amendments are excluded deliberately. A 10-K/A restates part of the original, so
        # diffing one against the previous annual report compares an amendment to a full
        # filing and reports the unamended items as deleted.
        if f != form or not doc:
            continue
        out.append({"accession": accn, "form": f, "filed": filed, "doc": doc})
        if len(out) >= limit:
            break
    return out


_ATOM_ENTRY_RE = re.compile(
    r"<accession-n\w*>([^<]+)</accession-n\w*>.*?<filing-date>([^<]+)</filing-date>"
    r".*?<filing-type>([^<]+)</filing-type>",
    re.IGNORECASE | re.DOTALL)


def _series_from_atom(cik: str, form: str, limit: int) -> list[tuple[str, str]]:
    """Accession numbers and dates for one form, newest first. One request, no pagination.

    The atom feed does not name the primary document, which is why the caller still has to find
    each filing's row -- but it turns "walk up to 69 chunk files looking for a 10-K" into "fetch
    the one chunk whose date range covers this filing".

    **The type is re-checked against the response.** EDGAR's `type=` filter matches by PREFIX,
    so `type=10-K` returns 10-K/A as well -- verified live, and Tesla's most recent entry under
    that filter is an amendment. Trusting the filter would hand back a restatement labelled as
    the original annual report, and diffing those reports every unamended item as deleted.
    """
    txt = _get(f"{_WWW}/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"
               f"&type={quote(form)}&dateb=&owner=include&count={_FORM_SERIES_ATOM_MAX}"
               "&output=atom", json=False)
    if not isinstance(txt, str):
        return []
    seen: list[tuple[str, str]] = []
    for accn, filed, kind in _ATOM_ENTRY_RE.findall(txt):
        accn, filed, kind = accn.strip(), filed.strip(), kind.strip()
        if kind != form:
            continue
        if accn and filed and (accn, filed) not in seen:
            seen.append((accn, filed))
        if len(seen) >= limit:
            break
    return seen


def _primary_document(data: dict, cik: str, accn: str, filed: str) -> str | None:
    """The primary document for one filing, from the paginated submissions chunk covering its
    filing date. Chunk metadata carries filingFrom/filingTo, so this is a single targeted fetch
    rather than a walk."""
    for chunk in ((data.get("filings") or {}).get("files") or []):
        if not ((chunk.get("filingFrom") or "") <= filed <= (chunk.get("filingTo") or "")):
            continue
        payload = _get(f"{_SEC}/submissions/{chunk.get('name')}")
        if not isinstance(payload, dict):
            return None
        for a, doc in zip(payload.get("accessionNumber") or [],
                          payload.get("primaryDocument") or []):
            if a == accn:
                return doc or None
        return None
    return None


def filing_series(ticker: str, form: str, limit: int = 2) -> list[dict]:
    """The most recent `limit` filings of one form type, newest first.

    Returns fewer than `limit` -- possibly zero -- when the filer has not filed that many. That
    is a real and common answer, not an error: ExxonMobil's ticker now resolves to a holding
    company with 28 filings and no 10-K at all. A caller must report the shortfall rather than
    comparing whatever it happened to get.

    **Raises `SECUnavailableError` when EDGAR did not answer**, rather than returning that as an
    empty list. The two are indistinguishable to a caller otherwise, and one of them is a durable
    fact about the filer while the other is a thirty-second outage -- and the diff cache keeps
    whatever it is told for six hours. A blip was being pinned as "this filer has 0 10-K on file".
    """
    cik = _cik(ticker)
    if not cik:
        # Still an empty list, not an error: an unresolvable ticker is a durable answer, and
        # `test_filing_series_is_empty_without_a_cik` pins that on purpose. Only EDGAR failing
        # to ANSWER is transient, below.
        return []
    data = _get(f"{_SEC}/submissions/CIK{cik}.json")
    if not isinstance(data, dict):
        raise SECUnavailableError(f"EDGAR did not return a submissions document for {ticker}")

    rows = _series_from_recent(data, form, limit)
    if len(rows) < limit:
        have = {r["accession"] for r in rows}
        for accn, filed in _series_from_atom(cik, form, limit):
            if len(rows) >= limit or accn in have:
                continue
            doc = _primary_document(data, cik, accn, filed)
            if doc:
                rows.append({"accession": accn, "form": form, "filed": filed, "doc": doc})
        rows.sort(key=lambda r: r["filed"], reverse=True)
        rows = rows[:limit]

    archive_cik = _archive_cik(ticker, cik, [r["accession"] for r in rows])
    for r in rows:
        r["cik"] = archive_cik
        r["url"] = _archive_url(archive_cik, r["accession"], r["doc"])
    return rows


_SEG_REPORT_RE = re.compile(r"disaggregat|segment|geograph", re.I)

# Filers name an R-file "<NOTE TITLE> - <the specific table> (Details)", so the part after the
# dash is what the table actually contains and the prefix is just the note it lives under.
# Scoring the whole string reads "Business Segments and Geographic Information - Schedule of
# Geographical Information" as a segment table because "Segment" appears in the prefix. Scoring
# the SUBJECT gets it right, and took report selection from 1 correct in 10 filers to 9 in 9.
_SEG_DETAILS_RE = re.compile(r"\s*\(details?\)\s*$", re.I)
_SEG_SPLIT_RE = re.compile(r"\s+[-–]\s*")
_SEG_REJECT_RE = re.compile(
    r"narrative|additional info|long-lived|reconcil|unearned revenue|deferred revenue"
    r"|identifiable assets|total assets|geograph|goodwill|percent|capital expenditur"
    r"|depreciation|amorti[sz]ation|timing|equity in|supplemental|footnote|obligation"
    r"|receivable|portfolio", re.I)
# "disaggregat" scored HIGHEST here and was the single biggest cause of wrong tables: a revenue
# disaggregation splits revenue by product or geography, which is not a segment. It is now the
# last resort rather than the first choice.
_SEG_SCORE = (
    (re.compile(r"segment.*(information|results|data|reporting)"
                r"|(information|results|data|summary).*segment", re.I), 5),
    (re.compile(r"segment.*(revenue|profit|income|sales|expense)"
                r"|(revenue|profit|income|sales).*segment", re.I), 4),
    (re.compile(r"segment", re.I), 3),
    (re.compile(r"disaggregat", re.I), 1),
)


def _seg_subject(short_name: str) -> str:
    """The specific table's own name, with the enclosing note title stripped."""
    s = _SEG_DETAILS_RE.sub("", short_name).strip()
    parts = _SEG_SPLIT_RE.split(s)
    tail = parts[-1].strip() if len(parts) > 1 else ""
    # A very short tail ("Details", "Tables") is a suffix rather than a table name, so fall back
    # to the whole string instead of scoring a fragment.
    return tail if len(tail) > 8 else s
_SCALE_RE = re.compile(r"\$?\s*in\s+(thousand|million|billion)s?", re.I)
_SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_NUM_RE = re.compile(r"^\(?\$?\s*-?[\d,]+(?:\.\d+)?\)?$")
_DATE_RE = re.compile(r"^[A-Z][a-z]{2}\.?\s+\d{1,2},\s+\d{4}$")

_SEG_MAX_ROWS = 24

_SEG_REV_RE = re.compile(r"net sales|net operating revenue|^revenues?\b|^sales\b"
                         r"|total revenue|revenue for reportable", re.I)
_SEG_PROFIT_RE = re.compile(r"segment profit|operating profit|operating income|segment income"
                            r"|segment operating|profit \(loss\)|operating results"
                            r"|earnings before income tax|income before income tax", re.I)
# Axis members that are not businesses: consolidation plumbing, and the aggregate rows a reader
# would double-count if they were valued alongside the segments that make them up. Corporate and
# "all other" lines are deliberately KEPT -- a negative overhead segment is real, and dropping it
# overstates the company by exactly the cost it discloses (see the SOTP model, docs section 3h).
_SEG_AGGREGATE_RE = re.compile(
    r"^(operating |reportable |business )?segments?( total| information| reporting)?$"
    r"|^total\b|consolidat|elimination|reconciling item|^continuing operations$"
    r"|^line items$|^product$|^service$", re.I)


_NOT_SEGMENT_RE = re.compile(
    r"^\W*$|\[|table continued|months ended|year ended|fiscal year|^total$|^\d|:$"
    r"|^see |^\(|footnote", re.I)


def _is_segment_name(label: str) -> bool:
    return bool(label) and len(label) <= 60 and not _NOT_SEGMENT_RE.search(label) \
        and not _DATE_RE.match(label)


def _segment_label(label: str) -> str:
    return label.split("|")[0].strip()


def _text(html_fragment: str) -> str:
    return unescape(_TAG_RE.sub(" ", html_fragment)).replace("\xa0", " ").strip()


def _num(cell: str) -> float | None:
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
        if not _SEG_REPORT_RE.search(short):
            continue
        subject = _seg_subject(short)
        if _SEG_REJECT_RE.search(subject):
            continue
        score = next((s for pat, s in _SEG_SCORE if pat.search(subject)), 0)
        if score > best_score:
            best, best_score = f"{_accn_dir(cik, accn)}/{fname}", score
    return best


def _parse_segment_table(html: str) -> dict:
    scale = 1.0
    m = _SCALE_RE.search(_text(html[:4000]))
    if m:
        scale = _SCALES[m.group(1).lower()]

    periods: list[str] = []
    by_segment: dict[str, dict] = {}
    current: str | None = None

    for raw in _ROW_RE.findall(html):
        cells = [_text(c) for c in _CELL_RE.findall(raw)]
        cells = [c for c in cells if c]
        if not cells:
            continue
        values = [_num(c) for c in cells[1:]]
        has_values = any(v is not None for v in values)

        if not periods and all(_DATE_RE.match(c) for c in cells):
            periods = cells
            continue
        if not has_values:
            label = cells[0]
            if len(cells) == 1 and _is_segment_name(label):
                name = _segment_label(label)
                # An aggregate heading CLEARS the current member rather than becoming one. These
                # tables stack axis rows -- 3M emits "Operating Segments" then "Business Segment
                # Information" before the real members -- and letting a heading win meant the
                # consolidated totals underneath it were filed under that heading's name while
                # the actual segments, further down, were never reached. Clearing also stops the
                # totals being misattributed to whichever real segment came before.
                current = None if _SEG_AGGREGATE_RE.search(name) else name
            continue
        if not current:
            continue
        vals = [v * scale if v is not None else None for v in values]
        if not any(v is not None for v in vals):
            continue
        # Both measures, not just the first revenue-ish row. The old loop cleared `current` as
        # soon as it matched revenue, so segment profit -- the figure a sum-of-the-parts actually
        # values on -- was never reachable no matter which table was picked.
        if _SEG_REV_RE.search(cells[0]):
            by_segment.setdefault(current, {}).setdefault("values", vals)
        elif _SEG_PROFIT_RE.search(cells[0]):
            by_segment.setdefault(current, {}).setdefault("profit", vals)

    rows = [{"segment": name, **measures} for name, measures in by_segment.items()
            if not _SEG_AGGREGATE_RE.search(name) and measures.get("values")]
    return {"periods": periods, "rows": rows[:_SEG_MAX_ROWS]}


def fetch_segments(ticker: str) -> dict:
    """Segment rows scraped from a filing's R-file tables, with segment profit where disclosed.

    **Treat the output as a hint, not as data**, and read the measurement before relying on it.

    Both structural defects recorded here previously are fixed. Report selection scored the whole
    ShortName, so "Business Segments and Geographic Information - Schedule of Geographical
    Information" read as a segment table on the strength of its prefix, and "disaggregat" scored
    HIGHEST -- favouring revenue-by-product tables, which are not segments. It now scores the
    SUBJECT (the part after the note title) and demotes disaggregation to a last resort: **the
    right table is now chosen for 9 of 9 filers that publish one, against 1 of 10 before.** And
    the parser cleared its current segment on the first revenue-ish row, so segment profit -- the
    figure a sum-of-the-parts actually values on -- was unreachable; it now collects both.

    What that buys, measured across the same ten filers:

      KO   5 segments, all with revenue and profit          usable
      PG   6 segments, all with revenue and profit          usable
      DIS  3 segments with profit (was 13 revenue categories) usable
      HON  1 row -- the real segments sit under a second axis this flat parser cannot follow
      GE NEE CAT MMM JNJ XOM  nothing

    So 3 of 10 rather than 1 of 10, and -- the part that matters more -- **the seven failures now
    return nothing instead of something wrong.** No table headers, no eliminations rows, no
    revenue categories dressed as segments. A caller can trust that a row it receives is a real
    segment; it cannot trust that it will receive rows at all.

    The SOTP model therefore still takes its segments from the user, each naming its source. Three
    filers in ten is not a foundation for a model whose entire output is per-segment value. This is
    now good enough to SUGGEST segments the user confirms -- the pattern comps already uses for
    peers -- which is the natural next step and is not wired up here.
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
            continue
        if not _JURIS_RE.match(juris) or len(juris) > 60:
            continue
        out.append({"name": name, "jurisdiction": juris})
        if len(out) >= _EX21_MAX:
            break
    return out


def fetch_exhibit21(ticker: str) -> list[dict]:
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


def _form4_xml(cik: str, accn: str, primary_doc: str) -> str | None:
    if primary_doc and primary_doc.lower().endswith(".xml") and "xsl" not in primary_doc.lower():
        txt = _get(_archive_url(cik, accn, primary_doc), json=False)
        if txt and "<ownershipDocument" in txt:
            return txt
    idx = _get(f"{_WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/index.json")
    items = (((idx or {}).get("directory") or {}).get("item")) or []
    for it in items:
        name = it.get("name", "")
        if name.lower().endswith(".xml") and "xsl" not in name.lower():
            txt = _get(_archive_url(cik, accn, name), json=False)
            if txt and "<ownershipDocument" in txt:
                return txt
    return None


# Form 4 Table I transaction codes, mirroring _8K_ITEMS: a lookup that returns None rather than a
# guess, because an unrecognised code has to reach the panel as a raw code the reader can look up.
#
# The panel used to render the acquired/disposed flag alone as "Buy" or "Sell", which is wrong for
# most of this table -- a grant, a gift and a tax withholding are all acquisitions or disposals and
# none of them is a trade. That mislabelling sits in the column immediately beside the $0.00 price
# the product review flagged, and it is the same failure: a figure the filing never claimed.
_FORM4_CODES = {
    "P": "Open-market purchase",
    "S": "Open-market sale",
    "A": "Grant or award",
    "D": "Disposition to the issuer",
    "F": "Shares withheld for tax",
    "M": "Option exercise",
    "X": "Option exercise (in the money)",
    "C": "Conversion of a derivative",
    "G": "Gift",
    "W": "Acquired by will or descent",
    "Z": "Voting-trust transfer",
    "E": "Short derivative expired",
    "H": "Long derivative expired",
    "O": "Option exercise (out of the money)",
    "L": "Small acquisition",
    "I": "Discretionary plan transaction",
    "U": "Tendered in a change of control",
    "J": "Other (see filing footnote)",
    "K": "Equity swap",
    "V": "Early-reported transaction",
}

# Whether the price column on this code records consideration actually exchanged.
#
# The distinction is the whole point of A2, and it runs BOTH ways. On a code that implies
# consideration, a 0.00 is not a price -- it is an absent one, and printing it asserts a sale that
# happened for nothing. On a code that does not, a 0.00 is the filing being CORRECT: a gift has no
# price, and the honest render is the label, not a figure. Neither case should ever reach a reader
# as a bare zero.
#
# Deliberately three-valued. `F` sits on the False side even though issuers often do state the
# market value used to compute the withholding: no cash reaches the insider, so presenting that
# figure beside an open-market trade would read as a sale it is not. `J` and `K` are None because
# the answer genuinely depends on a footnote this parser does not read -- and an unknown code is
# None for the same reason a missing tag is, rather than being defaulted either way.
_FORM4_CONSIDERATION = {
    **{c: True for c in ("P", "S", "M", "X", "L", "I", "U")},
    **{c: False for c in ("A", "D", "F", "G", "W", "Z", "E", "H", "O", "C")},
}


def _form4_num(text: str | None) -> float | None:
    """A number the filing actually states, or None.

    Named for its table rather than generically: `_num` above is the SEGMENT parser's cell
    reader, which strips commas, currency and parenthesised negatives out of scraped HTML. These
    are XBRL element values, which are plain. Two different jobs, and giving them one name meant
    the segment parser silently started using this one.

    Form 4 elements routinely carry a `footnoteId` INSTEAD of a `value` -- an exercise price
    "as described in footnote 1" is extremely common on option and RSU rows. findtext returns
    None for those, and None is the honest answer: the figure is in prose this parser does not
    read, and a 0 in its place would be a price the filing never stated.
    """
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_form4_document(xml_text: str, filing_date: str) -> dict:
    """Both Form 4 tables from ONE parse of one document.

    Table I (non-derivative) is shares. Table II (derivative) is options, RSUs, warrants and
    convertibles -- everything whose value derives from the stock rather than being the stock.
    The panel showed Table I only, so an option exercise appeared as shares arriving from
    nowhere and an RSU grant did not appear at all.

    Returned as two lists rather than one, and that separation is a correctness requirement
    rather than presentation. A single RSU vesting files BOTH: Table II disposes 30,104 units
    and Table I acquires 30,104 shares. They are one event. Concatenating the tables and summing
    shares would report 60,208 -- twice the insider activity that happened -- which is exactly
    the class of plausible-looking wrong number this panel already had one of.
    """
    try:
        root = ElementTree.fromstring(xml_text)
    except Exception:
        return {"nonDerivative": [], "derivative": []}
    owner = (root.findtext("reportingOwner/reportingOwnerId/rptOwnerName") or "").strip()

    def common(tx):
        """The fields both tables share, in the same shape, so the panel renders them alike."""
        code = (tx.findtext("transactionCoding/transactionCode") or "").strip()
        amts = tx.find("transactionAmounts")
        if amts is None:
            return None
        return {
            "owner": owner or "—",
            "date": (tx.findtext("transactionDate/value") or filing_date or "").strip(),
            "code": code,
            "label": _FORM4_CODES.get(code),
            "ad": (amts.findtext("transactionAcquiredDisposedCode/value") or "").strip(),
            "priceIsConsideration": _FORM4_CONSIDERATION.get(code),
            "shares": _form4_num(amts.findtext("transactionShares/value")),
            "price": _form4_num(amts.findtext("transactionPricePerShare/value")),
        }

    non_derivative = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        row = common(tx)
        if row is not None:
            non_derivative.append(row)

    derivative = []
    for tx in root.findall("derivativeTable/derivativeTransaction"):
        row = common(tx)
        if row is None:
            continue
        underlying = tx.find("underlyingSecurity")
        row.update({
            # "Employee Stock Option (Right to Buy)", "Restricted Stock Unit" -- what the
            # instrument IS. Without it a derivative row is a share count with no subject.
            "security": (tx.findtext("securityTitle/value") or "").strip() or None,
            "exercisePrice": _form4_num(tx.findtext("conversionOrExercisePrice/value")),
            "expires": (tx.findtext("expirationDate/value") or "").strip() or None,
            "underlying": ((underlying.findtext("underlyingSecurityTitle/value") or "").strip()
                           or None) if underlying is not None else None,
            "underlyingShares": (_form4_num(underlying.findtext("underlyingSecurityShares/value"))
                                 if underlying is not None else None),
        })
        derivative.append(row)

    return {"nonDerivative": non_derivative, "derivative": derivative}


def _parse_form4(xml_text: str, filing_date: str) -> list[dict]:
    """Table I only. Kept because every existing caller wants exactly that."""
    return _parse_form4_document(xml_text, filing_date)["nonDerivative"]


def fetch_insider_tables(ticker: str, limit: int) -> dict:
    """Both Form 4 tables for a ticker, from a single pass over each filing.

    One pass matters here specifically: each document costs an SEC request plus a deliberate
    0.12s pause, so parsing the tables separately would double the request count against a
    rate-limited source to read bytes already in hand.

    **Uses `filing_series`, not `_filings_for`'s cached list, and this is load-bearing.** The
    cached list is `_RECENT_MAX` (40) rows across EVERY form type, and `filing_series`'s own
    comment already measured that 40 rows spans a single DAY for a heavy filer -- verified
    live for JPM, BAC, GS, MS and C: all five return zero Form 4 rows from the truncated list
    even though real, recent insider filings exist, because a bank's routine 8-K/FWP/424B
    volume alone fills the window. `filing_series` reads EDGAR's full `recent` bucket first
    and falls back to the paginated atom feed for filers whose full window still isn't deep
    enough, which is exactly the fix this needed.
    """
    cik = _cik(ticker)
    if not cik:
        return {"nonDerivative": [], "derivative": []}
    try:
        form4s = filing_series(ticker, "4", limit)
    except SECUnavailableError:
        # filing_series raises on a transient EDGAR outage so a diff cache can't pin a blip as
        # a durable zero (its own docstring). This function's contract predates that and never
        # raises -- every existing caller (routers/sec.py, routers/copilot.py) treats an empty
        # result as "no insider data", not as an error to surface differently. Keep that
        # contract rather than widen it as a side effect of this fix.
        return {"nonDerivative": [], "derivative": []}

    out: dict[str, list[dict]] = {"nonDerivative": [], "derivative": []}
    for f in form4s:
        xml_text = _form4_xml(f["cik"], f["accession"], f.get("doc") or "")
        if xml_text:
            tables = _parse_form4_document(xml_text, f.get("filed", ""))
            for key, rows in tables.items():
                for row in rows:
                    row["link"] = f["url"]
                    out[key].append(row)
        time.sleep(0.12)
    return out


def fetch_insider_form4(ticker: str, limit: int) -> list[dict]:
    """Table I only -- the existing contract, unchanged for its existing callers."""
    return fetch_insider_tables(ticker, limit)["nonDerivative"]


def memoized(key: str, ticker: str, fetch):
    store = cache.get(key)
    if not isinstance(store, dict):
        store = {}
        cache.set(key, store)
    if ticker not in store:
        store[ticker] = fetch(ticker)
    return store[ticker]
