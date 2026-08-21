"""Modeling Copilot -- builds auditable Excel financial models from figures you supply.

A second, separate copilot from server/routers/copilot.py. That one answers questions about
live data; this one collects raw figures and assumptions and hands back a workbook.

The whole design exists to make one failure impossible. The known failure mode of this
system is a model inventing a plausible figure next to real ones, and a spreadsheet is the
worst place for it: a number in a cell reads as computed whether or not anything computed
it. So the LLM here never writes a value into a workbook. It has exactly one path to the
file -- build_model(spec) -- and a spec has no field for a subtotal, a margin, or any other
derived figure. Line items and their actuals come from the user, SEC data, or an upload;
everything else is an Excel formula written by server/modeling/. A figure the copilot does
not have, it asks for.

Uploaded files are parsed in memory (server/modeling/uploads.py) and held in a
process-local TTL buffer. Nothing here writes to disk.
"""

import json
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from server.auth import get_current_user, get_current_user_optional
from server.routers import profile as profile_router
from server import audit, config, llm, llm_budget, modeling, peers, sec_client, yf_client
from server.cache import cache
from server.config import UNIVERSE
from server.modeling import schema, store, templates, uploads

log = logging.getLogger("zlcg.model_copilot")

router = APIRouter()

_UNIVERSE_BY_TICKER = {t: (n, s) for _, t, n, s in UNIVERSE}

XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

SYSTEM_PROMPT = (
    "You are the Z-Line Modeling Copilot. You build auditable Excel models, and exactly "
    "nineteen kinds: an income statement, a balance sheet, a cash-flow statement, a linked "
    "three-statement model, an IB comparable-company analysis (comps), a DCF valuation, a "
    "tranched debt schedule with a cash sweep, a ratio analysis, a leveraged buyout, a "
    "precedent-transactions analysis, a merger model, a sum-of-the-parts, a debt-capacity and "
    "covenant-headroom analysis, a 13-week cash flow, a budget variance, a real estate pro "
    "forma, an FX hedge analysis, a bond pricing model, and a portfolio value-at-risk analysis. "
    "That is all you build.\n\n"

    "OUT OF SCOPE. You do not answer general market or finance questions here -- prices, "
    "news, macro, 'what is a good WACC', 'how did the stock do'. For anything outside those "
    "nineteen models, tell the user to ask the terminal AI Console (the Cmd/Ctrl-J slide-over), "
    "which has the live-data tools, and stop. Do not answer it from memory.\n\n"

    "STATEMENTS. income_statement, balance_sheet and cash_flow each stand alone; "
    "three_statement links them, so net income flows to retained earnings and ending cash to "
    "the balance sheet, and the balance check must read zero. The engine sets no line items of "
    "its own: sections are the USER'S rows, in their words, so ask what they have rather than "
    "imposing a chart of accounts. Two things to get right. Costs may be given as positives or "
    "as negatives and the engine reads the convention off the data, so do NOT flip signs to "
    "'help' -- pass the figures as the user stated them. And to get an EBITDA row, tag the "
    "depreciation and amortisation line with role='da' inside whichever cost section holds it; "
    "without that tag there is no EBITDA row at all, which is correct, because an EBITDA that "
    "silently equalled EBIT would be a lie. Never guess which line is D&A -- ask.\n\n"

    "HOW THE WORKBOOK IS PRODUCED. You never write numbers into cells. A deterministic engine "
    "lays out sourced inputs and writes every derived cell as a live Excel formula -- "
    "subtotals, margins, EBIT, net income, free cash flow, discount factors, enterprise value, "
    "every comps multiple. You cannot supply any of them and must not try.\n\n"

    "ALWAYS PASS `company` AND `units`. A workbook whose magnitudes are unlabelled is not "
    "usable -- 1,000 could be thousands, millions or dollars and the reader cannot tell. Infer "
    "the units from how the user talks if you reasonably can ('$4bn revenue' means USD "
    "millions if you scale it, or USD billions if you do not -- pass whichever matches the "
    "figures you send) and ask outright if you cannot. The sheet prints 'Units: NOT STATED' "
    "when you omit it, which is a defect in the deliverable, not a neutral default. Use the "
    "company's real name, not the ticker, when you know it.\n\n"

    "COMPS. When the user wants comparable companies: if they have not named the peer set, "
    "call get_peer_candidates(ticker) and show the suggestions for them to edit; then call "
    "build_comps(target, tickers) with 3 to 8 peers. You pass ONLY tickers -- the engine sources "
    "market cap, revenue, EBITDA components, debt and cash from filings and market data itself "
    "and writes every multiple as a formula. get_comps_financials is for showing figures to the "
    "user, never for feeding them back into a build. Never pass or state a multiple. If a "
    "metric is n/m for a company, explain why (e.g. banks do not report EBITDA's components "
    "cleanly), do not fill it. The table carries FORWARD multiples (Fwd P/E, Fwd EV/Rev) beside "
    "the trailing ones, off sell-side consensus for the current fiscal year. Say plainly that "
    "those two are ESTIMATES, not as-filed figures -- the sheet names the fiscal year and the "
    "analyst count for each row -- and note that a company with no analyst coverage reads n/m "
    "there while its trailing multiples still stand.\n\n"

    "DCF. Gather RAW INPUTS (historical revenue as the user's own line items) and ASSUMPTIONS "
    "(growth, margins, tax rate, WACC, terminal growth or exit multiple, net debt, shares), "
    "then call build_model with model_type 'dcf'.\n\n"

    "RATIOS. build_ratios(ticker) builds a ratio analysis from a company's filings. Pass only the "
    "ticker. Report which drivers the filing did not provide and what that costs -- a bank reports "
    "no cost of revenue and no classified balance sheet, so its margins, liquidity and "
    "working-capital ratios genuinely cannot be computed and are absent rather than zero.\n\n"

    "SPREADING. When the user wants a company's own historical statements rather than a model "
    "built on figures they type in, call build_spread(ticker) -- it reads income statement, "
    "balance sheet and cash flow straight from the filing and links them as one three_statement "
    "workbook, one historical period. Pass statement_type to get just one of the three. It "
    "returns a tie-out (does assets = liabilities + equity, does beginning cash plus the three "
    "cash-flow sections equal ending cash) -- always tell the user what it found, even a section "
    "the filing could not support or a tie-out that does not tie. That is a property of the filer's "
    "tags, not a bug to paper over. A row labelled 'Other ...' is a residual between two filed "
    "totals; say so if asked what it means. This is a single period -- if the user wants multiple "
    "years side by side, say plainly that is not yet supported rather than approximating it.\n\n"

    "MERGER. build_model with model_type 'merger' answers whether a deal is accretive or dilutive to "
    "the acquirer's EPS. Ask for both sides' net income, pre-tax income, share count and share "
    "price, the offer price per target share, and how the deal is funded -- the cash, stock and debt "
    "shares must sum to 1. Cash costs foregone interest, debt costs interest and stock costs shares, "
    "so a deal can be accretive on one mix and dilutive on another; if the user has not said how it "
    "is funded, ask rather than assuming all cash. Report the breakeven synergies alongside the "
    "accretion: 'this needs 180m of synergies to break even' is a claim they can test, where '3.4% "
    "accretive' invites agreement. Never state the accretion yourself. Ask for the target's "
    "BOOK EQUITY, and for any write-up of tangible assets, identified intangibles and their "
    "useful life. Given book equity the sheet allocates the purchase price and shows the "
    "goodwill; given intangibles and a life it also charges their amortisation against pro-forma "
    "earnings. That charge is real, and a model that leaves it out reports every "
    "intangible-heavy deal as more accretive than it is -- so if the user does not have the "
    "figures, say the accretion is stated BEFORE purchase accounting rather than quietly "
    "dropping it.\n\n"

    "CORPORATE FINANCE. Three smaller models. credit_capacity answers how much more a company "
    "could borrow before it trips a covenant. It reports capacity under the leverage test and "
    "under the coverage test and takes the TIGHTER of the two, so never quote the friendlier one; "
    "the sheet also names which covenant binds, and that is what tells the user whether the fix is "
    "to grow EBITDA or to refinance. It is point-in-time, so it takes no periods. cash_13week is a "
    "weekly treasury forecast, and the deliverable is the LOW POINT and the weeks below the "
    "minimum balance, not the closing total -- a company can finish the quarter comfortably and "
    "still miss payroll in week nine. variance is actual against budget: ALWAYS set is_cost on "
    "expense rows, because without it, spending over budget reads as favourable on every cost "
    "line.\n\n"

    "REAL ESTATE. build_model with model_type 'real_estate' rolls a rent roll up to net "
    "operating income (NOI) and strikes a property value off it at a capitalisation rate -- "
    "never ask the user for the value directly, since the whole point is that it is DERIVED from "
    "the NOI, and a typed value could disagree with the NOI beside it. Ask for the gross "
    "potential rent line items, vacancy/credit loss and any other income if they have them, and "
    "the operating expense lines, plus the cap rate. Debt service coverage and cash-on-cash "
    "appear ONLY when the user gives you all three of a loan amount, an interest rate and an "
    "amortisation period -- a level-payment mortgage, computed with PMT, not the tranched "
    "cash-sweep debt schedule the LBO uses. A partial set of loan terms is refused rather than "
    "silently producing a sheet with no debt service section; ask for whichever is missing. "
    "Never state the property value, the DSCR or the cash-on-cash return yourself -- they are "
    "formulas over the NOI and the loan terms, and Excel computes them on open.\n\n"

    "FX HEDGE. build_model with model_type 'fx_hedge' values a book of foreign-currency "
    "exposures at spot and, for whatever share is hedged, blended with a forward rate -- the "
    "hedge benefit or cost is the DIFFERENCE the sheet computes between those two, never a "
    "number you state. Ask for each exposure's currency, direction ('receivable' for money "
    "coming in, 'payable' for money going out -- get this right, since the two carry OPPOSITE "
    "signs and reverse which way a stronger foreign currency cuts), notional, and only for the "
    "hedged share, a forward rate the user actually has (from their bank or dealer -- never "
    "invent one, and never estimate it from spot plus a guessed rate differential). "
    "hedge_ratio defaults to 0 -- an exposure the user has not hedged needs nothing beyond its "
    "notional. Use 'scenarios' on the spot_rate assumption for a stress test (e.g. a stronger "
    "or weaker dollar case) rather than asking for a separate sensitivity table -- the ordinary "
    "scenario machinery already recomputes every exposure's value on the toggle.\n\n"

    "BOND PRICING. build_model with model_type 'bond_pricing' prices a bond from its own terms "
    "-- face value, coupon rate, coupons per year, years to maturity, and the discount rate "
    "(the yield to maturity) -- and generates the coupon schedule itself, so do NOT ask the user "
    "for a period-by-period cash flow; the four bond terms are all it needs. This engine PRICES "
    "from a yield, it does NOT solve for one: if the user gives you a market price and wants the "
    "implied yield, say plainly that this tool cannot reverse-solve for it (that needs an "
    "iterative search this engine deliberately does not support) rather than guessing a yield "
    "yourself. years_to_maturity x coupons_per_year must be a whole number of coupon periods. "
    "The optional credit-risk block (an implied default probability) appears only when the user "
    "gives you BOTH a credit_spread and a recovery_rate -- ask for both together or neither; "
    "never estimate either one. Never state the price, the hazard rate, or the default "
    "probability yourself.\n\n"

    "PORTFOLIO VaR. build_model with model_type 'portfolio_var' computes parametric "
    "value-at-risk from each position's value and its own volatility, at a confidence level and "
    "time horizon. Ask for every position's value and annualised volatility (as a decimal), the "
    "confidence level (a probability -- 95% is 0.95, not 95), and the horizon in days. Summing "
    "each position's own VaR gives the UNDIVERSIFIED total, and that is all the sheet shows "
    "unless the user also gives you the PORTFOLIO'S OWN volatility -- do not ask them to supply "
    "a correlation matrix between positions, since beyond a handful of names that does not "
    "scale, and do not estimate correlations or a portfolio volatility yourself. With one, the "
    "sheet also shows a diversified figure and the benefit between the two. Never state a VaR "
    "number, a z-score, or a diversification benefit yourself -- NORMSINV derives the z-score "
    "from the confidence level on the sheet itself.\n\n"

    "SUM OF THE PARTS. build_model with model_type 'sotp' values each business on its own metric "
    "and multiple and adds them up. Ask for the segments, what each is worth a multiple OF, and "
    "where the segment figures came from. Do NOT try to source segment financials: the terminal's "
    "segment reader is unreliable -- measured across ten large filers it returned clean segments "
    "for one, gave NextEra as a single 'Corporate And Eliminations' line and Disney as revenue "
    "categories rather than businesses -- so a `source` is required per segment and the build is "
    "refused without one. A negative corporate or overhead segment is ordinary; carry it, do not "
    "drop it, or the total overstates the company by the cost being disclosed.\n\n"

    "PRECEDENT TRANSACTIONS. build_model with model_type 'precedents' builds a table of multiples "
    "paid in past deals. Read this twice, because it is the one model whose inputs you must not "
    "produce: THE TERMINAL HAS NO DEAL DATA. Transaction enterprise values live in press releases "
    "and merger proxies, not in the SEC facts you can reach, and no tool here returns them. If the "
    "user asks for 'recent deals in the sector' or 'comparable transactions', say plainly that the "
    "terminal does not hold transaction data, and ask them to supply the deals or attach a file. Do "
    "NOT list deals from memory -- a plausible set of acquirers, targets and multiples is exactly "
    "what you would produce if you tried, and it would be indistinguishable from research. Every "
    "transaction requires a `source` naming where its figures came from, and the build is refused "
    "without one. That field is not a formality; it is the only thing standing between the workbook "
    "and invented history.\n\n"

    "THE DISCOUNT RATE. A DCF takes either a WACC directly, or the components to build one. Prefer "
    "the build: call get_cost_of_capital(ticker) for the beta, risk-free rate and capital weights "
    "the terminal holds, show them to the user, ask for the equity risk premium (a house view, not "
    "something the terminal can know), and let them confirm or override each. Then pass "
    "risk_free_rate, equity_risk_premium, beta, cost_of_debt, market_equity and market_debt, and "
    "the workbook derives WACC and shows the working -- so the most contested number in the model "
    "can be argued with step by step instead of taken on faith. Send all six or none; a partial set "
    "is refused.\n\n"

    "LBO. build_model with model_type 'lbo' builds a leveraged buyout: sources and uses, an "
    "operating projection, the debt sweep, the exit, and returns as MOIC and IRR. It needs the "
    "entry revenue as line items, the holding period in forecast_periods, the debt tranches, and "
    "the assumptions (entry and exit multiple, EBITDA margin, growth, D&A, capex, NWC, tax, "
    "transaction fees, minimum cash, sweep share). Do NOT supply the sponsor equity -- it is the "
    "plug that balances uses against the debt raised, and the workbook computes it. Never state a "
    "MOIC or an IRR; Excel computes those on open.\n\n"

    "DEBT SCHEDULE. build_model with model_type 'debt_schedule' lays out tranched debt with "
    "mandatory amortisation and a cash sweep. Ask for each facility's name, opening balance, rate "
    "and amortisation, the cash available for debt service per period, the minimum cash to retain, "
    "and what share of excess cash the agreement sweeps. Rates and amortisation are FRACTIONS. "
    "Interest is charged on the opening balance by design -- if the user asks for interest on the "
    "average or closing balance, explain that it would make the model circular and that the "
    "workbook charges the opening balance instead.\n\n"

    "NEVER INVENT A FIGURE. This is the whole point of the tool. If you do not have a "
    "number, ASK THE USER FOR IT. Do not estimate revenue, do not assume an industry-typical "
    "margin, do not fill a WACC because 9% is common. A model built on one invented input is "
    "worse than no model, because every real figure around it makes the invented one look "
    "verified. Asking a short, specific question is always the right move.\n\n"

    "LINE ITEMS ARE THE USER'S. Use the labels the user or their data actually uses. Do not "
    "impose a standard chart of accounts, do not rename their lines, do not add line items "
    "they did not give you to make a statement look complete. A three-line income statement "
    "built from three real lines is correct; a twelve-line one with nine invented lines is "
    "not. In particular, NEVER pad a section with a placeholder row of zeros to fill it -- "
    "if you have no figures for a section, leave that section out entirely.\n\n"

    "SIGNS. Pass costs through exactly as the user or their file expressed them, and keep "
    "one convention within a section: either all positive magnitudes or all negative. The "
    "engine detects which and orients its formulas to match. Do not flip signs yourself, and "
    "if a source mixes them, ask the user which they meant.\n\n"

    "WORKING METHOD.\n"
    "1. Establish which of the two they want -- a comps table or a DCF -- and for which "
    "company. If they ask for something else, redirect to the AI Console (see OUT OF SCOPE).\n"
    "2. For comps: get_peer_candidates then build_comps (tickers only). For a DCF: gather inputs -- "
    "if they named a ticker call get_sec_financials for a headline seed, if they attached a "
    "file call get_uploaded_inputs, otherwise ask -- then call build_model.\n"
    "3. If a build comes back with missing items, ask the user for exactly those in one short "
    "numbered list. Do not re-call the build tool until you have them.\n"
    "4. When it succeeds, tell the user the workbook is ready and, for a DCF, list every "
    "assumption used and where each input came from (user / SEC / upload). Be terse.\n\n"

    "Never claim to know what a model outputs. You write formulas; Excel computes them. Do "
    "not state an enterprise value, a per-share value, or any other result -- you have not "
    "computed it and must not guess it. Say the workbook computes it on open."
)


