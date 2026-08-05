"""Model shapes: sections, subtotals, required assumptions. No line items."""

from dataclasses import dataclass, field

from server import config

ROLES = ("cash", "retained_earnings", "debt", "da", "interest", "debt_repayment",
         "ppe", "capex")


@dataclass(frozen=True)
class Section:
    """A block of caller-supplied rows plus the subtotal formula that closes it."""
    key: str
    title: str
    subtotal: str
    required: bool = False
    growth: str | None = None
    deduction: bool = False


@dataclass(frozen=True)
class Derived:
    """A row the engine computes. `terms` are (sign, ref) pairs summed together, where a ref
    names a section subtotal or an earlier derived row. `multiplier` names an assumption the
    sum is multiplied by. `requires` names refs without which the row is meaningless and is
    skipped entirely -- that is how an income statement with no cost-of-revenue section
    simply has no gross-profit row, rather than a gross profit equal to revenue.

    kind='opening' is the roll-forward case: the first period takes the named assumption,
    every later period takes the prior period's value of `terms[0]`.
    """
    key: str
    label: str
    terms: tuple[tuple[int, str], ...] = ()
    multiplier: str | None = None
    requires: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    kind: str = "sum"
    opening_assumption: str | None = None
    emphasis: bool = False
    check: bool = False


@dataclass(frozen=True)
class Assumption:
    key: str
    label: str
    fmt: str = "pct"            # pct | x | num | money
    forecast_only: bool = False  # required only when forecast periods were requested
    optional: bool = False


@dataclass(frozen=True)
class ModelType:
    key: str
    title: str
    sheet: str
    sections: tuple[Section, ...] = ()
    derived: tuple[Derived, ...] = ()
    assumptions: tuple[Assumption, ...] = ()
    supports_forecast: bool = True
    forecast_sections: bool = True  # False when the model projects via its own bridge (DCF)
    note: str = ""
    composite: tuple[str, ...] = field(default=())


INCOME_STATEMENT = ModelType(
    key="income_statement",
    title="Income Statement",
    sheet="Income Statement",
    sections=(
        Section("revenue", "Revenue", "Total revenue", required=True, growth="revenue_growth"),
        Section("cost_of_revenue", "Cost of revenue", "Total cost of revenue",
                growth="cost_growth", deduction=True),
        Section("operating_expenses", "Operating expenses", "Total operating expenses",
                growth="cost_growth", deduction=True),
        Section("other_income_expense", "Other income / (expense)",
                "Total other income / (expense)", growth="cost_growth"),
    ),
    derived=(
        Derived("gross_profit", "Gross profit",
                ((1, "revenue"), (-1, "cost_of_revenue")), requires=("cost_of_revenue",)),
        Derived("ebit", "Operating income (EBIT)",
                ((1, "gross_profit"), (-1, "operating_expenses")),
                requires=("gross_profit",), emphasis=True),
        Derived("ebit", "Operating income (EBIT)",
                ((1, "revenue"), (-1, "operating_expenses")),
                excludes=("gross_profit",), emphasis=True),
        Derived("da_addback", "Add back: depreciation and amortisation",
                ((1, "role:da"),), requires=("role:da",)),
        Derived("ebitda", "EBITDA", ((1, "ebit"), (1, "da_addback")),
                requires=("role:da",), emphasis=True),
        Derived("pretax_income", "Pre-tax income",
                ((1, "ebit"), (1, "other_income_expense"))),
        Derived("tax_expense", "Income tax expense", ((1, "pretax_income"),),
                multiplier="tax_rate"),
        Derived("net_income", "Net income", ((1, "pretax_income"), (-1, "tax_expense")),
                emphasis=True),
    ),
    assumptions=(
        Assumption("tax_rate", "Effective tax rate", "pct"),
        Assumption("revenue_growth", "Revenue growth (forecast)", "pct", forecast_only=True),
        Assumption("cost_growth", "Cost growth (forecast)", "pct", forecast_only=True),
    ),
)

BALANCE_SHEET = ModelType(
    key="balance_sheet",
    title="Balance Sheet",
    sheet="Balance Sheet",
    sections=(
        Section("assets", "Assets", "Total assets", required=True),
        Section("liabilities", "Liabilities", "Total liabilities", required=True),
        Section("equity", "Equity", "Total equity", required=True),
    ),
    derived=(
        Derived("liabilities_and_equity", "Total liabilities and equity",
                ((1, "liabilities"), (1, "equity")), emphasis=True),
        Derived("balance_check", "Check: assets - liabilities - equity (must be 0)",
                ((1, "assets"), (-1, "liabilities"), (-1, "equity")), check=True),
    ),
    supports_forecast=False,
    note=("Balance sheet columns are as supplied. Forecasting a balance sheet needs working "
          "capital and financing drivers this model type does not ask for, so it presents "
          "the periods given and proves they balance rather than projecting them."),
)

CASH_FLOW = ModelType(
    key="cash_flow",
    title="Cash Flow Statement",
    sheet="Cash Flow",
    sections=(
        Section("operating", "Cash flow from operations", "Net cash from operations",
                required=True),
        Section("investing", "Cash flow from investing", "Net cash from investing"),
        Section("financing", "Cash flow from financing", "Net cash from financing"),
    ),
    derived=(
        Derived("beginning_cash", "Beginning cash", ((1, "ending_cash"),), kind="opening",
                opening_assumption="opening_cash"),
        Derived("net_change_in_cash", "Net change in cash",
                ((1, "operating"), (1, "investing"), (1, "financing")), emphasis=True),
        Derived("ending_cash", "Ending cash",
                ((1, "beginning_cash"), (1, "net_change_in_cash")), emphasis=True),
    ),
    assumptions=(
        Assumption("opening_cash", "Opening cash (first period)", "money"),
    ),
    supports_forecast=False,
)

DCF = ModelType(
    key="dcf",
    title="Discounted Cash Flow",
    sheet="DCF",
    sections=(
        Section("revenue", "Revenue", "Total revenue", required=True),
    ),
    forecast_sections=False,
    assumptions=(
        Assumption("revenue_growth", "Revenue growth", "pct"),
        Assumption("ebit_margin", "EBIT margin", "pct"),
        Assumption("tax_rate", "Effective tax rate", "pct"),
        Assumption("da_pct_revenue", "D&A as % of revenue", "pct"),
        Assumption("capex_pct_revenue", "Capex as % of revenue", "pct"),
        Assumption("nwc_pct_revenue", "Change in NWC as % of revenue", "pct"),
        Assumption("wacc", "WACC (discount rate)", "pct", optional=True),
        Assumption("risk_free_rate", "Risk-free rate", "pct", optional=True),
        Assumption("equity_risk_premium", "Equity risk premium", "pct", optional=True),
        Assumption("beta", "Beta", "num", optional=True),
        Assumption("cost_of_debt", "Cost of debt (pre-tax)", "pct", optional=True),
        Assumption("market_equity", "Market value of equity", "money", optional=True),
        Assumption("market_debt", "Market value of debt", "money", optional=True),
        Assumption("terminal_growth", "Terminal growth rate", "pct", optional=True),
        Assumption("exit_multiple", "Exit EV/EBITDA multiple", "x", optional=True),
        Assumption("net_debt", "Net debt", "money"),
        Assumption("shares_outstanding", "Shares outstanding", "num"),
    ),
    note=("The free-cash-flow bridge below is valuation method, not a chart of accounts: "
          "NOPAT + D&A - capex - change in NWC. Revenue lines are yours. Supply a WACC directly, "
          "or supply the CAPM components and the workbook derives it -- and then shows the "
          "derivation, so the most contested number in the model can be argued with."),
)

