"""What each model type is made of -- and deliberately, what it is NOT made of.

This module declares the SHAPE of a model (which sections exist, how their subtotals roll
into each other, which assumptions the maths needs) and nothing about the LINE ITEMS inside
those sections. There is no chart of accounts here: no "R&D", no "PP&E", no "SG&A". Those
come from the caller's own data, keep the caller's own labels, and the engine lays out
whatever it is given.

What IS fixed is the accounting: a section's subtotal is always a SUM over exactly the rows
that section received, a balance sheet always carries an assets - liabilities - equity
check, net income is always pre-tax income less the tax line. Those relationships are
written as Excel formulas over the rows actually present, so they hold for any set of line
items rather than only for a canned one.

The other half of the contract: a spec carries INPUTS ONLY. There is no field anywhere in
which a caller can supply a subtotal, a margin, or any other derived figure -- every one of
those is a formula this engine writes. That is what makes it impossible for the model
driving the copilot to smuggle a computed-looking number into a cell.
"""

from dataclasses import dataclass, field

from server import config

# Accounting roles a row may claim. The LABEL stays the caller's ("Cash and cash
# equivalents", "Cash & ST investments", whatever the company calls it); the role is how the
# engine knows which relationship to enforce on it when linking statements together.
#
# A role the engine does not read is worse than no role at all: the caller sets it, nothing
# happens, and the spec implies a link that was never made. `net_income` was exactly that -- the
# three-statement linker reaches the income statement through the derived `net_income` ROW key,
# never through a role -- so it is gone.
#
# `debt`, `interest` and `debt_repayment` are the three the debt schedule links through when a
# three-statement spec carries tranches: the closing balance onto the balance sheet, the interest
# charge onto the P&L, and the repayment into cash-flow financing. One role would not do it --
# `debt` names a balance, and the other two name flows on different statements.
ROLES = ("cash", "retained_earnings", "debt", "da", "interest", "debt_repayment",
         "ppe", "capex")


@dataclass(frozen=True)
class Section:
    """A block of caller-supplied rows plus the subtotal formula that closes it."""
    key: str
    title: str
    subtotal: str
    required: bool = False
    growth: str | None = None   # assumption key driving this section's forecast columns
    # True when a relationship SUBTRACTS this section's subtotal. Such a section can arrive
    # in either sign convention -- an exported statement often carries costs as negatives --
    # so its orientation is read off the data and the formula's sign adjusted to match. See
    # orientation() and the note in builder._sum_formula.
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
    # False when the model has forecast columns but the caller's own rows do not extend
    # into them -- the DCF projects through its FCF bridge, so projecting the revenue lines
    # as well would state the same forecast twice.
    forecast_sections: bool = True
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
        # Two spellings of the same relationship. Only one materialises: which depends on
        # whether the caller's data split out a cost-of-revenue section at all.
        Derived("ebit", "Operating income (EBIT)",
                ((1, "gross_profit"), (-1, "operating_expenses")),
                requires=("gross_profit",), emphasis=True),
        Derived("ebit", "Operating income (EBIT)",
                ((1, "revenue"), (-1, "operating_expenses")),
                excludes=("gross_profit",), emphasis=True),
        # EBITDA as a reconciliation FROM EBIT, not as a subtotal above it. D&A is a line the
        # caller supplies inside a cost section and tags role='da', so it is already deducted by
        # the time EBIT is struck -- presenting EBITDA above EBIT would imply an operating-expense
        # block that excludes it, which is not the data we were given. Adding it back below,
        # exactly as a non-GAAP reconciliation does in a filing, states the arithmetic honestly.
        #
        # Both rows require role:da: with no D&A identified there is no EBITDA row at all, rather
        # than an "EBITDA" equal to EBIT. That distinction matters -- a reader who sees the label
        # believes D&A was accounted for.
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
        # Named apart from the derived 'beginning_cash' row on purpose: an assumption key
        # and a derived-row key must never collide, or a caller could address a computed row.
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
        # WACC is now optional, because it can be BUILT instead of asserted -- supply either this
        # or the CAPM components below. Kept as an override for the case where a house rate is
        # mandated and the derivation would be theatre.
        Assumption("wacc", "WACC (discount rate)", "pct", optional=True),
        # The build. Cost of equity from CAPM, cost of debt after tax, weighted by market values.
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