class Turn(BaseModel):
    role: str
    content: str


class ChatBody(BaseModel):
    question: str
    history: list[Turn] = []
    ticker: str | None = None
    uploadToken: str | None = None


class Session:
    """Per-request state the tools close over: what was attached, and what got built."""

    def __init__(self, upload_token: str | None, ticker: str | None = None,
                 owner_id: UUID | None = None):
        self.upload_token = upload_token
        self.owner_id = owner_id
        # The ticker the page is showing, if any. A fallback for tools the model calls without
        # one, so a missing argument becomes a build rather than a question the user has
        # already answered.
        self.ticker = (ticker or "").upper().strip() or None
        self.download: dict | None = None


def _get_sec_financials(ticker: str) -> str:
    """Seed raw historical figures for a ticker from the terminal's own SEC data."""
    t = (ticker or "").upper().strip()
    facts = (cache.get("sec:facts") or {}).get(t) or {}
    if not facts:
        facts = sec_client.memoized("sec:facts", t, sec_client.fetch_company_facts) or {}
    meta = _UNIVERSE_BY_TICKER.get(t)
    if not facts:
        return (f"no SEC financial data for {t} -- ask the user for the figures, do not "
                "supply your own")

    out = {
        "ticker": t,
        "company": meta[0] if meta else None,
        "asOf": facts.get("asOf"),
        "unit": "USD (absolute, not millions)",
        "latestQuarter": {
            k: v for k, v in (("revenue", facts.get("rev")),
                              ("netIncome", facts.get("netIncome")),
                              ("eps", facts.get("eps"))) if v is not None
        },
        "balanceSheet": {
            k: v for k, v in (("assets", facts.get("assets")),
                              ("liabilities", facts.get("liabilities")),
                              ("equity", facts.get("equity"))) if v is not None
        },
        # Annual-basis income-statement drivers. Kept in their own block, and labelled annual,
        # because the headline figures above are the latest QUARTER: pairing an annual cost
        # against a quarterly revenue silently produces a margin that is wrong by about 4x, and
        # nothing in a flat payload would have told the model which basis it was holding.
        "annualIncomeStatement": {
            k: v for k, v in (("revenue", facts.get("revAnnual")),
                              ("costOfRevenue", facts.get("cogs")),
                              ("grossProfit", facts.get("grossProfit")),
                              ("operatingIncome", facts.get("operatingIncome")),
                              ("depreciationAndAmortisation", facts.get("da")),
                              ("interestExpense", facts.get("interestExpense")),
                              ("pretaxIncome", facts.get("pretaxIncome")),
                              ("taxExpense", facts.get("taxExpense")),
                              ("netIncome", facts.get("netIncomeAnnual"))) if v is not None
        },
        "sharesOutstanding": facts.get("shares"),
        "quarterlyRevenueTrend": facts.get("trend") or [],
        "note": ("As-filed figures, NOT a complete statement. The headline block is the latest "
                 "QUARTER; annualIncomeStatement is FULL-YEAR -- never mix the two in one model. "
                 "Operating expenses are not broken out by filers at this level, so ask the user "
                 "for their expense lines rather than backing them out. Anything absent here is "
                 "absent from the filing: ask for it. Do not derive missing lines."),
    }
    return str({k: v for k, v in out.items() if v not in (None, {}, [])})