# All-or-nothing: a partial set would discount at a rate assembled from inputs and defaults.
WACC_COMPONENTS = ("risk_free_rate", "equity_risk_premium", "beta", "cost_of_debt",
                   "market_equity", "market_debt")

FORECAST_DRIVEN_BS_ROLES = ("cash", "retained_earnings", "debt", "ppe")


def balance_sheet_forecastable(spec: dict) -> bool:
    """Whether every balance-sheet row has a driver, so a forecast column can balance."""
    if not (spec.get("forecast_periods") or []):
        return False
    sections = spec.get("sections") or {}
    rows = [r for key in ("assets", "liabilities", "equity") for r in (sections.get(key) or [])]
    if not rows:
        return False
    return all(isinstance(r, dict) and r.get("role") in FORECAST_DRIVEN_BS_ROLES for r in rows)


def undriven_balance_sheet_rows(spec: dict) -> list[str]:
    """The balance-sheet rows blocking a forecast column, by the caller's own label."""
    sections = spec.get("sections") or {}
    return [str(r.get("label") or "?")
            for key in ("assets", "liabilities", "equity")
            for r in (sections.get(key) or [])
            if isinstance(r, dict) and r.get("role") not in FORECAST_DRIVEN_BS_ROLES]


THREE_STATEMENT = ModelType(
    key="three_statement",
    title="Three-Statement Model",
    sheet="Income Statement",
    composite=("income_statement", "cash_flow", "balance_sheet"),
    note=("Builds the three statements on linked sheets. Where a balance-sheet row declares "
          "role='cash' or role='retained_earnings', forecast columns are driven by formulas "
          "off the cash flow and income statements rather than by supplied figures."),
)
COMPS = ModelType(
    key="comps",
    title="Trading Comparables",
    sheet="Comps",
    supports_forecast=False,
    note=("Peer multiples -- EV/Revenue, EV/EBITDA, EV/EBIT, P/E, P/S, P/B -- against "
          "as-filed SEC figures and live market data. Every multiple is a live Excel formula, "
          "peer statistics run over the peer rows only (the target is excluded so it cannot "
          "pull its own benchmark), and the Sources sheet traces each figure to its filing. A "
          "metric a company does not report shows as n/m rather than a guessed number."),
)

DEBT_SCHEDULE = ModelType(
    key="debt_schedule",
    title="Debt Schedule",
    sheet="Debt Schedule",
    sections=(
        Section("cash_available", "Cash available for debt service",
                "Total cash available for debt service", required=True),
    ),
    assumptions=(
        Assumption("minimum_cash", "Minimum cash balance retained", "money"),
        Assumption("sweep_pct", "Share of excess cash swept", "pct"),
    ),
    supports_forecast=False,
    note=("Tranches repay in priority order: mandatory amortisation first, then a sweep of "
          "whatever excess cash remains, capped at the balance outstanding. Interest is charged "
          "on the opening balance -- charging it on the closing balance would be circular, and "
          "this way every cell is a formula over the period before it."),
)

RATIOS = ModelType(
    key="ratios",
    title="Ratio Analysis",
    sheet="Ratios",
    supports_forecast=False,
    note=("Profitability, liquidity, leverage and efficiency ratios as live formulas over as-filed "
          "figures. A ratio whose inputs the filing does not provide reads n/m -- banks report no "
          "cost of revenue and no classified balance sheet, so their margins and liquidity ratios "
          "are genuinely unavailable rather than zero."),
)

LBO = ModelType(
    key="lbo",
    title="Leveraged Buyout",
    sheet="LBO",
    sections=(
        Section("revenue", "Entry revenue", "Total entry revenue", required=True),
    ),
    forecast_sections=False,
    assumptions=(
        Assumption("entry_multiple", "Entry multiple (x EBITDA)", "x"),
        Assumption("exit_multiple", "Exit multiple (x EBITDA)", "x"),
        Assumption("ebitda_margin", "EBITDA margin", "pct"),
        Assumption("revenue_growth", "Revenue growth", "pct"),
        Assumption("da_pct_revenue", "D&A as % of revenue", "pct"),
        Assumption("capex_pct_revenue", "Capex as % of revenue", "pct"),
        Assumption("nwc_pct_revenue", "Change in NWC as % of revenue", "pct"),
        Assumption("tax_rate", "Effective tax rate", "pct"),
        Assumption("transaction_fee_pct", "Transaction fees (% of purchase price)", "pct"),
        Assumption("minimum_cash", "Minimum cash balance retained", "money"),
        Assumption("sweep_pct", "Share of excess cash swept", "pct"),
    ),
    note=("Sources and uses, an operating projection, the debt sweep, and the exit. Sponsor equity "
          "is the plug that balances uses against the debt raised, and returns are reported as MOIC "
          "and IRR over the equity cash flows. Interest is charged on opening balances, so the "
          "whole model is a chain of formulas rather than a circular solve."),
)

PRECEDENTS = ModelType(
    key="precedents",
    title="Precedent Transactions",
    sheet="Precedents",
    supports_forecast=False,
    note=("Multiples paid in past transactions, with the control premium where the pre-announcement "
          "price is known. THE DEALS ARE AS SUPPLIED -- the terminal cannot source transaction "
          "multiples from filings, so every row names where its figures came from. Statistics run "
          "over the deals given; a metric a deal does not disclose reads n/m."),
)
#kdkdkd
MERGER = ModelType(
    key="merger",
    title="Merger Model",
    sheet="Merger",
    supports_forecast=False,
    assumptions=(
        Assumption("offer_price", "Offer price per target share", "money"),
        Assumption("cash_pct", "Consideration funded with cash", "pct"),
        Assumption("stock_pct", "Consideration funded with stock", "pct"),
        Assumption("debt_pct", "Consideration funded with new debt", "pct"),
        Assumption("cost_of_debt", "Interest rate on new debt", "pct"),
        Assumption("interest_on_cash", "Interest foregone on cash used", "pct"),
        Assumption("tax_rate", "Effective tax rate", "pct"),
        Assumption("synergies", "Pre-tax annual synergies", "money", optional=True),
        Assumption("transaction_fee_pct", "Transaction fees (% of purchase price)", "pct",
                   optional=True),
        Assumption("asset_writeup", "Write-up of acquired tangible assets to fair value", "money",
                   optional=True),
        Assumption("intangibles", "Identified intangible assets recognised", "money",
                   optional=True),
        Assumption("intangible_life", "Useful life of the identified intangibles (years)", "num",
                   optional=True),
    ),
    note=("Pro-forma EPS against the acquirer standalone, so the answer is accretion or dilution "
          "rather than a bare number. Cash costs foregone interest, new debt costs interest, and "
          "stock costs shares -- the three are not interchangeable, and the sheet also solves for "
          "the synergies that would make the deal EPS-neutral. Give the target's book equity and "
          "the sheet also allocates the purchase price: write-ups, the deferred tax they create, "
          "and the goodwill that falls out -- and it charges the resulting intangible "
          "amortisation against pro-forma earnings, which omitting overstates accretion."),
)