# Everything the cost-of-capital build needs. All or nothing: a partial set would leave the
# workbook quietly discounting at a rate assembled from some inputs and some defaults.
WACC_COMPONENTS = ("risk_free_rate", "equity_risk_premium", "beta", "cost_of_debt",
                   "market_equity", "market_debt")

# Balance-sheet roles the three-statement linker can actually project a forecast column from.
# `da`, `interest`, `debt_repayment` and `capex` are deliberately absent: they identify P&L and
# cash-flow lines, not balances. `debt` joined with the debt schedule, `ppe` with the capex one.
FORECAST_DRIVEN_BS_ROLES = ("cash", "retained_earnings", "debt", "ppe")


def balance_sheet_forecastable(spec: dict) -> bool:
    """Whether every balance-sheet row has a driver, so a forecast column can balance.

    A balance sheet forecasts here only through linked rows. A row with no driver gets no
    forecast value, its section subtotal sums to zero, and the `assets - liabilities - equity`
    check -- the one thing this model type exists to prove -- reads a large non-zero. That is
    what shipped: cash and retained earnings projected, every other row did not, and a
    one-forecast-period model showed assets 0, liabilities 0, equity 625 and a check of -625.

    So the column is projected only when it can be honest, and `omitted_blocks` reports the
    omission rather than leaving the reader to notice the missing columns. Partial projection
    is the one option not on the table: it is a balance sheet that does not balance, which is
    worse than one that stops at the periods it was given.
    """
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
# Trading comparables. Unlike the statements this is cross-sectional -- rows are companies,
# columns are multiples -- so it carries no sections/periods/assumptions and is laid out by its
# own builder (templates.build_comps) rather than write_statement. Its spec is assembled
# server-side from SEC facts + the fundamentals cache, never by the copilot, so the same "no
# invented figures" guarantee holds: the only literals are sourced actuals, and EV, EBITDA,
# every multiple, the peer statistics and the implied value are Excel formulas.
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

# A tranched debt schedule with a cash sweep. This is the mechanism an LBO's returns depend on
# and the one that gives three-statement interest its circularity, so it exists on its own before
# either consumer.
#
# Interest is charged on the OPENING balance, which is a modelling choice with teeth. Charging it
# on the closing balance is circular -- interest reduces cash, cash drives the sweep, the sweep
# sets the closing balance -- and Excel would need iterative calculation to settle it. Opening
# balance means period n references period n-1: a chain, not a cycle. It is also the convention a
# banker expects, and it is the only version this repo can actually verify, because the formula
# evaluator is a single-pass walk with no fixed point (see docs/MODELING.md).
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

# Ratio analysis. Like comps, the figures are assembled server-side from filings rather than typed
# by the copilot, and every ratio is a formula over them -- including the intermediate steps, so
# ROIC shows its effective tax rate and invested capital as rows rather than burying them in one
# expression nobody can check.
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

# Leveraged buyout. Returns come from three places -- debt paydown, EBITDA growth and any change
# in the exit multiple -- and the model has to show all three rather than a single IRR.
#
# The sponsor equity is a PLUG, not an input: total uses less the debt raised. Letting a caller type
# it would allow a sources-and-uses that does not balance, which is the one thing this block exists
# to prove.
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
    # Like the DCF: `periods` holds the entry year and `forecast_periods` the holding period, and
    # the caller's revenue rows do not extend into the projection because the model projects them.
    note=("Sources and uses, an operating projection, the debt sweep, and the exit. Sponsor equity "
          "is the plug that balances uses against the debt raised, and returns are reported as MOIC "
          "and IRR over the equity cash flows. Interest is charged on opening balances, so the "
          "whole model is a chain of formulas rather than a circular solve."),
)