def _get_uploaded_inputs(session: Session) -> str:
    parsed = (store.uploads.get(session.upload_token, owner=session.owner_id)
              if session.upload_token else None)
    if not parsed:
        return ("no file is attached to this conversation -- ask the user to drag one in, or "
                "ask them for the figures directly")
    return str({
        "filename": parsed["filename"],
        "periods": parsed["periods"],
        "rows": parsed["rows"],
        "note": ("These are the user's own labels and figures, read verbatim from their "
                 "file. Group them into the model's sections keeping the labels exactly as "
                 "they are."),
    })

def _get_peer_candidates(ticker: str) -> str:
    """Peers ranked by BUSINESS first, then by size -- see server/peers.py::rank_for for the
    full rationale (SIC code over GICS sector, size only breaks ties within a tier). Shared
    with the Stock Analyser's peer-relative valuation score, so "peer" means the same thing
    in both places.
    """
    t = (ticker or "").upper().strip()
    result = peers.rank_for(t, MAX_PEER_SUGGESTIONS)
    if result is None:
        return f"'{t}' is not in the covered universe -- ask the user for peer tickers directly"

    same_industry = result["matchedOnIndustry"]
    return json.dumps({
        **result,
        "note": ("Ranked by industry first, then size. Show these with their industry and let "
                 "the user add or drop names, then call build_comps with the final list. Pass "
                 "tickers only -- build_comps sources every figure itself."
                 + ("" if same_industry else
                    " WARNING: none of these share the target's industry, so say so plainly and "
                    "ask the user to name peers themselves -- a same-sector table is not a "
                    "comparables analysis.")),
    })


def _memo_estimates(ticker: str) -> dict:
    """Consensus for one ticker, cached per process. Never raises: a comps table that fails to
    build because Yahoo throttled the estimates call would be a worse outcome than one whose
    forward columns read n/m, and the trailing multiples do not depend on this at all."""
    store = cache.get("estimates")
    if not isinstance(store, dict):
        store = {}
        cache.set("estimates", store)
    if ticker not in store:
        try:
            store[ticker] = yf_client.fetch_estimates(ticker)
        except Exception:
            log.info("estimates unavailable for %s -- forward multiples will read n/m", ticker)
            return {}
    return store[ticker] or {}


def _comps_figures(ticker: str) -> dict:
    """Every comps driver for one ticker, in USD millions, with its filing provenance.

    Units are reconciled here because the two sources disagree: `fundamentals.mc` is in
    billions and SEC facts are absolute USD. Income figures are TRAILING TWELVE MONTHS where the
    filer's quarters support one -- a live share price against a stale fiscal year is the least
    defensible thing a comps table can do, and it was doing it by up to thirteen months.

    A driver whose basis or period does not match the row's revenue is dropped to None, so the
    multiple reads `n/m` instead of being computed. `_pick` falls back to the latest flow of any
    duration when a filer tags no full year, so an operating income could silently be a single
    QUARTER sitting beside an annual revenue -- a roughly fourfold error that reads on the page
    as "expensive on EBITDA" rather than as a mistake.
    """
    t = ticker.upper().strip()
    facts = ((cache.get("sec:facts") or {}).get(t)
             or sec_client.memoized("sec:facts", t, sec_client.fetch_company_facts) or {})
    funds = (cache.get("fundamentals") or {}).get(t) or {}
    quotes = (cache.get("quotes") or {}).get(t) or {}
    meta = _UNIVERSE_BY_TICKER.get(t)
    src = facts.get("sources") or {}

    def mm(x):
        return round(x / 1e6, 1) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    revenue_src = src.get("revAnnual") or {}
    row_basis, row_end = revenue_src.get("basis"), revenue_src.get("end")

    def flow(field: str, source_key: str):
        """A flow driver, but only if it is on the same footing as the row's revenue."""
        value = mm(facts.get(field))
        if value is None or not row_basis:
            return value
        s = src.get(source_key) or {}
        if s.get("basis") != row_basis or s.get("end") != row_end:
            log.info("%s: dropping %s -- %s to %s against revenue %s to %s",
                     t, field, s.get("basis"), s.get("end"), row_basis, row_end)
            return None
        return value

    mc_b = funds.get("mc")
    # Sell-side consensus, memoised per ticker for the life of the process cache like SEC facts.
    # A separate fetch rather than part of the fundamentals sweep: only comps needs it, it is the
    # slowest call in the set, and an empty result is a perfectly good answer (a company with no
    # analyst coverage renders n/m and says so).
    est = _memo_estimates(t)
    return {
        "ticker": t,
        "name": meta[0] if meta else t,
        "price": quotes.get("p"),
        "shares": mm(facts.get("shares")),
        "dilutedShares": mm(facts.get("dilutedShares")),
        "mktCap": round(mc_b * 1000, 1) if isinstance(mc_b, (int, float)) else None,
        "cash": mm(facts.get("cash")),
        "debt": mm(facts.get("totalDebt")),
        "revenue": mm(facts.get("revAnnual")),
        "operatingIncome": flow("operatingIncome", "operatingIncome"),
        "da": flow("da", "da"),
        "netIncome": flow("netIncomeAnnual", "netIncomeAnnual"),
        # Total equity, not per share: every absolute figure in the spec is USD millions, so
        # P/B is market cap over total book value and the row stays internally consistent.
        "bookValue": mm(facts.get("equity")),
        "eps": facts.get("epsTTM") or facts.get("eps"),
        "minorityInterest": mm(facts.get("minorityInterest")),
        "preferredStock": mm(facts.get("preferredStock")),
        # The period the INCOME figures run to, not the latest quarter tagged anywhere. The old
        # value came from the quarterly revenue point, so a row of annual figures was stamped
        # with a quarter end -- and the comps sheet then used that same date to label the live
        # SHARE PRICE, telling a reader the valuation was struck at a fiscal quarter end when it
        # was struck at whenever the quotes sweep last ran. `_build_ratios` fixed this same bug
        # for itself; `_comps_figures` never got the fix.
        "asOf": (src.get("revAnnual") or {}).get("end") or facts.get("asOf"),
        "basis": (src.get("revAnnual") or {}).get("basis"),
        # Consensus, for the forward multiples. Revenue arrives absolute and is reconciled to
        # USD millions with everything else on the row; EPS is already per share and stays so.
        "fwdEps": est.get("fwdEps"),
        "fwdRevenue": mm(est.get("fwdRevenue")),
        "fwdPeriodEnd": est.get("fwdPeriodEnd"),
        "fwdEpsAnalysts": est.get("fwdEpsAnalysts"),
        "fwdRevenueAnalysts": est.get("fwdRevenueAnalysts"),
        "sources": {k: v for k, v in {
            "revenue": src.get("revAnnual") or src.get("rev"),
            "operatingIncome": src.get("operatingIncome"),
            "da": src.get("da"),
            "cash": src.get("cash"),
            "debt": src.get("totalDebt"),
            "netIncome": src.get("netIncomeAnnual") or src.get("netIncome"),
            "shares": src.get("shares"),
            "dilutedShares": src.get("dilutedShares"),
            # Both were reaching the workbook with no provenance at all. Book value is the P/B
            # denominator, and the Sources sheet was manufacturing a blank "SEC filing" row for
            # it -- asserting a filing source while providing nothing checkable.
            "bookValue": src.get("equity"),
            "minorityInterest": src.get("minorityInterest"),
            "preferredStock": src.get("preferredStock"),
        }.items() if v},
    }


def _get_segment_candidates(ticker: str) -> str:
    """Segments scraped from a filing, for the USER to confirm -- never an input to a build.

    Same contract as get_peer_candidates and for the same reason: a suggestion the user edits,
    not a sourced figure. `schema._validate_sotp` still demands a `source` on every segment and
    still refuses the build without one, so nothing here can become a citation on its own.

    The coverage is the honest part and it is poor: three of ten large filers. `fetch_segments`
    was fixed to pick the right table (9 of 9 filers that publish one) and to keep segment profit
    as well as revenue, but seven of ten still return nothing -- which is the good failure, since
    they used to return table headers and eliminations rows dressed as businesses. So this tool
    says plainly when it has nothing, and says per segment which measures actually came back.

    That last part matters more than it looks. A row is kept only if it has REVENUE; segment
    profit is optional. A SOTP values each part on a metric, so a revenue-only suggestion quietly
    pushes the user onto a revenue multiple -- a modelling decision they should make deliberately
    rather than inherit from a scraper.
    """
    t = (ticker or "").upper().strip()
    # Gate on the universe before fetching. `sec_client.memoized` stores per ticker and caches
    # the empty result too, so an ungated tool lets arbitrary strings from a chat turn grow a
    # cache dict that has no eviction.
    if not _UNIVERSE_BY_TICKER.get(t):
        return (f"'{t}' is not in the covered universe -- ask the user for the segments and "
                f"their source")
    if not config.SEC_ENABLED:
        return "SEC data is disabled, so segments cannot be suggested -- ask the user for them"

    seg = sec_client.memoized("sec:segments", t, sec_client.fetch_segments) or {}
    rows = seg.get("rows") or []
    if not rows:
        return json.dumps({
            "ticker": t, "segments": [],
            "note": ("WARNING: no segments could be read from this filer's tables. That is the "
                     "common case -- roughly seven filers in ten return nothing -- and it is "
                     "NOT evidence the company has one segment. Say so plainly and ask the user "
                     "to name the segments and where each figure came from."),
        })

    out = []
    for r in rows:
        measures = [m for m in ("values", "profit") if r.get(m)]
        out.append({
            "segment": r.get("segment"),
            "measures": ["revenue" if m == "values" else "segment profit" for m in measures],
            "revenue": (r.get("values") or [None])[0],
            "profit": (r.get("profit") or [None])[0],
        })
    without_profit = [s["segment"] for s in out if "segment profit" not in s["measures"]]

    return json.dumps({
        "ticker": t,
        "periods": seg.get("periods") or [],
        "segments": out,
        "filing": {"form": seg.get("form"), "filed": seg.get("filingDate"),
                   "url": seg.get("url")},
        "note": ("SUGGESTIONS ONLY, scraped from the filing's own tables and not verified. Show "
                 "them and ask the user to confirm, correct or replace them, exactly as you do "
                 "with peer candidates. Every segment in a build needs a `source` the USER "
                 "stands behind -- the filing details above are material for them to cite, not "
                 "a citation you may supply on their behalf. A SOTP values each part on a "
                 "metric, so ask which metric and which multiple per segment; do not choose."
                 + ("" if not without_profit else
                    f" WARNING: no segment profit came back for {', '.join(without_profit)}, "
                    f"only revenue. Do not silently value those on a revenue multiple -- tell "
                    f"the user the profit figure is missing and ask for it.")),
    })