SOTP = ModelType(
    key="sotp",
    title="Sum of the Parts",
    sheet="SOTP",
    supports_forecast=False,
    assumptions=(
        Assumption("net_debt", "Net debt", "money"),
        Assumption("shares_outstanding", "Shares outstanding", "num"),
        Assumption("conglomerate_discount", "Conglomerate discount", "pct", optional=True),
    ),
    note=("Each business valued on its own metric and multiple, then summed. SEGMENT FIGURES ARE AS "
          "SUPPLIED -- the terminal cannot reliably read segment financials out of filings, so each "
          "segment names where its figures came from. A negative corporate or overhead segment is "
          "ordinary and is carried through as a deduction rather than dropped."),
)

CREDIT_CAPACITY = ModelType(
    key="credit_capacity",
    title="Debt Capacity and Covenant Headroom",
    sheet="Credit",
    supports_forecast=False,
    assumptions=(
        Assumption("ebitda", "EBITDA", "money"),
        Assumption("ebit", "EBIT", "money"),
        Assumption("existing_debt", "Existing debt", "money"),
        Assumption("existing_interest", "Existing interest expense", "money"),
        Assumption("cash", "Cash", "money"),
        Assumption("marginal_rate", "Interest rate on incremental debt", "pct"),
        Assumption("max_leverage", "Covenant: maximum leverage (debt / EBITDA)", "x"),
        Assumption("min_coverage", "Covenant: minimum interest coverage", "x"),

        Assumption("leverage_on_net_debt",
                   "Leverage covenant tests net debt (1) or total debt (0)", "num",
                   optional=True),
        Assumption("max_cash_netting", "Cap on the cash that may be netted", "money",
                   optional=True),

        Assumption("coverage_on_ebitda",
                   "Coverage covenant tests EBITDA (1) or EBIT (0)", "num", optional=True),
    ),
    note=("Capacity under each covenant, and the binding one. Headroom is the TIGHTER of the tests "
          "-- room on leverage means nothing if coverage is already at its limit -- so the sheet "
          "computes both and takes the minimum rather than reporting whichever looks better. "
          "Both covenant DEFINITIONS are the caller's: net or total debt, EBIT or EBITDA "
          "coverage, and any cap on cash netting, because those come off the credit agreement "
          "and not off a convention."),
)

CASH_13WEEK = ModelType(
    key="cash_13week",
    title="13-Week Cash Flow",
    sheet="13-Week Cash",
    sections=(
        Section("receipts", "Receipts", "Total receipts", required=True),
        Section("disbursements", "Disbursements", "Total disbursements", deduction=True),
    ),
    supports_forecast=False,
    assumptions=(
        Assumption("opening_cash", "Opening cash", "money"),
        Assumption("minimum_cash", "Minimum cash to hold", "money", optional=True),
        Assumption("revolver_capacity", "Revolver capacity available", "money", optional=True),
    ),
    note=("Weekly receipts and disbursements rolling forward from an opening balance. The point of "
          "the model is the low point, not the total: a company can end the quarter comfortably and "
          "still be unable to make payroll in week nine, and the sheet flags the shortfall week by "
          "week against the minimum balance and any revolver left."),
)

VARIANCE = ModelType(
    key="variance",
    title="Budget Variance",
    sheet="Variance",
    supports_forecast=False,
    note=("Actual against budget, line by line, with the variance and its percentage as formulas. "
          "Cost lines are marked so a favourable variance reads correctly -- spending less than "
          "budget is good, and a model that called it negative would invert every cost line on the "
          "page."),
)

REAL_ESTATE = ModelType(
    key="real_estate",
    title="Real Estate Pro Forma",
    sheet="Real Estate",
    sections=(
        Section("gross_potential_rent", "Gross potential rent", "Total gross potential rent",
                required=True, growth="rent_growth"),
        Section("vacancy_credit_loss", "Vacancy and credit loss",
                "Total vacancy and credit loss", growth="rent_growth", deduction=True),
        Section("other_income", "Other income", "Total other income", growth="rent_growth"),
        Section("operating_expenses", "Operating expenses", "Total operating expenses",
                required=True, growth="expense_growth", deduction=True),
    ),
    derived=(
        Derived("egi", "Effective gross income",
                ((1, "gross_potential_rent"), (-1, "vacancy_credit_loss"), (1, "other_income"))),
        Derived("noi", "Net operating income", ((1, "egi"), (-1, "operating_expenses")),
                emphasis=True),
    ),
    assumptions=(
        Assumption("cap_rate", "Capitalisation rate", "pct"),
        Assumption("loan_amount", "Loan amount", "money", optional=True),
        Assumption("interest_rate", "Loan interest rate", "pct", optional=True),
        Assumption("amortization_years", "Loan amortisation, years", "num", optional=True),
    ),
    note=("NOI rolls up from the rent roll the caller supplies; property value is STRUCK off it "
          "at the capitalisation rate, never typed directly, so a value and the NOI it implies "
          "can never disagree. Debt service coverage and cash-on-cash appear only when a loan "
          "amount, rate and amortisation are all given -- a fixed-rate, level-payment mortgage, "
          "not the tranched cash-sweep facility the debt schedule and LBO use, because a single "
          "real-estate loan amortises on its own schedule with nothing to sweep into."),
)

FX_HEDGE = ModelType(
    key="fx_hedge",
    title="FX Hedge Analysis",
    sheet="FX Hedge",
    supports_forecast=False,
    assumptions=(
        Assumption("spot_rate", "Spot rate (domestic currency per unit of foreign currency)",
                   "num"),
    ),
    note=("Each exposure is valued twice: once as if entirely unhedged at the spot rate, once "
          "blended across whatever share was locked in at a forward rate -- so the hedge "
          "benefit or cost is the DIFFERENCE between two figures the caller supplied, never a "
          "number typed directly. A forward rate is required only for the hedged share of an "
          "exposure; an exposure with hedge_ratio 0 needs none. Receivables and payables carry "
          "opposite signs, so the total is the net FX exposure across the whole book, not a sum "
          "that treats money coming in the same as money going out."),
)

BOND_PRICING = ModelType(
    key="bond_pricing",
    title="Bond Pricing",
    sheet="Bond Pricing",
    supports_forecast=False,
    assumptions=(
        Assumption("face_value", "Face value", "money"),
        Assumption("coupon_rate", "Coupon rate (annual)", "pct"),
        Assumption("coupons_per_year", "Coupons per year", "num"),
        Assumption("years_to_maturity", "Years to maturity", "num"),
        Assumption("discount_rate", "Discount rate (yield to maturity, annual)", "pct"),
        Assumption("credit_spread", "Credit spread over the risk-free curve", "pct",
                   optional=True),
        Assumption("recovery_rate", "Assumed recovery rate in default", "pct", optional=True),
    ),
    note=("The coupon schedule is generated from the bond's own terms -- face value, coupon "
          "rate, coupons per year, years to maturity -- not supplied as line items, because "
          "there is nothing beyond those terms for a caller to hand the engine. Price is the PV "
          "of every coupon plus the final principal, discounted at the given yield; this engine "
          "prices FROM a yield, it does not solve FOR one, since reproducing Excel's YIELD() "
          "would need an iterative solve this engine deliberately does not support (CLAUDE.md "
          "rule 5). The credit-risk block is a reduced-form (hazard-rate) read on the credit "
          "spread, appearing only when a spread and a recovery assumption are both given."),
)