# Precedent transactions -- what acquirers actually paid, rather than what the market quotes today.
#
# This is the one model type whose inputs the terminal CANNOT source. Deal multiples are not in SEC
# company facts: a transaction's enterprise value lives in a press release or a merger proxy, not in
# a tagged XBRL fact. So the figures come from the user or an upload, and that makes this the most
# fabrication-prone model in the engine -- a plausible list of deals with plausible multiples is
# exactly the shape of thing a language model will produce from memory if allowed to.
#
# Hence the source field, required on every row (see _validate_precedents) and printed in the
# workbook. It does not make a fabricated deal impossible, but it makes an unsourced one visible,
# and it puts the claim next to the number where a reader will see both.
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

# Merger model, whose output is accretion/dilution: does the deal raise or lower the acquirer's EPS?
#
# The consideration mix is the spine. Cash costs foregone interest, debt costs real interest, and
# stock costs shares -- three different ways to pay, each diluting a different thing, and the whole
# point of the model is that they are not interchangeable. The mix must sum to 1, and there is a
# check row on the sheet proving it: a mix summing to 0.9 would quietly fund only nine tenths of the
# purchase price and still produce a confident EPS number.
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
        # Purchase price allocation. Optional as a block: with no target book equity there is
        # nothing to allocate against, so no goodwill is claimed rather than a wrong one shown.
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

# Sum of the parts: value each business separately and add them up. The case for it is that a
# conglomerate's segments deserve different multiples -- a regulated utility and a merchant
# renewables arm are not the same asset and the market does not price them as one.
#
# Segment figures are SUPPLIED, not sourced, and that is a deliberate call rather than a gap left
# for later. The terminal's segment scraper reads a filing's R-file tables, and it is a great deal
# better than it was: report selection now picks the right table for 9 of 9 filers that publish
# one, and the parser keeps segment profit as well as revenue. The measurement that matters is
# still the coverage, and it is 3 of 10 large filers -- KO, PG and DIS usable, the other seven
# returning nothing.
#
# That is the good failure rather than the old one: the seven return NOTHING instead of table
# headers, eliminations rows and revenue categories dressed as businesses. A caller can trust that
# a row it receives is a real segment; it cannot trust that it will receive rows at all. Three in
# ten is not a foundation for a model whose entire output is per-segment value, so the segments
# still come from the user, each with the source they name.
#
# What the scraper IS good enough for is suggesting segments the user confirms, which is what
# model_copilot.get_segment_candidates does -- the pattern comps already uses for peers. A
# confirmed suggestion is still a user-supplied segment: `source` below stays required.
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

# Covenant headroom: how much more a company could borrow before it trips its own agreements.
#
# The answer is the TIGHTER of the tests, not an average of them, and not whichever the analyst
# happened to run. A company with room on leverage but none on coverage can borrow nothing, and a
# model that reported the leverage answer alone would be confidently wrong in the direction that
# gets people into trouble.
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
        # The two definitions the agreement actually specifies, rather than the two this model
        # used to assume. Both default to the conservative reading.
        #
        # Netting was unconditional, and many agreements test TOTAL debt -- applying unlimited
        # netting to a total-debt covenant overstates capacity by the entire cash balance, in the
        # permissive direction. Where netting IS permitted it is usually capped, so the cap is an
        # input too.
        Assumption("leverage_on_net_debt",
                   "Leverage covenant tests net debt (1) or total debt (0)", "num",
                   optional=True),
        Assumption("max_cash_netting", "Cap on the cash that may be netted", "money",
                   optional=True),
        # EBIT/interest was hardcoded. It is the conservative choice, but for a capital-intensive
        # borrower whose agreement says EBITDA/interest it understates capacity by roughly
        # D&A / min_coverage / marginal_rate -- on a 1,000 EBITDA / 700 EBIT company at 3.0x and
        # 7% that is more than the answer itself.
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

# A 13-week cash flow: the treasury view, where the question is whether cash runs out in week nine
# rather than whether the year is profitable.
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

# Actual against budget. The variance is the deliverable; the two columns beside it are context.
VARIANCE = ModelType(
    key="variance",
    title="Budget Variance",
    sheet="Variance",
    # No sections. Variance rows arrive as a top-level `lines` list -- each carries its own actual
    # and budget rather than one value per period -- exactly as sotp takes `segments` and precedents
    # takes `transactions`. Declaring a section here would be dead (validate() dispatches to
    # _validate_variance before the generic section path ever runs) and worse than dead: it tells a
    # reader to send sections.lines, which validation then rejects.
    supports_forecast=False,
    note=("Actual against budget, line by line, with the variance and its percentage as formulas. "
          "Cost lines are marked so a favourable variance reads correctly -- spending less than "
          "budget is good, and a model that called it negative would invert every cost line on the "
          "page."),
)