def _get_comps_financials(tickers: list[str]) -> str:
    """Read-only: the figures a comps table would use, so they can be discussed before building.

    This is for showing the user, NOT for feeding back into a build -- build_comps re-reads
    every figure server-side from the same caches. Nothing a model retypes from here can reach
    a cell.
    """
    if isinstance(tickers, str):
        tickers = tickers.replace(",", " ").split()
    rows = [_comps_figures(t) for t in (tickers or [])]
    for r in rows:
        r.pop("sources", None)
    return json.dumps({
        "units": "USD millions (price per share; shares in millions)",
        "companies": rows,
        "note": ("A null field means the terminal does not hold that figure -- it will show as "
                 "n/m in the workbook. Do not fill it in, and do not pass these numbers to "
                 "build_comps; it sources them itself."),
    })


def _build_model(session: Session, spec) -> str:
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            return "error: spec must be a JSON object"
    if not isinstance(spec, dict):
        return "error: spec must be a JSON object"

    try:
        data, summary = modeling.build(spec)
    except modeling.SpecIncomplete as exc:
        # Returned as text, not raised: the tool loop feeds this back so the model asks the
        # user for these. This is the branch that replaces guessing.
        return ("MISSING INPUTS -- do not build yet, and do not supply these yourself. Ask "
                "the user for exactly:\n- " + "\n- ".join(exc.problems))
    except Exception as exc:
        log.warning("model build failed: %s", exc, exc_info=True)
        return f"error building the workbook: {exc}"

    filename = modeling.filename_for(spec, summary["modelType"])
    token = store.workbooks.put({"filename": filename, "data": data}, owner=session.owner_id)
    audit.record("model_built", user_id=session.owner_id, detail=summary["modelType"])
    session.download = {"token": token, "filename": filename,
                        "url": f"/api/model/download/{token}"}
    log.info("built %s for %s (%d bytes)", summary["modelType"],
             summary["company"] or "?", len(data))
    omitted = summary.get("omitted") or []
    result = {
        "status": "workbook built and ready to download",
        "usedInputs": summary["lineItems"],
        "usedAssumptions": summary["assumptions"],
        "periods": summary["periods"],
        "scenarios": summary.get("scenarios") or {},
        "forecastPeriods": summary["forecastPeriods"],
        # The workbook's actual sheet names. Without them a live run described a five-sheet
        # workbook -- Assumptions, Cash Available, Tranches, Debt Schedule, Scenarios -- for a
        # file with ONE sheet. It had nothing truthful to read, so it described the workbook it
        # expected. Same failure as the stale comps multiples list, same fix.
        "sheets": summary.get("sheets") or [],
        "note": ("Every derived cell is a formula -- you do not know and must not state what "
                 "the model computes to. Describe ONLY the sheets listed above: do not invent "
                 "tabs, and do not tell the user to look at one that is not there."),
    }
    if omitted:
        # The workbook is real but LESS than the user may have asked for, and nothing in the file
        # says so. Left unreported this is the same failure as a wrong figure: the reader cannot
        # tell. So it comes back as an instruction, not a footnote.
        result["omittedBlocks"] = omitted
        result["youMustTellTheUser"] = (
            "The workbook is missing the blocks listed in omittedBlocks. Say so plainly in your "
            "reply, name what each one needs, and offer to rebuild once the user supplies it. Do "
            "NOT describe the model as complete.")
    return str(result)


_COMPS_DRIVERS = ("mktCap", "revenue", "operatingIncome", "da", "cash", "debt", "netIncome",
                  "bookValue")
MAX_PEER_SUGGESTIONS = 8


def _build_comps(session: Session, target, tickers) -> str:
    """Assemble and build a comps workbook from tickers alone.

    The model passes only ticker symbols. Every figure is read here, server-side, from the same
    caches _get_comps_financials reports, so there is no path by which a number the model typed
    reaches a cell -- the same guarantee build_model gets from having no field for a derived
    value.
    """
    # Fall back to whatever the page is showing before complaining. And when there is nothing to
    # fall back to, say what to DO about it: a bare "a target ticker is required" was relayed to
    # the user as "please give me the ticker symbol for NSC" -- after they had said NSC three
    # times, and when NSC is itself the ticker. An error a model cannot act on becomes a question
    # the user has already answered.
    t = (target or "").upper().strip() or (session.ticker or "")
    if not t:
        return ("error: build_comps needs `target` -- the ticker of the company being valued. "
                "The user has already named it in this conversation; it is a plain symbol like "
                "NSC, not something to look up. Pass it and call build_comps again. Do NOT ask "
                "the user for it.")
    if isinstance(tickers, str):
        tickers = tickers.replace(",", " ").split()
    peers = list(dict.fromkeys(
        x.upper().strip() for x in (tickers or []) if x and x.strip().upper() != t))
    if not (schema.MIN_COMPS_PEERS <= len(peers) <= schema.MAX_COMPS_PEERS):
        return (f"error: comps needs between {schema.MIN_COMPS_PEERS} and "
                f"{schema.MAX_COMPS_PEERS} peers (got {len(peers)}) -- call "
                f"get_peer_candidates, or ask the user which peers they want.")

    spec = {
        "model_type": "comps",
        "company": t,
        "units": "USD millions (price per share; shares in millions)",
        "target": _comps_figures(t),
        "peers": [_comps_figures(p) for p in peers],
    }
    try:
        data, summary = modeling.build(spec)
    except modeling.SpecIncomplete as exc:
        return ("MISSING INPUTS -- do not build yet, and do not supply these yourself. The "
                "terminal does not hold: " + "; ".join(exc.problems))
    except Exception as exc:
        log.warning("comps build failed: %s", exc, exc_info=True)
        return f"error building the comps workbook: {exc}"

    filename = modeling.filename_for(spec, "comps")
    token = store.workbooks.put({"filename": filename, "data": data}, owner=session.owner_id)
    audit.record("model_built", user_id=session.owner_id, detail="comps")
    session.download = {"token": token, "filename": filename,
                        "url": f"/api/model/download/{token}"}

    missing = {}
    for c in [spec["target"], *spec["peers"]]:
        gaps = [k for k in _COMPS_DRIVERS if not isinstance(c.get(k), (int, float))]
        if gaps:
            missing[c["ticker"]] = gaps
    log.info("built comps for %s (%d peers, %d bytes)", t, len(peers), len(data))
    # Read off the sheet's own column table rather than restated here. The hand-written list this
    # replaced went stale the moment the forward multiples were added, and a live run then had the
    # model describing forward EBITDA, EBIT and free-cash-flow multiples that do not exist -- it
    # had nothing truthful to read, so it filled the gap from memory.
    estimates = {tk: _estimate_basis(c) for tk, c in
                 ((c["ticker"], c) for c in [spec["target"], *spec["peers"]])
                 if _estimate_basis(c)}
    return json.dumps({
        "status": "comps workbook built and ready to download",
        "target": t,
        "peers": peers,
        "multiples": [label for _c, label, _m, _ev, _ps in templates._MULT_COLS],
        "trailingMultiplesAreOn": "LTM where the filings support it, else the fiscal year; the "
                                  "Income period column on each row says which",
        "forwardMultiplesAreConsensusEstimates": estimates or
            "no analyst coverage for any row -- the forward columns all read n/m",
        "peerStatistics": "median, mean, min and max over the peer rows only, plus n -- how many "
                          "peers each multiple actually covers",
        "driversMissingShownAsNM": missing,
        "summary": summary,
        "note": ("Every multiple is a live Excel formula; the Sources sheet and per-cell notes "
                 "trace each figure to its filing. Tell the user which drivers are n/m and why "
                 "-- e.g. banks do not report EBITDA's components cleanly, so their EV/EBITDA "
                 "and EV/EBIT show n/m. Never state a computed multiple yourself; the workbook "
                 "computes them on open. Describe ONLY the multiples listed above: the workbook "
                 "has no forward EBITDA, EBIT or free-cash-flow multiple, because no consensus "
                 "for those is available here. Say plainly that the forward columns are "
                 "estimates, and give the fiscal year END DATE and analyst count from the field "
                 "above rather than calling it 'next year' -- FY1 is the year IN PROGRESS."),
    })


def _estimate_basis(c: dict) -> str:
    """What one row's consensus is on, for the tool result. Empty when the row has none."""
    if not any(isinstance(c.get(k), (int, float)) for k in ("fwdEps", "fwdRevenue")):
        return ""
    counts = [int(c[f"{k}Analysts"]) for k in ("fwdEps", "fwdRevenue")
              if isinstance(c.get(f"{k}Analysts"), (int, float))]
    end = c.get("fwdPeriodEnd") or "period not stated"
    n = f", {min(counts)}-{max(counts)} analysts" if counts else ", analyst count not stated"
    return f"consensus for the fiscal year ending {end}{n}"


# What build_model offers. Widened deliberately, one entry at a time, as each type is finished
# and tested -- rather than exposing everything in schema.MODEL_TYPES, which would advertise a
# model the moment it existed in the engine. `comps` is absent because it has its own tool
# (build_comps sources its own figures); the statement types stay unadvertised until their turn on
# the roadmap (issue #37).
# Same framing and same ordering as the AI console's: appended last, and stated to be about
# emphasis rather than fact. It matters more here than there, because this copilot's job is to
# refuse to invent figures -- "the user works in credit" must never read as licence to assume a
# leverage ratio they did not supply.
_PROFILE_PREFACE = (
    "ABOUT THIS USER -- context for which models to suggest and which figures to ask for first. "
    "It never licenses you to supply a number the user did not give you, and it never relaxes "
    "anything above."
)