PORTFOLIO_VAR = ModelType(
    key="portfolio_var",
    title="Portfolio Value-at-Risk",
    sheet="Portfolio VaR",
    supports_forecast=False,
    assumptions=(
        Assumption("confidence_level", "Confidence level", "pct"),
        Assumption("time_horizon_days", "Time horizon (days)", "num"),
        Assumption("portfolio_volatility", "Portfolio volatility (annualised)", "pct",
                   optional=True),
    ),
    note=("Each position's VaR is value x volatility x the z-score for the confidence level "
          "(via NORMSINV, so no confidence level needs its own hardcoded z-score) x the "
          "square-root-of-time scaling from an annualised volatility to the given horizon. "
          "Summing positions gives the UNDIVERSIFIED total -- it assumes every position moves "
          "together, the one correlation assumption that needs no input from the caller, "
          "because it is not an assumption at all. A true diversified figure needs either a "
          "full correlation matrix (not asked for here -- N positions need N(N-1)/2 pairwise "
          "correlations, which does not scale) or the portfolio's own supplied volatility; "
          "given the second, the sheet also shows the DIVERSIFIED total and the benefit between "
          "the two. Without it, the sheet shows undiversified risk only, and says so."),
)

MODEL_TYPES: dict[str, ModelType] = {
    m.key: m for m in (INCOME_STATEMENT, BALANCE_SHEET, CASH_FLOW, DCF, THREE_STATEMENT, COMPS,
                       DEBT_SCHEDULE, RATIOS, LBO, PRECEDENTS, MERGER, SOTP,
                       CREDIT_CAPACITY, CASH_13WEEK, VARIANCE, REAL_ESTATE, FX_HEDGE,
                       BOND_PRICING, PORTFOLIO_VAR)
}

MAX_BOND_PERIODS = 60

MIN_SEGMENTS, MAX_SEGMENTS = 2, 12

MERGER_PARTY_FIELDS = ("name", "net_income", "shares", "price", "pretax_income", "book_equity")

MIN_PRECEDENTS, MAX_PRECEDENTS = 3, 15

RATIO_DRIVERS = (
    "revenue", "cogs", "grossProfit", "ebitda", "operatingIncome", "netIncome",
    "interestExpense", "taxExpense", "pretaxIncome",
    "assets", "currentAssets", "inventory", "receivables", "payables", "currentLiabilities",
    "equity", "totalDebt", "cash",
    "capex", "assetsPrior", "equityPrior", "totalDebtPrior", "cashPrior",
)

TRANCHE_FIELDS = ("label", "opening", "rate", "amortisation", "priority", "sweepable",
                  "commitment", "commitment_fee")


def get(model_type: str) -> ModelType | None:
    return MODEL_TYPES.get((model_type or "").strip().lower())


def section_keys(model: ModelType) -> tuple[str, ...]:
    if model.composite:
        keys: list[str] = []
        for part in model.composite:
            keys += [s.key for s in MODEL_TYPES[part].sections]
        return tuple(dict.fromkeys(keys))
    return tuple(s.key for s in model.sections)


def _parts(model: ModelType) -> tuple[ModelType, ...]:
    if model.composite:
        return tuple(MODEL_TYPES[p] for p in model.composite)
    return (model,)


def _values(rows) -> list[float]:
    out = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("values"), list):
            out += [v for v in row["values"] if isinstance(v, (int, float))
                    and not isinstance(v, bool)]
    return out


def orientation(rows) -> int:
    """+1 when a deduction section carries costs as positive magnitudes, -1 when negative."""
    nonzero = [v for v in _values(rows) if v]
    if nonzero and all(v < 0 for v in nonzero):
        return -1
    return 1


def orientations(model: ModelType, spec: dict) -> dict[str, int]:
    sections = spec.get("sections") or {}
    out: dict[str, int] = {}
    for part in _parts(model):
        for sec in part.sections:
            if sec.deduction:
                out[sec.key] = orientation(sections.get(sec.key) or [])
    return out


def _section_problems(sec: Section, rows: list) -> list[str]:
    """Two things a section can be wrong about that no per-row check catches."""
    problems = []
    values = _values(rows)

    if not sec.required and rows and values and not any(values):
        problems.append(
            f"section '{sec.key}' contains only zero figures -- omit the section entirely "
            f"rather than padding it with a placeholder row. Never invent a line item.")

    if sec.deduction:
        nonzero = [v for v in values if v]
        if nonzero and not (all(v > 0 for v in nonzero) or all(v < 0 for v in nonzero)):
            problems.append(
                f"a consistent sign convention in section '{sec.key}' -- it mixes positive "
                f"and negative figures. Ask the user whether costs there are positive "
                f"magnitudes or already negative, and send them all one way.")
    return problems

MIN_COMPS_PEERS, MAX_COMPS_PEERS = 3, 8

_COMPS_FIELDS = ("price", "shares", "eps", "revenue", "bookValue",
                 "mktCap", "cash", "debt", "operatingIncome", "da", "netIncome",
                 "fwdEps", "fwdRevenue", "fwdEpsAnalysts", "fwdRevenueAnalysts")

_COMPS_MIN_ONE_OF = ("price", "mktCap")


def _validate_company(row: dict, label: str) -> list[str]:
    """A ticker is required; every figure is optional but must be a number if supplied."""
    problems = []
    if not isinstance(row, dict) or not str(row.get("ticker", "")).strip():
        return [f"a ticker for {label}"]
    for f in _COMPS_FIELDS:
        v = row.get(f)
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool)):
            problems.append(f"'{f}' for {row.get('ticker')} must be a number if supplied")
    if not any(isinstance(row.get(f), (int, float)) and not isinstance(row.get(f), bool)
               for f in _COMPS_MIN_ONE_OF):
        problems.append(f"a price or market cap for {label} ({row.get('ticker')}) -- "
                        f"without one, no multiple can be computed for that row")
    return problems


def _validate_comps(spec: dict) -> tuple[ModelType, list[str]]:
    """Target plus a bounded peer set, each company once.

    The peer count is bounded because a comps table is a judgement, not a screen: two names is
    not a peer set and twenty is a sector index, and the median of either misleads.
    """
    model = MODEL_TYPES["comps"]
    problems: list[str] = []
    target = spec.get("target")
    peers = spec.get("peers")
    if not isinstance(target, dict):
        problems.append("target company figures (ticker, and whichever of price/market cap/"
                        "revenue/EBITDA drivers you have)")
    else:
        problems += _validate_company(target, "the target")
        if not isinstance(peers, list) or not (MIN_COMPS_PEERS <= len(peers) <= MAX_COMPS_PEERS):
            problems.append(f"between {MIN_COMPS_PEERS} and {MAX_COMPS_PEERS} peer companies")
        else:
            tickers = [target.get("ticker")]
            for p in peers:
                problems += _validate_company(p, "a peer")
                t = p.get("ticker") if isinstance(p, dict) else None
                if t and t in tickers:
                    problems.append(f"'{t}' appears twice (target and/or peers) -- "
                                    f"each company once")
                tickers.append(t)
    return model, problems


def _validate_variance(spec: dict) -> tuple[ModelType, list[str]]:
    """Each line needs a label, an actual and a budget, and may declare itself a cost."""
    model = MODEL_TYPES["variance"]
    problems: list[str] = []
    lines = spec.get("lines")
    if not isinstance(lines, list) or not lines:
        return model, ["lines (a list of {label, actual, budget, is_cost?})"]
    if len(lines) > config.MODELING_MAX_ROWS_PER_SECTION:
        problems.append(f"at most {config.MODELING_MAX_ROWS_PER_SECTION} lines "
                        f"(got {len(lines)})")
    for i, row in enumerate(lines):
        if not isinstance(row, dict) or not str(row.get("label") or "").strip():
            problems.append(f"a label for line {i}")
            continue
        for key in ("actual", "budget"):
            v = row.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                problems.append(f"'{key}' for '{row.get('label')}'")
    return model, problems