# A single income-producing property, priced off its own operations rather than a market comp.
# NOI rolls up exactly like an income statement's EBIT -- caller rows, engine subtotals -- and
# the sector-specific piece is what sits below it: a cap-rate valuation, and debt service
# coverage for a level-payment mortgage, which the tranched cash-sweep schedule elsewhere in
# this engine is the wrong shape for (a real estate loan amortises on a fixed schedule; there is
# no sweep and nothing to interact with a second facility).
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
        # All three or none -- see the all-or-nothing check in validate(). A loan amount with no
        # rate is not a partial mortgage, it is a debt-service row the reader cannot check.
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

# Treasury's FX hedging analysis. Cross-sectional like comps/sotp -- rows are exposures, not
# periods -- so it carries no sections/periods and is laid out by its own builder
# (templates.build_fx_hedge) rather than write_statement.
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

# Bond pricing off a coupon schedule the engine derives from the caller's own terms, plus an
# optional reduced-form default-probability read on the credit spread. Cross-sectional like
# fx_hedge/sotp in the sense that it carries no `sections`, but its "rows" are coupon PERIODS
# generated from years_to_maturity x coupons_per_year rather than caller-supplied line items --
# there is nothing here for the caller to hand the engine beyond the bond's own terms, so a
# period axis the caller had to type out themselves would be pure friction.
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
        # Together or not at all -- see the pairing check in validate(). A credit spread with no
        # recovery assumption is not a partial default-probability model, it is a hazard rate
        # nobody can reproduce.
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