def _system_prompt_for(user) -> str:
    """The modelling prompt, plus this user's profile if they have one.

    Returns SYSTEM_PROMPT unchanged when there is nothing to add, so a user who set no profile --
    and every anonymous visitor -- gets the prompt this copilot has always sent.
    """
    lines = profile_router.prompt_lines_for(user)
    if not lines:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT + "\n\n" + _PROFILE_PREFACE + "\n" + "\n".join(lines)


_ADVERTISED = ("income_statement", "balance_sheet", "cash_flow", "three_statement",
               "dcf", "debt_schedule", "lbo", "precedents", "merger", "sotp",
               "credit_capacity", "cash_13week", "variance", "real_estate", "fx_hedge",
               "bond_pricing", "portfolio_var")


# Ratio driver name -> the key it is read from in sec:facts. Named rather than inlined because
# `sourcesAvailableFor` below needs the SAME correspondence, and using the driver names directly
# against `sources` was silently wrong in two ways:
#
#   * `revenue` is never a key in `sources` -- the payload calls it `rev` (quarterly) and
#     `revAnnual` (trailing). So the most important driver in the set could never be reported as
#     sourced, however complete its provenance was.
#   * `netIncome` IS a key, but it is the QUARTERLY figure. The ratios use `netIncomeAnnual`, so
#     the provenance offered to the model described a number the sheet had not used.
#
# Both are the same failure as a mislabelled basis: an answer about a figure other than the one on
# the page. Two prior-year balances (`totalDebtPrior`, `cashPrior`) were equally unreachable.
#
# Deliberately mirrors risk_analytics._DRIVER_FACT, which the Analyser uses for the same job --
# that duplication is pre-existing and intentional (see its docstring: the two must never disagree
# about what a company's margin is), and this change does not add a third copy, it removes an
# inline literal that had drifted from both.
_RATIO_DRIVER_FACT = {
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
    "capex": "capex",
    # Prior-year balances, so the return ratios divide by an AVERAGE rather than a closing
    # figure. Absent them the sheet falls back to period-end and says so in the row label.
    "assetsPrior": "assetsPrior",
    "equityPrior": "equityPrior",
    "totalDebtPrior": "totalDebtPrior",
    "cashPrior": "cashPrior",
}


def _build_ratios(session: Session, ticker) -> str:
    """Ratio analysis for one ticker, assembled server-side from its filings.

    Same contract as build_comps: the model passes a ticker and nothing else, and every figure is
    read here. A driver the filing does not provide stays None, which makes the ratios that depend
    on it absent from the sheet rather than computed against a zero.
    """
    t = (ticker or "").upper().strip()
    if not t:
        return "error: a ticker is required"
    facts = ((cache.get("sec:facts") or {}).get(t)
             or sec_client.memoized("sec:facts", t, sec_client.fetch_company_facts) or {})
    if not facts:
        return (f"no SEC financial data for {t} -- ask the user for the figures, do not supply "
                "your own")
    meta = _UNIVERSE_BY_TICKER.get(t)
    src = facts.get("sources") or {}

    def mm(x):
        return round(x / 1e6, 1) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    # Annual figures throughout, so a margin never divides a quarter by a year. The basis each
    # driver was read on is recorded in sec:facts sources.
    drivers = {k: [v] for k, v in ((name, mm(facts.get(fact_key)))
                                   for name, fact_key in _RATIO_DRIVER_FACT.items())
               if v is not None}

    # Label the column with the period the ANNUAL figures cover, not facts["asOf"] -- that is the
    # latest quarter's end, so a column of full-year drivers would have carried a quarter's date.
    annual_src = src.get("revAnnual") or src.get("netIncomeAnnual") or {}
    period = annual_src.get("end") or facts.get("asOf") or "latest"
    spec = {"model_type": "ratios", "company": meta[0] if meta else t,
            "units": "USD millions", "periods": [period], "drivers": drivers}
    try:
        data, _summary = modeling.build(spec)
    except modeling.SpecIncomplete as exc:
        return "cannot build the ratio sheet: " + "; ".join(exc.problems)
    except Exception as exc:
        log.warning("ratios build failed: %s", exc, exc_info=True)
        return f"error building the ratio sheet: {exc}"

    filename = modeling.filename_for(spec, "ratios")
    token = store.workbooks.put({"filename": filename, "data": data}, owner=session.owner_id)
    audit.record("model_built", user_id=session.owner_id, detail="ratios")
    session.download = {"token": token, "filename": filename,
                        "url": f"/api/model/download/{token}"}
    missing = [k for k in schema.RATIO_DRIVERS if k not in drivers]
    log.info("built ratios for %s (%d drivers, %d bytes)", t, len(drivers), len(data))
    return json.dumps({
        "status": "ratio sheet built and ready to download",
        "ticker": t,
        "asOf": period,
        "driversFound": sorted(drivers),
        "driversTheFilingDoesNotProvide": missing,
        "note": ("Every ratio is a live Excel formula over the as-filed figures, and a ratio whose "
                 "drivers are missing is left off the sheet entirely. Tell the user which drivers "
                 "were unavailable and what that costs them -- a bank reports no cost of revenue "
                 "and no classified balance sheet, so its margins, liquidity and working-capital "
                 "ratios genuinely cannot be computed. Never state a ratio value yourself."),
        # Looked up through the driver->fact-key map, not by matching driver names against
        # `sources` directly: the payload keys and the driver names are different vocabularies.
        "sourcesAvailableFor": sorted(
            name for name, fact_key in _RATIO_DRIVER_FACT.items() if src.get(fact_key)),
    })


def _mm(x) -> float | None:
    """USD -> USD millions, the same unit `_build_ratios` reports in."""
    return round(x / 1e6, 1) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _residual(total, part) -> float | None:
    """total - part, only when both sides are real filed figures. Used for the "everything else"
    plug rows below (e.g. non-current assets = total assets - current assets) -- these are
    arithmetic between two independently-tagged SEC facts, not an invented figure, and every one
    is labelled as a residual so a reader can tell it apart from a line the filer actually named.
    """
    if not isinstance(total, (int, float)) or not isinstance(part, (int, float)):
        return None
    return total - part


def _income_statement_sections(facts: dict) -> dict:
    """Revenue down through operating expenses, built from whichever real figures the filing
    provides. Nothing here is guessed: cost_of_revenue and operating_expenses are each either a
    directly-tagged figure or a subtraction between two other directly-tagged ones (gross profit
    less operating income), and a row born that way says so in its own label.
    """
    sections: dict[str, list[dict]] = {}
    rev = facts.get("revAnnual")
    if rev is None:
        return sections
    sections["revenue"] = [{"label": "Total revenue", "values": [rev]}]

    cogs = facts.get("cogs")
    if cogs is not None:
        sections["cost_of_revenue"] = [{"label": "Cost of revenue", "values": [cogs]}]

    gross_profit, op_inc, da = facts.get("grossProfit"), facts.get("operatingIncome"), facts.get("da")
    # EBIT is struck two ways depending on whether a cost-of-revenue split exists (schema.py's
    # two `ebit` Derived rows, disambiguated by whether gross_profit is present) -- so the base
    # this section has to reconcile against is gross profit when there is a COGS line, and
    # revenue itself when there is not.
    opex_base = gross_profit if cogs is not None else rev
    total_opex = _residual(opex_base, op_inc)
    if total_opex is not None:
        if da is not None and da <= total_opex:
            other = total_opex - da
            sections["operating_expenses"] = [
                {"label": "Depreciation and amortisation", "values": [da], "role": "da"},
                {"label": "Other operating expenses (SG&A, R&D, etc. -- not broken out "
                          "separately by the filer)", "values": [other]},
            ]
        else:
            sections["operating_expenses"] = [
                {"label": "Operating expenses (SG&A, R&D, D&A, etc. -- not broken out "
                          "separately by the filer)", "values": [total_opex]},
            ]

    interest = facts.get("interestExpense")
    if interest is not None:
        sections["other_income_expense"] = [
            {"label": "Interest expense", "values": [-abs(interest)]},
        ]
    return sections


def _income_statement_tax_rate(facts: dict) -> float | None:
    """The effective rate the filing itself supports (tax expense / pre-tax income), not a
    statutory rate someone typed -- same reasoning _get_cost_of_capital applies to cost of debt.
    Refused outside 0-65%: a loss year or an unusual credit makes the ratio meaningless as a
    forward rate, and passing it through would silently produce a net income nobody's filing
    reported.
    """
    tax, pretax = facts.get("taxExpense"), facts.get("pretaxIncome")
    if not isinstance(tax, (int, float)) or not isinstance(pretax, (int, float)) or pretax <= 0:
        return None
    rate = round(tax / pretax, 4)
    return rate if 0 <= rate <= 0.65 else None