def _validate_sotp(spec: dict) -> tuple[ModelType, list[str]]:
    """Each segment needs a name, a metric value, a multiple, and a source."""
    model = MODEL_TYPES["sotp"]
    problems: list[str] = []
    segments = spec.get("segments")
    if not isinstance(segments, list) or not segments:
        return model, ["segments (a list of {name, metric, value, multiple, source})"]
    if not (MIN_SEGMENTS <= len(segments) <= MAX_SEGMENTS):
        problems.append(f"between {MIN_SEGMENTS} and {MAX_SEGMENTS} segments (got "
                        f"{len(segments)}) -- one part is not a sum of parts")
    seen: set[str] = set()
    for i, s in enumerate(segments):
        if not isinstance(s, dict):
            problems.append(f"segment {i} must be an object")
            continue
        name = str(s.get("name") or "").strip()
        if not name:
            problems.append(f"a name for segment {i}")
        elif name in seen:
            problems.append(f"'{name}' appears twice -- each segment once")
        else:
            seen.add(name)
        who = name or f"segment {i}"
        for key in ("value", "multiple"):
            v = s.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                problems.append(f"'{key}' for {who}")
        mult = s.get("multiple")
        if isinstance(mult, (int, float)) and not isinstance(mult, bool) and mult < 0:
            problems.append(f"a non-negative multiple for {who}")
        if not str(s.get("source") or "").strip():
            problems.append(
                f"a source for {who} -- where the segment figures came from (a 10-K segment "
                f"footnote, the user's own model, an analyst note). The terminal cannot read "
                f"segment financials out of filings reliably, so they must not be invented")

    assumptions = spec.get("assumptions") or {}
    disc = assumptions.get("conglomerate_discount")
    if isinstance(disc, (int, float)) and not isinstance(disc, bool) and not 0 <= disc < 1:
        problems.append(
            f"a conglomerate discount between 0 and 1 -- it is a fraction, so 25% is 0.25 "
            f"(got {disc}). At {disc} the sheet would take {disc:.0%} off the net asset value")

    for key, why in (("net_debt", "there is no bridge from segment value to equity"),
                     ("shares_outstanding", "there is no per-share figure")):
        if not isinstance(assumptions.get(key), (int, float)):
            problems.append(f"assumption '{key}' -- without it {why}")
    return model, problems


FX_DIRECTIONS = ("receivable", "payable")
MIN_FX_EXPOSURES, MAX_FX_EXPOSURES = 1, 20


def _validate_fx_hedge(spec: dict) -> tuple[ModelType, list[str]]:
    """Each exposure needs a currency, a direction, a notional, and -- only if hedged -- a
    forward rate. hedge_ratio defaults to 0."""
    model = MODEL_TYPES["fx_hedge"]
    problems: list[str] = []
    exposures = spec.get("exposures")
    if not isinstance(exposures, list) or not exposures:
        return model, ["exposures (a list of {label, currency, direction, notional, "
                       "hedge_ratio?, forward_rate?})"]
    if not (MIN_FX_EXPOSURES <= len(exposures) <= MAX_FX_EXPOSURES):
        problems.append(f"between {MIN_FX_EXPOSURES} and {MAX_FX_EXPOSURES} exposures "
                        f"(got {len(exposures)})")
    for i, e in enumerate(exposures):
        if not isinstance(e, dict):
            problems.append(f"exposure {i} must be an object")
            continue
        label = str(e.get("label") or "").strip()
        if not label:
            problems.append(f"a label for exposure {i}")
        who = label or f"exposure {i}"
        if not str(e.get("currency") or "").strip():
            problems.append(f"a currency for {who}")
        if e.get("direction") not in FX_DIRECTIONS:
            problems.append(f"direction for {who}: 'receivable' or 'payable' "
                            f"(got {e.get('direction')!r})")
        notional = e.get("notional")
        if not isinstance(notional, (int, float)) or isinstance(notional, bool):
            problems.append(f"'notional' for {who}")
        hedge_ratio = e.get("hedge_ratio", 0)
        if (not isinstance(hedge_ratio, (int, float)) or isinstance(hedge_ratio, bool)
                or not 0 <= hedge_ratio <= 1):
            problems.append(f"'hedge_ratio' for {who} between 0 and 1 -- it is a fraction, "
                            f"so 75% hedged is 0.75 (got {hedge_ratio!r})")
        elif hedge_ratio > 0 and not isinstance(e.get("forward_rate"), (int, float)):
            problems.append(f"'forward_rate' for {who} -- hedge_ratio is {hedge_ratio} but no "
                            f"rate was locked in to value the hedged share of it")

    assumptions = spec.get("assumptions") or {}
    if not isinstance(assumptions.get("spot_rate"), (int, float)):
        problems.append("assumption 'spot_rate' -- the current market rate, without which "
                        "nothing here can be valued in domestic currency")
    return model, problems