# Risk management's parametric (variance-covariance) VaR. Cross-sectional like fx_hedge/sotp --
# rows are positions, not periods. Deliberately NOT historical-simulation or Monte Carlo VaR:
# the first needs raw return history this engine has nowhere to source, and the second needs a
# random draw, which cannot be a deterministic Excel formula that reproduces on every open.
PORTFOLIO_VAR = ModelType(
    key="portfolio_var",
    title="Portfolio Value-at-Risk",
    sheet="Portfolio VaR",
    supports_forecast=False,
    assumptions=(
        Assumption("confidence_level", "Confidence level", "pct"),
        Assumption("time_horizon_days", "Time horizon (days)", "num"),
        # Optional: without it the sheet shows only the UNDIVERSIFIED total (assumes perfect
        # correlation across positions, the one correlation assumption that needs no caller
        # input), clearly labelled as such rather than presented as a true portfolio figure.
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

# A sane ceiling on generated coupon periods -- the same order of magnitude as
# config.MODELING_MAX_FORECAST_PERIODS, since the schedule is displayed the same way a
# forecast is: one column per period.
MAX_BOND_PERIODS = 60

MIN_SEGMENTS, MAX_SEGMENTS = 2, 12

# The two parties' standalone figures. Both sides need earnings and a share count, or there is no
# EPS to compare.
MERGER_PARTY_FIELDS = ("name", "net_income", "shares", "price", "pretax_income", "book_equity")

# A precedent set is a judgement like a peer set: two deals is not a data set, and twenty stops
# being comparable to anything.
MIN_PRECEDENTS, MAX_PRECEDENTS = 3, 15

# Every figure a ratio row may draw on. Values arrive as one list per driver, aligned to `periods`.
RATIO_DRIVERS = (
    "revenue", "cogs", "grossProfit", "ebitda", "operatingIncome", "netIncome",
    "interestExpense", "taxExpense", "pretaxIncome",
    "assets", "currentAssets", "inventory", "receivables", "payables", "currentLiabilities",
    "equity", "totalDebt", "cash",
    "capex", "assetsPrior", "equityPrior", "totalDebtPrior", "cashPrior",
)

# What a tranche record may carry. `amortisation` is the fraction of the ORIGINAL principal repaid
# each period (a term loan's 1%/yr), not a fraction of the current balance.
#
# `commitment` turns a tranche into a REVOLVER. Without it the schedule could only ever repay: a
# facility entered with an opening of 0 stayed 0 forever, and one entered drawn amortised away and
# never redrew. That is a repayment table, not a debt schedule, and revolver availability is the
# first thing a credit committee looks for. `commitment_fee` is the undrawn fee, typically 37.5 to
# 50bps, which was not representable at all.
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
    """+1 when a deduction section carries costs as positive magnitudes, -1 when they are
    already negative. Read off the data rather than assumed, because both conventions turn
    up: analysts type costs positive, exported statements carry them negative, and getting
    it wrong turns `revenue - costs` into `revenue + costs`.

    Only ever consulted for sections flagged `deduction`, and only when the sign is
    unambiguous -- a mixed section is refused in validate() rather than guessed at.
    """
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

    # An OPTIONAL section padded with an all-zero placeholder row. A live run produced
    # exactly this: asked for an income statement with no other-income data, the model
    # invented an "Other income/expense" line of zeros to fill the section. It changes no
    # total, but it is a line item nobody supplied sitting in a model someone has to audit.
    #
    # Scoped to optional sections deliberately. In a REQUIRED section an all-zero figure is
    # ordinary data -- a company with no debt has a zero liabilities line, and refusing that
    # would reject a true balance sheet.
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

# Every per-company figure a comps row may carry. The first group is per-share/share-count
# data; the rest are absolute figures in the spec's units (USD millions), and the EV drivers
# are what let the table quote EV/EBITDA and EV/EBIT rather than equity multiples alone.
_COMPS_FIELDS = ("price", "shares", "eps", "revenue", "bookValue",
                 "mktCap", "cash", "debt", "operatingIncome", "da", "netIncome",
                 # Sell-side consensus for the current fiscal year, and how many analysts it is
                 # a consensus of. Optional like every other driver: no coverage means the
                 # forward multiples read n/m, which is the honest answer for a small cap.
                 "fwdEps", "fwdRevenue", "fwdEpsAnalysts", "fwdRevenueAnalysts")

# A row needs at least one of these to produce any multiple at all; without them it would sit
# in the table as a label with nothing but n/m beside it.
_COMPS_MIN_ONE_OF = ("price", "mktCap")


def _validate_company(row: dict, label: str) -> list[str]:
    """A ticker is required; every figure is optional but must be a number if supplied.

    Figures are optional on purpose -- a driver a company does not report renders as n/m in the
    workbook, which is the honest outcome. Banks, for instance, do not tag EBITDA's components
    cleanly, so their EV/EBITDA is n/m rather than a guess.
    """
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
    """Each line needs a label, an actual and a budget, and may declare itself a cost.

    `is_cost` is not decoration. For revenue, actual above budget is favourable; for a cost line it
    is the opposite. A single signed variance column with no sense of direction reports overspending
    as a positive result, which is precisely backwards on every expense row.
    """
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
    """Each segment needs a name, a metric value, a multiple, and a source.

    A negative value is allowed and not a mistake: a corporate or overhead segment with negative
    EBITDA is ordinary in a sum-of-the-parts, and refusing it would push the user into dropping the
    line entirely -- which would overstate the total by exactly the cost they were trying to show.
    A negative MULTIPLE is refused, because that is not a thing.
    """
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

    # `_validate_sotp` returns before the generic assumption loop, and that loop skips optionals
    # anyway -- so the discount had no gate at all. `conglomerate_discount: 25`, meaning 25%,
    # built cleanly and produced an equity value of roughly minus twenty-four times enterprise
    # value. It is a FRACTION, like every other pct assumption here.
    assumptions = spec.get("assumptions") or {}
    disc = assumptions.get("conglomerate_discount")
    if isinstance(disc, (int, float)) and not isinstance(disc, bool) and not 0 <= disc < 1:
        problems.append(
            f"a conglomerate discount between 0 and 1 -- it is a fraction, so 25% is 0.25 "
            f"(got {disc}). At {disc} the sheet would take {disc:.0%} off the net asset value")

    # Both are declared non-optional, but this validator short-circuits before the generic
    # required-assumption loop, so a spec without them used to build a workbook that simply
    # STOPPED at the segment total -- no equity value, no per-share figure, and nothing said so.
    for key, why in (("net_debt", "there is no bridge from segment value to equity"),
                     ("shares_outstanding", "there is no per-share figure")):
        if not isinstance(assumptions.get(key), (int, float)):
            problems.append(f"assumption '{key}' -- without it {why}")
    return model, problems


FX_DIRECTIONS = ("receivable", "payable")
MIN_FX_EXPOSURES, MAX_FX_EXPOSURES = 1, 20


def _validate_fx_hedge(spec: dict) -> tuple[ModelType, list[str]]:
    """Each exposure needs a currency, a direction, a notional, and -- only for the share that
    is actually hedged -- a forward rate. hedge_ratio defaults to 0 (fully unhedged), so an
    exposure the caller has decided not to hedge needs nothing beyond its own notional.
    """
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
    """The bond's own terms, all required, plus an optional credit-spread pair.

    years_to_maturity x coupons_per_year has to land on a whole number of coupon periods --
    fractional periods have no coupon date to attach to -- and the credit-risk pair
    (credit_spread, recovery_rate) is all-or-nothing, same reasoning as the DCF's
    WACC_COMPONENTS and the real-estate loan terms: one without the other is a hazard rate
    nobody can reproduce.
    """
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

    spread, recovery = assumptions.get("credit_spread"), assumptions.get("recovery_rate")
    has_spread, has_recovery = _num_or_none(spread) is not None, _num_or_none(recovery) is not None
    if has_spread != has_recovery:
        missing = "recovery_rate" if has_spread else "credit_spread"
        problems.append(f"'{missing}' -- credit_spread and recovery_rate are given together or "
                        f"not at all, since the implied default probability needs both")
    if has_recovery and not 0 <= recovery < 1:
        problems.append(f"'recovery_rate' between 0 and 1 -- it is a fraction, so 40% "
                        f"recovery is 0.4 (got {recovery!r})")
    return model, problems


MIN_VAR_POSITIONS, MAX_VAR_POSITIONS = 1, 30


def _validate_portfolio_var(spec: dict) -> tuple[ModelType, list[str]]:
    """Each position needs a value and a volatility. confidence_level is a probability strictly
    between 0 and 1 (0.95, not 95) -- NORMSINV(1) and NORMSINV(0) are undefined, and a caller who
    means "95%" but sends 95 would otherwise get a workbook whose z-score is silently NaN.
    """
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
    """Both parties' earnings and share counts, and a consideration mix that sums to 1.

    The mix check is the one worth being strict about. A mix summing to 0.9 funds nine tenths of the
    purchase price and still produces a confident EPS figure, with nothing on the face of the model
    to say the deal was underfunded. Refusing it is cheaper than a check row nobody reads.
    """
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
    # The acquirer's share price is what stock consideration is issued at; the target's is only
    # context. So it is required on one side and not the other.
    acq = spec.get("acquirer")
    if isinstance(acq, dict) and not isinstance(acq.get("price"), (int, float)):
        problems.append("the acquirer's share price -- stock consideration is issued at it")

    assumptions = spec.get("assumptions") or {}
    mix = [assumptions.get(k) for k in ("cash_pct", "stock_pct", "debt_pct")]
    # Filtering to a typed list and length-checking is equivalent to the `all(...)` this
    # replaces -- three in, three out means every one passed -- and unlike `all()` over a
    # generator it leaves something a checker can see is numeric. bool stays excluded on
    # purpose: it is a subclass of int, so True would otherwise sum as 1.0 and pass.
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
    """Each deal needs the two parties, an enterprise value, and -- non-negotiably -- a source.

    The source requirement is the whole point. Every other model type in this engine draws its
    figures from a filing or from the user's own statements, so an invented number has nowhere to
    hide. Transaction multiples have no such backstop: they are not in SEC company facts, and a
    model asked for "recent deals in the sector" can produce a confident, entirely fictional list.
    Requiring a source per row does not prevent that, but it forces the claim into the open, next to
    the figure, where a reader will see the two together.
    """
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
    """Periods, and at least one driver, with one value per period.

    Individual drivers are optional on purpose: which ones a filing provides varies by industry,
    and a ratio without its inputs is reported n/m rather than refused. What is NOT optional is
    that a driver supplied at all has a value for every period -- a short list would silently
    shift figures into the wrong column.
    """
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
    """What a three-statement model needs before a debt schedule can be linked into it.

    The load-bearing one is `cash_available`, and it is required rather than read off the cash
    flow statement on purpose. The sweep waterfall deducts interest ITSELF -- the LBO honours
    that by building CFADS as EBITDA + tax + capex + NWC with its own interest row excluded --
    so the figure handed to it has to be stated PRE-interest. This engine's cash flow is not an
    indirect-method reconciliation; `operating` is whatever rows the caller typed, and whether
    they are struck before or after interest is not knowable from the spec. Reading it anyway
    would charge interest twice, make every repayment too small, and leave a deleveraging
    profile that looks entirely reasonable on the page. So it is asked for, on the one basis
    the schedule can state in its own label.

    One figure per column, historical and forecast alike: the schedule spans the whole model,
    and a blank column would sweep against zero cash rather than skip.
    """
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


# The two depreciation methods the block offers, in selector order. The METHOD is a cell, not a
# branch taken in Python: a workbook whose method was decided here would ship a selector that
# does nothing, and the reader could not tell. See templates._write_capex_block.
DEPRECIATION_METHODS = ("straight_line", "declining_balance")


def _validate_capex(spec: dict) -> list[str]:
    """The capex and depreciation block's inputs, all of which the caller supplies.

    Nothing here has a default, and that is the point rather than an inconvenience. A salvage
    value of zero or a useful life of ten are perfectly ordinary assumptions and completely
    indefensible as *guesses* -- they set the depreciation charge, which sets EBIT, which sets
    tax. `tests/test_modeling_no_fabrication.py` allows exactly one literal in the whole engine
    and it is a column counter, so a defaulted life would fail that audit, correctly.
    """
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
    """Each tranche needs a label, an opening balance and a rate; the rest have defaults.

    Amortisation and the sweep share are checked as fractions rather than percentages, because
    `amortisation: 1` meaning "1%" would repay the entire facility in the first period -- a
    hundredfold error that produces a model which looks like it simply deleveraged fast.
    """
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
        # A revolver cannot open drawn beyond its own commitment, and a commitment below the
        # opening balance is a data error rather than a modelling choice.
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
    """Optional base/upside/downside cases over the assumption block.

    Checked strictly rather than filtered, because a scenario the builder silently drops is
    worse than one refused: the workbook would carry a case selector that visibly does nothing
    to the driver the caller meant to flex, and the reader has no way to tell it was ignored.
    """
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
                # The base cell is what every downstream formula reads; without a base value
                # there is no row to hang the CHOOSE on and the override would vanish.
                problems.append(f"a base-case value for '{key}' in 'assumptions' -- scenario "
                                f"'{name}' varies it, and a case can only override something "
                                f"the base case states")
    return problems


def validate(spec: dict) -> tuple[ModelType | None, list[str]]:
    """Check a spec against its model type. Returns (model, problems).

    Problems are phrased as things to ASK FOR, because that is what the copilot does with
    them -- a spec that is short of an assumption produces a question to the user, never a
    guessed value.
    """
    model = get(spec.get("model_type", ""))
    if model is None:
        return None, [f"unknown model_type -- valid types are: {', '.join(MODEL_TYPES)}"]
    # Ahead of the per-type branches below, all of which return early: a scenario block on a
    # model that never builds an assumption block would otherwise be accepted and ignored.
    scenario_problems = _validate_scenarios(model, spec)
    # Comps is cross-sectional and assembled server-side, so it skips the statement shape
    # checks below (periods, sections, assumptions) and validates its own peer-record shape.
    for key, checker in (("comps", _validate_comps), ("ratios", _validate_ratios),
                         ("precedents", _validate_precedents), ("merger", _validate_merger),
                         ("sotp", _validate_sotp), ("variance", _validate_variance),
                         ("fx_hedge", _validate_fx_hedge),
                         ("bond_pricing", _validate_bond_pricing),
                         ("portfolio_var", _validate_portfolio_var)):
        if model.key == key:
            # Named separately from the `problems` built further down. Nothing was shadowed --
            # this branch returns immediately -- but reusing the name meant the annotated
            # binding below counted as a redefinition of it.
            found, checker_problems = checker(spec)
            return found, scenario_problems + checker_problems

    # A debt schedule checks its tranches, then falls through: unlike comps it does use periods,
    # a section and assumptions, so the ordinary shape checks below still apply.
    tranche_problems = (_validate_tranches(spec)
                        if model.key in ("debt_schedule", "lbo") else [])

    # A three-statement model gains a debt schedule when, and only when, it is given tranches.
    # Opt-in rather than always-on: a company with no debt should not be made to describe one.
    if model.key == "three_statement" and (spec.get("tranches") or []):
        tranche_problems = list(tranche_problems) + _validate_tranches(spec)
        tranche_problems += _validate_composite_debt(spec)

    # Same opt-in shape as the debt block: present the driver, get the schedule. A model whose
    # caller gave no capex keeps whatever D&A row they wrote, rather than gaining a depreciation
    # charge nobody chose.
    if model.key == "three_statement" and spec.get("capex") is not None:
        tranche_problems = list(tranche_problems) + _validate_capex(spec)

    # Shape-check before anything reads these. A model writing the spec sends wrong-typed
    # fields regularly -- 'forecast_periods: 5' for "project 5 years" was the first thing a
    # live run produced -- and a TypeError deep in validation would surface as an opaque
    # build error instead of a correction the model can act on.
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

    # Periods are the column headings for section rows, so a model with no sections has nothing to
    # spread across columns and should not be made to invent a period label. Debt capacity is the
    # case: it is a point-in-time question -- how much more could be borrowed today -- not a series.
    if not periods and model.sections:
        problems.append("periods (the column headings for the figures you have, e.g. "
                        "['FY2023','FY2024'])")
    elif len(periods) > config.MODELING_MAX_PERIODS:
        problems.append(f"at most {config.MODELING_MAX_PERIODS} periods (got {len(periods)})")

    for part in _parts(model):
        # supports_forecast only governs whether a part's columns get PROJECTED. Its
        # required sections are required either way -- skipping them when forecast periods
        # happened to be supplied would let a three-statement model build a balance sheet
        # with no rows in it.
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
                # role='da' drives an add-back, so it only means anything on a line that was
                # deducted. Tagged on revenue it would add D&A to EBIT that was never taken out,
                # overstating EBITDA -- silently, and in the direction that flatters.
                if role == "da" and not sec.deduction:
                    problems.append(
                        f"role 'da' on '{row.get('label')}' in section '{sec.key}': mark the "
                        f"depreciation and amortisation line inside a cost section, since the "
                        f"EBITDA row adds it back to EBIT and only a deducted line can be")
                    break
                # Same reasoning as 'da', one statement over: the row is REPLACED by a link to
                # the schedule's total interest, so it has to sit where a charge against
                # earnings belongs. Deliberately NOT a `deduction` test -- interest most
                # naturally goes in 'Other income / (expense)', which is ADDED to EBIT with the
                # caller supplying a negative, and that is every bit as valid as a deducted cost
                # section. What is never valid is tagging it on revenue, where the link would
                # raise income by the interest bill.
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
        # A discount rate, one way or the other. Asking for both would be redundant; accepting
        # neither would silently discount at nothing.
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
        # Gordon growth requires g < WACC or the perpetuity is undefined. Unchecked, a spec with
        # g above the discount rate built happily and returned a NEGATIVE value per share -- a
        # nonsense valuation delivered with no warning. Only enforceable here when both are
        # literal inputs; on the derived-WACC path the sheet carries a check row instead.
        #
        # Every CASE is checked too, and this is the whole reason cases need checking: a downside
        # that cuts growth is harmless, but one that raises WACC while an upside raises g can
        # cross the boundary in a combination the base case never shows. The reader toggles to
        # case 3 and gets a negative valuation.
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
        # All or nothing, same reasoning as the DCF's WACC_COMPONENTS: a loan amount with no
        # rate is not a partial debt-service row, it is one the reader cannot check.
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