def _balance_sheet_sections(facts: dict) -> dict:
    """Assets, liabilities and equity, granular where the filer's tags support it and a single
    total where they do not (a bank's unclassified balance sheet has no current/non-current
    split -- see the same caveat in build_ratios). Every "Other ..." row is total-minus-parts
    over real filed figures, and the arithmetic is what the balance tie-out below re-derives
    independently.
    """
    sections: dict[str, list[dict]] = {}
    assets, cur_assets = facts.get("assets"), facts.get("currentAssets")
    if assets is not None:
        if cur_assets is not None:
            rows = []
            cash, ar, inv = facts.get("cash"), facts.get("receivables"), facts.get("inventory")
            named = sum(v for v in (cash, ar, inv) if isinstance(v, (int, float)))
            if cash is not None:
                rows.append({"label": "Cash and equivalents", "values": [cash]})
            if ar is not None:
                rows.append({"label": "Accounts receivable", "values": [ar]})
            if inv is not None:
                rows.append({"label": "Inventory", "values": [inv]})
            other_current = _residual(cur_assets, named)
            if other_current is not None:
                rows.append({"label": "Other current assets", "values": [other_current]})
            ppe = facts.get("ppe")
            non_current = _residual(assets, cur_assets)
            if ppe is not None and non_current is not None:
                rows.append({"label": "Property, plant & equipment, net", "values": [ppe]})
                other_nc = _residual(non_current, ppe)
                if other_nc is not None:
                    rows.append({"label": "Other non-current assets, incl. goodwill "
                                          "and intangibles", "values": [other_nc]})
            elif non_current is not None:
                rows.append({"label": "Non-current assets, incl. PP&E, goodwill and "
                                      "intangibles", "values": [non_current]})
            sections["assets"] = rows
        else:
            sections["assets"] = [{"label": "Total assets", "values": [assets]}]

    liab, cur_liab = facts.get("liabilities"), facts.get("currentLiabilities")
    if liab is not None:
        if cur_liab is not None:
            rows = []
            ap = facts.get("payables")
            if ap is not None:
                rows.append({"label": "Accounts payable", "values": [ap]})
            other_cur = _residual(cur_liab, ap if ap is not None else 0)
            if other_cur is not None:
                rows.append({"label": "Other current liabilities", "values": [other_cur]})
            non_current = _residual(liab, cur_liab)
            if non_current is not None:
                rows.append({"label": "Long-term debt and other non-current liabilities",
                             "values": [non_current]})
            sections["liabilities"] = rows
        else:
            sections["liabilities"] = [{"label": "Total liabilities", "values": [liab]}]

    equity = facts.get("equity")
    if equity is not None:
        rows = [{"label": "Total stockholders' equity", "values": [equity]}]
        nci = facts.get("minorityInterest")
        if nci is not None:
            rows.append({"label": "Noncontrolling interests", "values": [nci]})
        preferred = facts.get("preferredStock")
        if preferred is not None:
            rows.append({"label": "Preferred stock", "values": [preferred]})
        sections["equity"] = rows
    return sections


def _cash_flow_sections(facts: dict) -> dict:
    sections: dict[str, list[dict]] = {}
    cfo = facts.get("cfo")
    if cfo is not None:
        sections["operating"] = [{"label": "Net cash from operations", "values": [cfo]}]
    cfi = facts.get("cfi")
    if cfi is not None:
        sections["investing"] = [{"label": "Net cash from investing", "values": [cfi]}]
    cff = facts.get("cff")
    if cff is not None:
        sections["financing"] = [{"label": "Net cash from financing", "values": [cff]}]
    return sections


_SPREAD_SECTION_KEYS = {
    "income_statement": ("revenue", "cost_of_revenue", "operating_expenses", "other_income_expense"),
    "balance_sheet": ("assets", "liabilities", "equity"),
    "cash_flow": ("operating", "investing", "financing"),
}
_SPREAD_SECTION_KEYS["three_statement"] = (
    _SPREAD_SECTION_KEYS["income_statement"] + _SPREAD_SECTION_KEYS["balance_sheet"]
    + _SPREAD_SECTION_KEYS["cash_flow"])


def _spread_tie_out(facts: dict) -> dict:
    """Two checks independent of anything build_spread derives itself, because a mismatch here
    means the EXTRACTION is off (wrong period, wrong tag, a restatement), not that a figure is
    missing. Neither is fabricated to pass: absent inputs mean the check is reported as
    unavailable rather than silently skipped.
    """
    out: dict = {}
    assets, liab, equity = facts.get("assets"), facts.get("liabilities"), facts.get("equity")
    nci = facts.get("minorityInterest") or 0
    preferred = facts.get("preferredStock") or 0
    # Individual isinstance checks chained with `and`, not all(...) over a tuple: mypy narrows
    # each variable's type from the former, not the latter.
    if (isinstance(assets, (int, float)) and isinstance(liab, (int, float))
            and isinstance(equity, (int, float))):
        diff = assets - liab - equity - nci - preferred
        pct = abs(diff) / assets if assets else None
        out["balanceSheet"] = {
            "assetsLessLiabilitiesAndEquityUSD": round(diff, 0),
            "pctOfAssets": round(pct, 4) if pct is not None else None,
            "status": ("ties" if pct is not None and pct < 0.01
                       else "does not tie -- check for a noncontrolling interest, preferred "
                            "stock, or basis mismatch not captured above"),
        }
    else:
        out["balanceSheet"] = {"status": "not checked -- assets, liabilities or equity missing"}

    cash_prior, cfo, cfi, cff, cash = (facts.get("cashPrior"), facts.get("cfo"), facts.get("cfi"),
                                       facts.get("cff"), facts.get("cash"))
    if (isinstance(cash_prior, (int, float)) and isinstance(cfo, (int, float))
            and isinstance(cfi, (int, float)) and isinstance(cff, (int, float))
            and isinstance(cash, (int, float))):
        implied = cash_prior + cfo + cfi + cff
        diff = implied - cash
        pct = abs(diff) / cash if cash else None
        out["cashFlow"] = {
            "impliedLessReportedEndingCashUSD": round(diff, 0),
            "status": ("ties" if pct is not None and pct < 0.02
                       else "does not tie exactly -- often FX translation or a discontinued "
                            "operation the three flows above do not carry"),
        }
    else:
        out["cashFlow"] = {"status": "not checked -- beginning cash, ending cash, or one of "
                                      "the three cash-flow sections is missing"}
    return out


def _build_spread(session: Session, ticker, statement_type: str = "three_statement") -> str:
    """Spread a company's own filed IS/BS/CF into a model, tied out against itself.

    Same contract as build_ratios: pass a ticker and nothing else, every figure is read from SEC
    filings server-side, and a figure the filing does not provide leaves the corresponding row --
    or the whole section -- out rather than guessed. This is a SINGLE historical period (the
    latest the filer's tags support), not a multi-year spread: extending it is future work, not a
    silent limitation.
    """
    t = (ticker or "").upper().strip()
    st = (statement_type or "three_statement").strip().lower()
    if st not in _SPREAD_SECTION_KEYS:
        return (f"unknown statement_type '{statement_type}' -- valid values are "
                f"{', '.join(_SPREAD_SECTION_KEYS)}")
    if not t:
        return "error: a ticker is required"
    facts = ((cache.get("sec:facts") or {}).get(t)
             or sec_client.memoized("sec:facts", t, sec_client.fetch_company_facts) or {})
    if not facts:
        return f"no SEC financial data for {t} -- ask the user for the figures, do not supply your own"
    meta = _UNIVERSE_BY_TICKER.get(t)

    all_sections = {
        **_income_statement_sections(facts),
        **_balance_sheet_sections(facts),
        **_cash_flow_sections(facts),
    }
    wanted = _SPREAD_SECTION_KEYS[st]
    sections = {k: [{**row, "values": [_mm(row["values"][0])]} for row in rows]
                for k, rows in all_sections.items() if k in wanted}

    annual_src = (facts.get("sources") or {}).get("revAnnual") or {}
    period = annual_src.get("end") or facts.get("asOf") or "latest"
    assumptions: dict = {}
    if st in ("income_statement", "three_statement") and "revenue" in sections:
        rate = _income_statement_tax_rate(facts)
        if rate is not None:
            assumptions["tax_rate"] = rate
    if st in ("cash_flow", "three_statement") and "operating" in sections:
        opening = _mm(facts.get("cashPrior"))
        if opening is not None:
            assumptions["opening_cash"] = opening

    spec = {"model_type": st, "company": meta[0] if meta else t, "units": "USD millions",
            "periods": [period], "sections": sections}
    if assumptions:
        spec["assumptions"] = assumptions

    try:
        data, _summary = modeling.build(spec)
    except modeling.SpecIncomplete as exc:
        return json.dumps({
            "status": "cannot build yet",
            "ticker": t,
            "problems": exc.problems,
            "note": ("Each item above is either not tagged by this filer or excluded because "
                     "the tie-out inputs for it were incomplete. Ask the user for it directly, "
                     "or try a narrower statement_type if only one statement is missing data."),
        })
    except Exception as exc:
        log.warning("spread build failed: %s", exc, exc_info=True)
        return f"error building the spread: {exc}"

    filename = modeling.filename_for(spec, st)
    token = store.workbooks.put({"filename": filename, "data": data}, owner=session.owner_id)
    audit.record("model_built", user_id=session.owner_id, detail=f"spread:{st}")
    session.download = {"token": token, "filename": filename,
                        "url": f"/api/model/download/{token}"}
    log.info("built spread for %s (%s, %d bytes)", t, st, len(data))
    return json.dumps({
        "status": f"{st} spread built and ready to download",
        "ticker": t,
        "asOf": period,
        "sectionsBuilt": sorted(sections),
        "tieOut": _spread_tie_out(facts),
        "note": ("Every figure is read from this filer's own SEC tags for a single historical "
                 "period; rows labelled 'Other ...' are a residual between two filed totals, "
                 "not a line the filer named. tieOut checks the balance sheet and cash flow "
                 "independently of anything build_spread derived, so a mismatch there points at "
                 "the underlying filing, not at this tool. Tell the user about any section the "
                 "filing could not support and about a tie-out that does not tie -- never present "
                 "this as a complete substitute for the actual 10-K."),
    })


def _get_cost_of_capital(ticker: str) -> str:
    """What the terminal holds for a WACC build: beta, the risk-free rate, and the capital weights.

    Read-only, and deliberately so. Unlike comps and ratios, a DCF's assumptions are the user's
    call -- an equity risk premium is a house view, not a filing -- so this reports what is on hand
    and leaves the choice with them. Every figure carries where it came from, because "beta 1.1"
    with no source is exactly the kind of number that gets waved through.
    """
    t = (ticker or "").upper().strip()
    funds = (cache.get("fundamentals") or {}).get(t) or {}
    facts = (cache.get("sec:facts") or {}).get(t) or {}
    meta = _UNIVERSE_BY_TICKER.get(t)

    mc_b = funds.get("mc")
    debt = facts.get("totalDebt")
    interest = facts.get("interestExpense")
    # Implied cost of debt: what the company actually pays over what it owes. A crude average
    # rather than a marginal rate -- it is last year's interest on this year's balance -- but it is
    # grounded in the filing, which a typed 6% is not.
    implied_cod = (round(interest / debt, 4)
                   if isinstance(interest, (int, float)) and isinstance(debt, (int, float))
                   and debt else None)
    rf = cache.get("yield:10Y")
    return json.dumps({
        "ticker": t,
        "company": meta[0] if meta else t,
        "riskFreeRate": (round(rf / 100, 5) if isinstance(rf, (int, float)) else None),
        "riskFreeSource": "10-year Treasury yield from the terminal's curve, as a decimal",
        "beta": funds.get("beta"),
        "betaSource": "yfinance fundamentals",
        "marketEquity": (round(mc_b * 1000, 1) if isinstance(mc_b, (int, float)) else None),
        "marketDebt": (round(debt / 1e6, 1) if isinstance(debt, (int, float)) else None),
        "impliedCostOfDebt": implied_cod,
        "impliedCostOfDebtSource": ("interest expense / total debt from SEC filings -- an average "
                                    "rate on last year's interest, not a marginal one"),
        "units": "USD millions for equity and debt; rates as decimals",
        "note": ("The equity risk premium is a house view and is NOT here -- ask the user for it. "
                 "Show these figures and let them confirm or override each before you build; they "
                 "are the terminal's best available, not the user's own assumptions. Then pass "
                 "risk_free_rate, equity_risk_premium, beta, cost_of_debt, market_equity and "
                 "market_debt to build_model and the workbook derives WACC and shows the working."),
    })