def _num_or_none(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _validate_bond_pricing(spec: dict) -> tuple[ModelType, list[str]]:
    """The bond's own terms, all required, plus an optional credit-spread pair."""
    model = MODEL_TYPES["bond_pricing"]
    problems: list[str] = []
    assumptions = spec.get("assumptions") or {}

    for key, label in (("face_value", "face value"), ("coupon_rate", "coupon rate"),
                       ("coupons_per_year", "coupons per year"),
                       ("years_to_maturity", "years to maturity"),
                       ("discount_rate", "discount rate (yield to maturity)")):
        if _num_or_none(assumptions.get(key)) is None:
            problems.append(f"assumption '{key}' ({label})")

    cpy = _num_or_none(assumptions.get("coupons_per_year"))
    years = _num_or_none(assumptions.get("years_to_maturity"))
    if cpy is not None and cpy <= 0:
        problems.append("'coupons_per_year' must be positive")
    if years is not None and years <= 0:
        problems.append("'years_to_maturity' must be positive")
    if cpy is not None and years is not None and cpy > 0 and years > 0:
        n = cpy * years
        if abs(n - round(n)) > 1e-6:
            problems.append(f"years_to_maturity x coupons_per_year must land on a whole "
                            f"number of coupon periods (got {n:g}) -- a fractional period has "
                            f"no coupon date to attach to")
        elif round(n) > MAX_BOND_PERIODS:
            problems.append(f"at most {MAX_BOND_PERIODS} coupon periods (got {round(n)})")

    spread_n = _num_or_none(assumptions.get("credit_spread"))
    recovery_n = _num_or_none(assumptions.get("recovery_rate"))
    if (spread_n is not None) != (recovery_n is not None):
        missing = "recovery_rate" if spread_n is not None else "credit_spread"
        problems.append(f"'{missing}' -- credit_spread and recovery_rate are given together or "
                        f"not at all, since the implied default probability needs both")
    if recovery_n is not None and not 0 <= recovery_n < 1:
        problems.append(f"'recovery_rate' between 0 and 1 -- it is a fraction, so 40% "
                        f"recovery is 0.4 (got {recovery_n!r})")
    return model, problems


MIN_VAR_POSITIONS, MAX_VAR_POSITIONS = 1, 30


def _validate_portfolio_var(spec: dict) -> tuple[ModelType, list[str]]:
    """Each position needs a value and a volatility. confidence_level is a probability strictly
    between 0 and 1 (0.95, not 95)."""
    model = MODEL_TYPES["portfolio_var"]
    problems: list[str] = []
    positions = spec.get("positions")
    if not isinstance(positions, list) or not positions:
        return model, ["positions (a list of {label, value, volatility})"]
    if not (MIN_VAR_POSITIONS <= len(positions) <= MAX_VAR_POSITIONS):
        problems.append(f"between {MIN_VAR_POSITIONS} and {MAX_VAR_POSITIONS} positions "
                        f"(got {len(positions)})")
    for i, p in enumerate(positions):
        if not isinstance(p, dict):
            problems.append(f"position {i} must be an object")
            continue
        label = str(p.get("label") or "").strip()
        if not label:
            problems.append(f"a label for position {i}")
        who = label or f"position {i}"
        if _num_or_none(p.get("value")) is None:
            problems.append(f"'value' for {who}")
        vol = _num_or_none(p.get("volatility"))
        if vol is None:
            problems.append(f"'volatility' for {who} (annualised, as a decimal -- 25% is 0.25)")
        elif vol < 0:
            problems.append(f"a non-negative 'volatility' for {who}")

    assumptions = spec.get("assumptions") or {}
    conf = _num_or_none(assumptions.get("confidence_level"))
    if conf is None:
        problems.append("assumption 'confidence_level'")
    elif not 0 < conf < 1:
        problems.append(f"'confidence_level' strictly between 0 and 1 -- it is a probability, "
                        f"so 95% is 0.95 (got {conf!r})")
    horizon = _num_or_none(assumptions.get("time_horizon_days"))
    if horizon is None:
        problems.append("assumption 'time_horizon_days'")
    elif horizon <= 0:
        problems.append("'time_horizon_days' must be positive")
    port_vol = assumptions.get("portfolio_volatility")
    if port_vol is not None and _num_or_none(port_vol) is None:
        problems.append("'portfolio_volatility' must be a number")
    elif isinstance(port_vol, (int, float)) and not isinstance(port_vol, bool) and port_vol < 0:
        problems.append("a non-negative 'portfolio_volatility'")
    return model, problems


def _validate_merger(spec: dict) -> tuple[ModelType, list[str]]:
    """Both parties' earnings and share counts, and a consideration mix that sums to 1."""
    model = MODEL_TYPES["merger"]
    problems: list[str] = []
    for side in ("acquirer", "target"):
        party = spec.get(side)
        if not isinstance(party, dict):
            problems.append(f"{side} (its name, net income, shares, price and pre-tax income)")
            continue
        if not str(party.get("name") or "").strip():
            problems.append(f"a name for the {side}")
        for key in ("net_income", "shares", "pretax_income"):
            v = party.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                problems.append(f"'{key}' for the {side} -- without it there is no EPS to compare")
        if not isinstance(party.get("shares"), (int, float)) or not party.get("shares"):
            continue
    acq = spec.get("acquirer")
    if isinstance(acq, dict) and not isinstance(acq.get("price"), (int, float)):
        problems.append("the acquirer's share price -- stock consideration is issued at it")

    assumptions = spec.get("assumptions") or {}
    mix = [assumptions.get(k) for k in ("cash_pct", "stock_pct", "debt_pct")]
    nums = [v for v in mix if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(nums) == len(mix):
        total = sum(nums)
        if abs(total - 1.0) > 1e-9:
            problems.append(
                f"a consideration mix that sums to 1 -- cash {mix[0]}, stock {mix[1]} and debt "
                f"{mix[2]} sum to {round(total, 6)}. A mix that does not add up funds part of the "
                f"purchase price and still produces an EPS figure, with nothing on the model to "
                f"say the deal was underfunded")
        for key, v in zip(("cash_pct", "stock_pct", "debt_pct"), nums):
            if v < 0:
                problems.append(f"'{key}' cannot be negative")
    return model, problems


def _validate_precedents(spec: dict) -> tuple[ModelType, list[str]]:
    """Each deal needs the two parties, an enterprise value, and a source."""
    model = MODEL_TYPES["precedents"]
    problems: list[str] = []
    deals = spec.get("transactions")
    if not isinstance(deals, list) or not deals:
        return model, ["transactions (a list of {acquirer, target, source, ev, revenue?, ebitda?, "
                       "ebit?, offer_price?, unaffected_price?})"]
    if not (MIN_PRECEDENTS <= len(deals) <= MAX_PRECEDENTS):
        problems.append(f"between {MIN_PRECEDENTS} and {MAX_PRECEDENTS} transactions "
                        f"(got {len(deals)}) -- fewer is not a data set, more stops being "
                        f"comparable")
    for i, d in enumerate(deals):
        if not isinstance(d, dict):
            problems.append(f"transaction {i} must be an object")
            continue
        who = f"{d.get('acquirer') or '?'} / {d.get('target') or f'transaction {i}'}"
        for key in ("acquirer", "target"):
            if not str(d.get(key) or "").strip():
                problems.append(f"the {key} for transaction {i}")
        if not str(d.get("source") or "").strip():
            problems.append(
                f"a source for {who} -- where the deal figures came from (a press release, a "
                f"merger proxy, a terminal the user has, or 'user-supplied'). The terminal cannot "
                f"source transaction multiples itself, so an unsourced deal must not be invented "
                f"to fill the table")
        for key in ("ev", "revenue", "ebitda", "ebit", "offer_price", "unaffected_price"):
            v = d.get(key)
            if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool)):
                problems.append(f"'{key}' for {who} must be a number if supplied")
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0:
                problems.append(f"'{key}' for {who} cannot be negative")
        if not isinstance(d.get("ev"), (int, float)) or isinstance(d.get("ev"), bool):
            problems.append(f"the enterprise value for {who} -- without it no multiple can be "
                            f"computed for that deal")
    return model, problems


def _validate_ratios(spec: dict) -> tuple[ModelType, list[str]]:
    """Periods, and at least one driver, with one value per period."""
    model = MODEL_TYPES["ratios"]
    problems: list[str] = []
    periods = spec.get("periods")
    if not isinstance(periods, list) or not periods:
        problems.append("periods (the column headings, e.g. ['FY2024','FY2025'])")
        periods = []
    drivers = spec.get("drivers")
    if not isinstance(drivers, dict) or not drivers:
        problems.append(f"drivers (an object of figure to one value per period; any of "
                        f"{', '.join(RATIO_DRIVERS)})")
        return model, problems
    unknown = [k for k in drivers if k not in RATIO_DRIVERS]
    if unknown:
        problems.append(f"unknown driver(s) {', '.join(sorted(unknown))} -- valid drivers are "
                        f"{', '.join(RATIO_DRIVERS)}")
    for key, vals in drivers.items():
        if key in unknown:
            continue
        if not isinstance(vals, list):
            problems.append(f"driver '{key}' must be a list with one value per period")
        elif periods and len(vals) != len(periods):
            problems.append(f"driver '{key}' has {len(vals)} values for {len(periods)} periods")
        elif any(v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool))
                 for v in vals):
            problems.append(f"driver '{key}' must hold numbers (or null where a filing is silent)")
    return model, problems