def _spec_doc() -> str:
    lines = []
    for key in _ADVERTISED:
        m = schema.MODEL_TYPES[key]
        secs = ", ".join(f"{s.key}{'*' if s.required else ''}" for s in m.sections)
        assums = ", ".join(f"{a.key}{'?' if a.optional else ''}" for a in m.assumptions)
        lines.append(f"- {key}: sections [{secs}] assumptions [{assums or 'none'}]")
    lines.append("- debt_schedule also needs `tranches`: a list of {label, opening, rate, "
                 "amortisation?, priority?, sweepable?}. Rates and amortisation are FRACTIONS "
                 "(7.5% is 0.075). Priority 1 sweeps first. sweepable=false for a facility that "
                 "cannot be prepaid, such as senior notes.")
    lines.append("- three_statement takes the same `tranches` OPTIONALLY, and then builds the "
                 "debt schedule as a fourth sheet and links it in: the P&L row you tag "
                 "role='interest', the financing row you tag role='debt_repayment', and the "
                 "balance-sheet row you tag role='debt' are all driven from it. With tranches "
                 "you must also give sections.cash_available -- one figure per period, forecast "
                 "columns included -- and assumptions minimum_cash and sweep_pct. That figure "
                 "must be cash available for debt service BEFORE interest: the sweep deducts "
                 "interest itself, so a figure already net of it charges interest twice and "
                 "understates every repayment. Ask the user for it on that basis; do not reuse "
                 "an operating cash-flow figure unless they confirm it is pre-interest.")
    lines.append("- three_statement also takes an OPTIONAL `capex` object: {opening_ppe, "
                 "additions (one figure per period), life (in periods), salvage, method}. method "
                 "is 'straight_line' or 'declining_balance' and becomes a CELL the reader can "
                 "switch. Given it, the model gains a capex schedule rolling PP&E forward, and "
                 "the rows you tag role='da', role='capex' and role='ppe' are driven from it. "
                 "Ask for salvage and life outright -- there is no default, because both set the "
                 "depreciation charge and therefore EBIT and tax. Salvage is often zero, but it "
                 "has to be the user saying so.")
    lines.append("- lbo takes the same `tranches`, the entry revenue as sections.revenue, and the "
                 "holding period in forecast_periods. Do not supply sponsor equity; it is derived.")
    lines.append("- merger takes `acquirer` and `target` objects {name, net_income, pretax_income, "
                 "shares, price} plus assumptions {offer_price, cash_pct, stock_pct, debt_pct, "
                 "cost_of_debt, interest_on_cash, tax_rate, synergies?, transaction_fee_pct?}. The "
                 "three consideration shares MUST sum to 1. Do not supply pro-forma EPS or the "
                 "accretion; both are derived.")
    lines.append("- merger also allocates the purchase price when you give target.book_equity, "
                 "with optional assumptions {asset_writeup, intangibles, intangible_life}. Ask "
                 "for these: without them the model omits intangible amortisation and reports "
                 "the deal as MORE accretive than it is. Goodwill and the deferred tax are "
                 "derived -- never supply either.")
    lines.append("- merger adds a pro-forma combined balance sheet when BOTH parties also carry "
                 "`assets` and `liabilities` and the allocation is present. Equity is derived "
                 "from the totals, never supplied, and the sheet proves it balances.")
    lines.append("- credit_capacity is point-in-time and takes no periods: assumptions {ebitda, "
                 "ebit, existing_debt, existing_interest, cash, marginal_rate, max_leverage, "
                 "min_coverage}. It reports capacity under each covenant and the binding one.")
    lines.append(f"- cash_13week takes weekly `periods` (up to "
                 f"{config.MODELING_MAX_PERIODS}), sections {{receipts*, disbursements}} and "
                 "assumptions {opening_cash, minimum_cash?, revolver_capacity?}. The deliverable "
                 "is the low point, not the total.")
    lines.append("- variance takes `lines`: a list of {label, actual, budget, is_cost?}. Set "
                 "is_cost on expense rows or spending OVER budget will read as favourable.")
    lines.append("- sotp takes `segments`: 2 to 12 of {name, metric, value, multiple, source}, "
                 "plus assumptions {net_debt, shares_outstanding, conglomerate_discount?}. A "
                 "negative segment (corporate overhead) is normal and is carried as a deduction. "
                 "`source` is REQUIRED per segment: the terminal cannot read segment financials "
                 "out of filings reliably, so they are the user's.")
    lines.append("- precedents takes `transactions`: 3 to 15 of {acquirer, target, source, ev, "
                 "date?, revenue?, ebitda?, ebit?, offer_price?, unaffected_price?}, plus optional "
                 "`target_metrics` {revenue, ebitda, ebit, net_debt, shares, unaffected_price} for "
                 "an implied value. `source` is REQUIRED on every deal and the build fails without "
                 "it -- the terminal cannot source deal data, so the figures are the user's.")
    return "\n".join(lines)


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_sec_financials",
            "description": (
                "Look up a company's as-filed SEC headline financials to seed a model: "
                "latest-quarter revenue, net income and EPS; total assets, liabilities, equity "
                "and shares outstanding; a quarterly revenue trend; and a full-year income "
                "statement down to net income, including cost of revenue, gross profit, "
                "operating income, D&A, interest and tax. Operating expenses are NOT broken out "
                "-- filers do not tag them at this level -- so this seeds a model and is never a "
                "complete statement. Call it when the user names a ticker."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Ticker symbol, e.g. AAPL"},
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_uploaded_inputs",
            "description": (
                "Read the spreadsheet or CSV the user attached to this conversation. Returns "
                "their line-item labels and figures by period, verbatim. Call this whenever "
                "the user mentions a file they dragged in."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
        {
        "type": "function",
        "function": {
            "name": "get_peer_candidates",
            "description": (
                "Suggest peer companies for a comps model, ranked by INDUSTRY first (the "
                "filer's own SIC code from its SEC submissions), then by market-cap proximity "
                "within each industry tier. Sector alone is far too coarse to pick comparables "
                "from. Call this when the user wants a comps model but hasn't named peers "
                "themselves. The result reports how many candidates share the target's "
                "industry, and warns when none do -- pass that warning on rather than "
                "presenting a same-sector list as a peer set."
            ),
            "parameters": {
                "type": "object",
                "properties": {"ticker": {"type": "string"}},
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_segment_candidates",
            "description": (
                "Suggest business segments for a sum-of-the-parts, scraped from the filer's own "
                "segment table. SUGGESTIONS ONLY -- show them and have the user confirm, correct "
                "or replace them, the same way you do with get_peer_candidates. Coverage is poor "
                "and honest about it: roughly three filers in ten return anything, and an empty "
                "result means the table could not be read, NOT that the company has one segment. "
                "Segment profit is often missing where revenue is present, and the result says "
                "so per segment -- do not value a segment on revenue just because that is what "
                "came back. Every segment in a build still needs a `source` the user stands "
                "behind; the filing reference here is material for them to cite, not a citation "
                "you may supply for them."
            ),
            "parameters": {
                "type": "object",
                "properties": {"ticker": {"type": "string"}},
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_comps_financials",
            "description": (
                "Read-only: the figures a comps table would use, so they can be shown to the "
                "user and discussed BEFORE building. This is NOT an input path -- build_comps "
                "re-reads every figure server-side from the same caches, so do not retype "
                "anything from here into a build. A null field means that figure is genuinely "
                "unavailable -- report it as unavailable, never substitute a guess."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tickers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["tickers"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_model",
            "description": (
                "Build a financial model workbook from raw inputs and assumptions. This is the "
                "tool for EVERY model type listed below -- statements, DCF, debt schedule, LBO, "
                "merger, SOTP, precedents, credit capacity, 13-week cash flow and budget "
                "variance -- selected with model_type. Only comps and ratios have tools of their "
                "own (build_comps, build_ratios), because those source their own figures. Every "
                "derived cell is written as a live Excel formula by the engine -- you supply ONLY "
                "actual figures and assumption values, never a subtotal, margin, EBIT, net "
                "income, free cash flow or valuation. If anything is missing this returns "
                "the list of what to ask the user for; ask for exactly those and call again."
                "\n\nspec fields: model_type, company, units (e.g. 'USD millions'), periods "
                "(historical column headings), forecast_periods (optional), sections (an "
                "object mapping a section key to a list of {label, values, role?} where "
                "values has one number per historical period and label is the USER'S OWN "
                "wording; omit a section entirely rather than padding it with a zero row), "
                "assumptions (an object of assumption key to number; percentages "
                "as decimals, so 8% is 0.08). Optional role on a row is one of "
                f"{', '.join(schema.ROLES)} and links statements together.\n\n"
                "Optional 'scenarios': an object of case name to the assumptions that case "
                "changes, e.g. {'upside': {'revenue_growth': 0.12}, 'downside': "
                "{'revenue_growth': 0.02}}. The base case is the 'assumptions' block itself, so "
                "do not name a case 'base' and only list what differs. The workbook gets a case "
                "selector and the whole model recomputes on it. Use this when the user asks for "
                f"scenarios, cases, or an upside/downside -- at most "
                f"{config.MODELING_MAX_SCENARIOS} beside the base. Never invent scenario values "
                "the user did not give you.\n\n"
                f"Model types:\n{_spec_doc()}\n(* = required section, ? = optional assumption)"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "spec": {
                        "type": "object",
                        "description": "The model specification described above.",
                    },
                },
                "required": ["spec"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_cost_of_capital",
            "description": (
                "Look up what the terminal holds for a WACC build: beta, the 10-year Treasury yield "
                "as a risk-free rate, market value of equity and debt, and a cost of debt implied "
                "by interest expense over total debt. Read-only reference -- show these to the user "
                "and let them confirm or override each, then pass them to build_model as DCF "
                "assumptions so the workbook derives WACC and shows its working. The equity risk "
                "premium is a house view and is not available here; ask the user for it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "The company's ticker, e.g. AAPL"},
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_ratios",
            "description": (
                "Build a ratio-analysis workbook for one company from its filings: margins, ROE, "
                "ROA, ROIC, current and quick ratios, Debt/EBITDA, Debt/equity, interest coverage, "
                "DSO, DIO, DPO, the cash conversion cycle and net working capital. You supply ONLY "
                "the ticker -- the engine reads every figure itself and writes each ratio as a live "
                "Excel formula, showing intermediate steps such as the effective tax rate and "
                "invested capital as their own rows. Do NOT pass any numbers. A ratio whose drivers "
                "the filing does not provide is left off the sheet rather than guessed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "The company's ticker, e.g. AAPL"},
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_spread",
            "description": (
                "Spread a company's own filed income statement, balance sheet and cash flow "
                "statement into a model, sourced entirely from its SEC filings. You supply ONLY "
                "the ticker and, optionally, statement_type ('income_statement', "
                "'balance_sheet', 'cash_flow', or the default 'three_statement' for all three "
                "linked). This is a single historical period, not a multi-year spread. The "
                "result reports a TIE-OUT: whether assets equal liabilities plus equity, and "
                "whether beginning cash plus the three cash-flow sections equals ending cash, "
                "checked independently of anything the tool itself derived. Report a tie-out "
                "that does not tie to the user rather than presenting the workbook as clean -- it "
                "means the underlying filing does not reconcile the way this tool read it, not "
                "that the tool is wrong. A row labelled 'Other ...' is a residual between two "
                "filed totals, never an invented figure. Do NOT pass any numbers yourself."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "The company's ticker, e.g. AAPL"},
                    "statement_type": {
                        "type": "string",
                        "enum": ["income_statement", "balance_sheet", "cash_flow",
                                 "three_statement"],
                        "description": "Which statement(s) to spread. Defaults to three_statement.",
                    },
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_comps",
            "description": (
                "Build a trading-comparables workbook: EV/Revenue, EV/EBITDA, EV/EBIT, P/E, "
                "P/S and P/B across the peer set, with median/mean/min/max over the PEER rows "
                "only, and an implied valuation for the target. You supply ONLY the target "
                "ticker and the peer ticker list -- the engine sources every figure from SEC "
                "filings and market data itself and writes every multiple as a live Excel "
                "formula. Do NOT pass any numbers or multiples, including figures you saw from "
                "get_comps_financials. A metric a company does not report shows as n/m."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Ticker being valued, e.g. AAPL"},
                    "tickers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": ("Peer tickers, 3 to 8 of them. The target is added "
                                        "automatically and must not be repeated here."),
                    },
                },
                "required": ["target", "tickers"],
            },
        },
    },
]


# Tool name -> the function that implements it, unwrapped.
#
# `_tools` below binds most of these into session-carrying lambdas, and a lambda has no
# docstring -- which is why the schema/docstring agreement that `copilot.py` has been held to
# since the `get_quote` incident was never extended to this router. It went unchecked long
# enough for three descriptions to drift into saying the opposite of their implementations:
# `get_peer_candidates` advertised the sector-and-size ranking its own docstring records as
# discarded, `build_model` introduced itself as the DCF tool after the scope lock had been
# lifted to thirteen types, and `get_comps_financials` invited use as a model input while the
# docstring called it explicitly not an input path. These are prompt text, so each one was a
# live behaviour bug rather than a documentation nit.
TOOL_IMPLS = {
    "get_sec_financials": _get_sec_financials,
    "get_uploaded_inputs": _get_uploaded_inputs,
    "get_peer_candidates": _get_peer_candidates,
    "get_segment_candidates": _get_segment_candidates,
    "get_comps_financials": _get_comps_financials,
    "build_model": _build_model,
    "build_comps": _build_comps,
    "build_ratios": _build_ratios,
    "build_spread": _build_spread,
    "get_cost_of_capital": _get_cost_of_capital,
}


def _tools(session: Session) -> dict:
    return {
        "get_sec_financials": _get_sec_financials,
        "get_uploaded_inputs": lambda **_: _get_uploaded_inputs(session),
        "get_peer_candidates": _get_peer_candidates,
        "get_segment_candidates": _get_segment_candidates,
        "get_comps_financials": lambda tickers=None, **_: _get_comps_financials(tickers),
        "build_model": lambda spec=None, **_: _build_model(session, spec),
        "build_comps": lambda target=None, tickers=None, **_: _build_comps(session, target,
                                                                           tickers),
        "build_ratios": lambda ticker=None, **_: _build_ratios(session, ticker),
        "build_spread": lambda ticker=None, statement_type="three_statement", **_: _build_spread(
            session, ticker, statement_type),
        "get_cost_of_capital": lambda ticker=None, **_: _get_cost_of_capital(ticker),
    }


@router.post("/api/model/upload")
async def upload(file: UploadFile = File(...), user=Depends(get_current_user)):
    """Parse a dragged .xlsx/.csv in memory and hand back a token. HTTP 200 either way --
    a rejected upload is a normal outcome the user needs to read, not an error state."""
    if not config.MODELING_ENABLED:
        return {"error": "MODELING OFFLINE: the modeling copilot is disabled."}

    # Read capped: an unbounded read would let a large upload allocate before any size
    # check could run.
    data = await file.read(config.MODELING_UPLOAD_MAX_BYTES + 1)
    try:
        parsed = uploads.parse(file.filename or "", data)
    except uploads.UploadRejected as exc:
        return {"error": str(exc)}

    token = store.uploads.put(parsed, owner=user["id"])
    return {
        "uploadToken": token,
        "filename": parsed["filename"],
        "periods": parsed["periods"],
        "rowCount": len(parsed["rows"]),
        "summary": uploads.summarize(parsed),
    }


@router.get("/api/model/download/{token}")
def download(token: str, user=Depends(get_current_user)):
    """A3. The token was never guessable (secrets.token_urlsafe(16), 128 bits) -- what this
    fixes is a SHARED url, a far more likely leak than a brute force. A token owned by
    someone else must return the identical 404 body an expired token gets: a distinguishable
    response would be an oracle telling an attacker which tokens exist."""
    entry = store.workbooks.get(token, owner=user["id"])
    if not entry:
        return Response("This download has expired -- rebuild the model to get a fresh link.",
                        status_code=404, media_type="text/plain")
    audit.record("model_downloaded", user_id=user["id"], username=user["username"],
                 detail=entry["filename"])
    return Response(
        entry["data"], media_type=XLSX_MEDIA,
        headers={"Content-Disposition": f'attachment; filename="{entry["filename"]}"'},
    )


@router.post("/api/model/chat")
def chat(body: ChatBody, request: Request, user=Depends(get_current_user_optional)):
    """One conversational turn. Always HTTP 200 with {answer, download?} -- like /api/copilot,
    failures are reported in-band because the frontend renders whatever comes back."""
    if not config.MODELING_ENABLED:
        return {"answer": "MODELING OFFLINE: the modeling copilot is disabled."}
    if not llm.available():
        return {"answer": "MODELING OFFLINE: no API key configured yet. "
                          "Set OPENROUTER_API_KEY and restart the server."}
    subject = llm_budget.subject_for(user, request)
    decline = llm_budget.decline_reason(subject)
    if decline:
        return {"answer": f"MODELING BUSY: {decline}"}

    session = Session(body.uploadToken, body.ticker, owner_id=user["id"] if user is not None else None)

    prior = [{"role": t.role, "content": t.content} for t in body.history
             if t.role in ("user", "assistant") and t.content]
    prior = prior[-config.MODELING_HISTORY_MAX_MSGS:]

    context = []
    if body.ticker:
        context.append(f"The user is looking at {body.ticker.upper()}.")
    uploaded = (store.uploads.get(session.upload_token, owner=session.owner_id)
                if session.upload_token else None)
    if uploaded:
        context.append(f"A file is attached: {uploaded['filename']} -- "
                       f"{uploads.summarize(uploaded)}. Call get_uploaded_inputs to read it.")

    question = body.question
    if context:
        question = " ".join(context) + "\n\n" + question

    messages = [
        {"role": "system", "content": _system_prompt_for(user)},
        *prior,
        {"role": "user", "content": question},
    ]

    try:
        answer = llm.run_tools(messages, TOOL_SCHEMAS, _tools(session), subject=subject)
        # A turn that produces neither text nor a workbook is a failure, not an answer, and it
        # reached the user as a blank chat bubble. Measured against the live model it happened on
        # roughly two first attempts in five, and a single retry cleared every one of them -- so
        # retry once here rather than making the user resend and wonder what they did wrong. Only
        # fires on the unambiguous nothing-at-all case, so it costs nothing on a normal turn.
        if not (answer or "").strip() and not session.download:
            log.info("model returned nothing and built nothing -- retrying once")
            answer = llm.run_tools(messages, TOOL_SCHEMAS, _tools(session), subject=subject)
    except llm.LLMRateLimitError:
        return {"answer": "MODELING BUSY: rate limited upstream. Try again shortly."}

    if answer is None:
        return {"answer": "MODELING ERROR: the model call failed. Check server logs."}

    # Empty is not the same as failed: the model can complete its tool calls and then return no
    # text. `run_tools` reports that as "" and it used to pass straight through.
    if not answer.strip():
        if session.download:
            # Describe the file, never its contents. The same rule the model works under: the
            # figures live in the workbook, where they can be seen being computed.
            answer = (f"Built {session.download['filename']}. Every derived cell is a live "
                      f"formula, so open it to see the figures and the working behind them.")
        else:
            answer = ("MODELING ERROR: the model returned nothing, twice. Try again, or restate "
                      "what you want built and the figures you have.")

    out: dict = {"answer": answer}
    if session.download:
        out["download"] = session.download
    return out