def _validate_composite_debt(spec: dict) -> list[str]:
    """What a three-statement model needs before a debt schedule can be linked into it."""
    problems: list[str] = []
    rows = (spec.get("sections") or {}).get("cash_available") or []
    if not rows:
        return ["section 'cash_available': cash available for debt service in each period, "
                "stated BEFORE interest -- the sweep deducts interest itself, so a figure "
                "already net of it would charge interest twice and understate every repayment"]

    want = len(spec.get("periods") or []) + len(spec.get("forecast_periods") or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        got = len(row.get("values") or [])
        if want and got != want:
            problems.append(
                f"'{row.get('label')}' in 'cash_available' has {got} figure(s) but the model "
                f"has {want} period(s) -- the debt schedule runs across every column, "
                f"forecast ones included, so it needs a figure for each")
    for key in ("minimum_cash", "sweep_pct"):
        v = (spec.get("assumptions") or {}).get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            problems.append(f"assumption '{key}' (the debt schedule needs it)")
    return problems


DEPRECIATION_METHODS = ("straight_line", "declining_balance")


def _validate_capex(spec: dict) -> list[str]:
    """The capex and depreciation block's inputs, all of which the caller supplies."""
    capex = spec.get("capex")
    if not isinstance(capex, dict):
        return ["capex (an object: {opening_ppe, additions, life, salvage, method})"]

    problems: list[str] = []
    for key, what in (("opening_ppe", "the PP&E balance the schedule opens with"),
                      ("life", "the useful life in periods"),
                      ("salvage", "the residual value at the end of that life -- state it "
                                  "even when it is zero, rather than letting the engine "
                                  "assume so")):
        v = capex.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            problems.append(f"capex.{key} -- {what}")
        elif v < 0:
            problems.append(f"capex.{key} cannot be negative")
    life = capex.get("life")
    if isinstance(life, (int, float)) and not isinstance(life, bool) and 0 < life < 1:
        problems.append("capex.life is in PERIODS, not a fraction -- a life below one period "
                        "would depreciate more than the asset in a single column")

    method = capex.get("method")
    if method is not None and method not in DEPRECIATION_METHODS:
        problems.append(f"capex.method must be one of {', '.join(DEPRECIATION_METHODS)}")

    want = len(spec.get("periods") or []) + len(spec.get("forecast_periods") or [])
    additions = capex.get("additions")
    if not isinstance(additions, list) or not additions:
        problems.append("capex.additions -- capital expenditure in each period, one figure per "
                        "column (use 0 for a period with none)")
    elif want and len(additions) != want:
        problems.append(f"capex.additions has {len(additions)} figure(s) but the model has "
                        f"{want} period(s) -- the schedule rolls PP&E across every column")
    elif not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in additions):
        problems.append("every figure in capex.additions must be a number")
    return problems


def _validate_tranches(spec: dict) -> list[str]:
    """Each tranche needs a label, an opening balance and a rate; the rest have defaults."""
    problems: list[str] = []
    tranches = spec.get("tranches")
    if not isinstance(tranches, list) or not tranches:
        return ["tranches (a list of {label, opening, rate, amortisation?, priority?})"]
    seen: set[str] = set()
    for i, t in enumerate(tranches):
        if not isinstance(t, dict):
            problems.append(f"tranche {i} must be an object with a label, opening and rate")
            continue
        label = str(t.get("label") or "").strip()
        if not label:
            problems.append(f"a label for tranche {i} -- the facility's own name")
        elif label in seen:
            problems.append(f"'{label}' appears twice -- each tranche once, with its own rate")
        else:
            seen.add(label)
        for key, what in (("opening", "the balance outstanding at the start"),
                         ("rate", "the interest rate as a decimal, so 7.5% is 0.075")):
            v = t.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                problems.append(f"'{key}' for tranche '{label or i}' -- {what}")
            elif v < 0:
                problems.append(f"'{key}' for tranche '{label or i}' cannot be negative")
        for key in ("amortisation", "rate", "commitment_fee"):
            v = t.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 1:
                problems.append(
                    f"'{key}' for tranche '{label or i}' looks like a percentage ({v}) -- "
                    f"send a fraction, so 7.5% is 0.075")
        commitment, opening = t.get("commitment"), t.get("opening")
        if isinstance(commitment, (int, float)) and not isinstance(commitment, bool):
            if commitment < 0:
                problems.append(f"'commitment' for tranche '{label or i}' cannot be negative")
            elif isinstance(opening, (int, float)) and opening > commitment:
                problems.append(
                    f"a commitment for '{label or i}' at least as large as its opening balance "
                    f"-- it opens drawn at {opening} against a commitment of {commitment}")
    sweep = (spec.get("assumptions") or {}).get("sweep_pct")
    if isinstance(sweep, (int, float)) and not isinstance(sweep, bool) and sweep > 1:
        problems.append(f"assumption 'sweep_pct' looks like a percentage ({sweep}) -- "
                        f"send a fraction, so 75% is 0.75")
    return problems


def assumption_keys(model: ModelType) -> tuple[str, ...]:
    """Every assumption key the model accepts, across its parts if it is a composite."""
    keys: list[str] = []
    for part in _parts(model):
        keys += [a.key for a in part.assumptions]
    return tuple(dict.fromkeys(keys))


def _validate_scenarios(model: ModelType, spec: dict) -> list[str]:
    """Optional base/upside/downside cases over the assumption block."""
    scenarios = spec.get("scenarios")
    if scenarios is None:
        return []
    if not isinstance(scenarios, dict):
        return ["scenarios must be a dict of case name -> {assumption: value}, e.g. "
                f"{{'upside': {{'revenue_growth': 0.12}}}} (got {type(scenarios).__name__})"]
    if not scenarios:
        return []

    known = assumption_keys(model)
    if not known:
        return [f"the '{model.key}' model has no assumption block, so there is nothing for a "
                f"scenario to vary -- drop 'scenarios'"]

    problems: list[str] = []
    if len(scenarios) > config.MODELING_MAX_SCENARIOS:
        problems.append(f"at most {config.MODELING_MAX_SCENARIOS} scenarios beside the base case "
                        f"(got {len(scenarios)})")
    supplied = spec.get("assumptions") or {}
    for name, overrides in scenarios.items():
        if not str(name).strip():
            problems.append("a name for every scenario, e.g. 'upside'")
            continue
        if str(name).strip().lower() == "base":
            problems.append("scenarios must not include a 'base' case -- the base IS the "
                            "'assumptions' block, and the cases are the overrides on it")
            continue
        if not isinstance(overrides, dict) or not overrides:
            problems.append(f"scenario '{name}' needs the assumptions it changes, e.g. "
                            f"{{'revenue_growth': 0.12}}")
            continue
        for key, val in overrides.items():
            if key not in known:
                problems.append(f"scenario '{name}' varies '{key}', which is not an assumption "
                                f"of the {model.key} model -- valid keys are: "
                                f"{', '.join(known)}")
            elif not isinstance(val, (int, float)) or isinstance(val, bool):
                problems.append(f"scenario '{name}' must give a number for '{key}', got {val!r}")
            elif supplied.get(key) is None:
                problems.append(f"a base-case value for '{key}' in 'assumptions' -- scenario "
                                f"'{name}' varies it, and a case can only override something "
                                f"the base case states")
    return problems


def validate(spec: dict) -> tuple[ModelType | None, list[str]]:
    """Check a spec against its model type. Returns (model, problems)."""
    model = get(spec.get("model_type", ""))
    if model is None:
        return None, [f"unknown model_type -- valid types are: {', '.join(MODEL_TYPES)}"]
    scenario_problems = _validate_scenarios(model, spec)
    for key, checker in (("comps", _validate_comps), ("ratios", _validate_ratios),
                         ("precedents", _validate_precedents), ("merger", _validate_merger),
                         ("sotp", _validate_sotp), ("variance", _validate_variance),
                         ("fx_hedge", _validate_fx_hedge),
                         ("bond_pricing", _validate_bond_pricing),
                         ("portfolio_var", _validate_portfolio_var)):
        if model.key == key:
            found, checker_problems = checker(spec)
            return found, scenario_problems + checker_problems

    tranche_problems = (_validate_tranches(spec)
                        if model.key in ("debt_schedule", "lbo") else [])

    if model.key == "three_statement" and (spec.get("tranches") or []):
        tranche_problems = list(tranche_problems) + _validate_tranches(spec)
        tranche_problems += _validate_composite_debt(spec)

    if model.key == "three_statement" and spec.get("capex") is not None:
        tranche_problems = list(tranche_problems) + _validate_capex(spec)

    problems: list[str] = scenario_problems + list(tranche_problems)
    periods = spec.get("periods") or []
    forecast = spec.get("forecast_periods") or []
    sections = spec.get("sections") or {}
    assumptions = spec.get("assumptions") or {}

    for name, val, want, example in (
        ("periods", periods, list, "['FY2024','FY2025']"),
        ("forecast_periods", forecast, list, "['FY2026','FY2027','FY2028'] -- a list of "
                                             "period labels, not a count of years"),
        ("sections", sections, dict, "{'revenue': [{'label': ..., 'values': [...]}]}"),
        ("assumptions", assumptions, dict, "{'wacc': 0.09}"),
    ):
        if not isinstance(val, want):
            problems.append(f"{name} must be a {want.__name__}, e.g. {example} "
                            f"(got {type(val).__name__} {val!r})")
    if problems:
        return model, problems

    if not periods and model.sections:
        problems.append("periods (the column headings for the figures you have, e.g. "
                        "['FY2023','FY2024'])")
    elif len(periods) > config.MODELING_MAX_PERIODS:
        problems.append(f"at most {config.MODELING_MAX_PERIODS} periods (got {len(periods)})")

    for part in _parts(model):
        for sec in part.sections:
            rows = sections.get(sec.key) or []
            if sec.required and not rows:
                problems.append(
                    f"section '{sec.key}' ({part.title} -> {sec.title}): the line items and "
                    f"their figures, using your own labels")
            for row in rows:
                if not isinstance(row, dict) or not str(row.get("label", "")).strip():
                    problems.append(f"a label for every row in section '{sec.key}'")
                    break
                vals = row.get("values")
                if not isinstance(vals, list) or len(vals) != len(periods):
                    problems.append(
                        f"'{row.get('label')}' in section '{sec.key}' needs one figure per "
                        f"period ({len(periods)} expected, got "
                        f"{len(vals) if isinstance(vals, list) else 0})")
                    break
                if any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in vals):
                    problems.append(f"numeric figures for '{row.get('label')}' in section "
                                    f"'{sec.key}' -- every value must be a number")
                    break
                role = row.get("role")
                if role is not None and role not in ROLES:
                    problems.append(f"role '{role}' is not one of {', '.join(ROLES)}")
                    break
                if role == "da" and not sec.deduction:
                    problems.append(
                        f"role 'da' on '{row.get('label')}' in section '{sec.key}': mark the "
                        f"depreciation and amortisation line inside a cost section, since the "
                        f"EBITDA row adds it back to EBIT and only a deducted line can be")
                    break
                if role == "interest" and sec.key == "revenue":
                    problems.append(
                        f"role 'interest' on '{row.get('label')}' in section 'revenue': the "
                        f"debt schedule drives this row as a charge against earnings, so put "
                        f"it in other_income_expense or a cost section, not in revenue")
                    break
                if role == "debt_repayment" and sec.key != "financing":
                    problems.append(
                        f"role 'debt_repayment' on '{row.get('label')}' in section "
                        f"'{sec.key}': repayment of debt is a financing cash flow, and the debt "
                        f"schedule drives that row from the total repaid")
                    break
            else:
                problems += _section_problems(sec, rows)

    for part in _parts(model):
        for a in part.assumptions:
            if a.optional:
                continue
            if a.forecast_only and not forecast:
                continue
            val = assumptions.get(a.key)
            if val is None:
                problems.append(f"assumption '{a.key}' ({a.label})")
            elif not isinstance(val, (int, float)) or isinstance(val, bool):
                problems.append(f"assumption '{a.key}' must be a number, got {val!r}")

    if model.key == "dcf":
        if not forecast:
            problems.append("forecast_periods (the years to project, e.g. "
                            "['FY2026','FY2027','FY2028','FY2029','FY2030'])")
        has_wacc = isinstance(assumptions.get("wacc"), (int, float))
        supplied = [k for k in WACC_COMPONENTS
                    if isinstance(assumptions.get(k), (int, float))
                    and not isinstance(assumptions.get(k), bool)]
        if not has_wacc and not supplied:
            problems.append("a discount rate: either assumption 'wacc' directly, or the "
                            f"components to build it ({', '.join(WACC_COMPONENTS)})")
        elif not has_wacc and len(supplied) < len(WACC_COMPONENTS):
            missing = [k for k in WACC_COMPONENTS if k not in supplied]
            problems.append("the rest of the cost-of-capital build -- "
                            f"{', '.join(missing)} (or supply 'wacc' directly instead). A partial "
                            "set would discount at a rate assembled from some inputs and some "
                            "guesses")
        has_gordon = isinstance(assumptions.get("terminal_growth"), (int, float))
        has_exit = isinstance(assumptions.get("exit_multiple"), (int, float))
        if not (has_gordon or has_exit):
            problems.append("a terminal value method: either assumption 'terminal_growth' "
                            "(Gordon growth) or 'exit_multiple' (EV/EBITDA), or both")
        cases = [("", assumptions)] + [
            (f" in scenario '{n}'", {**assumptions, **o})
            for n, o in (spec.get("scenarios") or {}).items() if isinstance(o, dict)]
        for where, case in cases:
            g = case.get("terminal_growth")
            w = case.get("wacc")
            if not isinstance(g, (int, float)) or isinstance(g, bool):
                continue
            if isinstance(w, (int, float)) and not isinstance(w, bool) and g >= w:
                problems.append(
                    f"a terminal growth rate below the discount rate{where} -- Gordon growth "
                    f"needs g < WACC and you gave g={g} against WACC={w}. Above it the perpetuity "
                    f"is undefined and the model would return a negative value per share. Either "
                    f"lower the growth rate, raise the discount rate, or use 'exit_multiple' "
                    f"instead")

    if model.key == "lbo":
        if not forecast:
            problems.append("forecast_periods (the holding period, e.g. "
                            "['FY2027','FY2028','FY2029','FY2030','FY2031'])")
        elif len(forecast) < 2:
            problems.append("at least two holding periods -- an IRR over a single year is just "
                            "the one-year return, and a sweep needs somewhere to deleverage into")

    if model.key == "real_estate":
        loan_keys = ("loan_amount", "interest_rate", "amortization_years")
        supplied = [k for k in loan_keys if isinstance(assumptions.get(k), (int, float))
                    and not isinstance(assumptions.get(k), bool)]
        if supplied and len(supplied) < len(loan_keys):
            missing = [k for k in loan_keys if k not in supplied]
            problems.append("the rest of the loan terms for debt service coverage -- "
                            f"{', '.join(missing)} (or omit all three and leave debt service "
                            "coverage off the sheet entirely)")

    if len(forecast) > config.MODELING_MAX_FORECAST_PERIODS:
        problems.append(f"at most {config.MODELING_MAX_FORECAST_PERIODS} forecast periods "
                        f"(got {len(forecast)})")

    return model, problems
