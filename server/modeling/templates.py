"""One builder per model type. Each consumes the caller's own line items and writes only
relationships, so the labels in the finished workbook are the labels that were supplied.

The DCF is the one place with a fixed row list, and those rows are a valuation METHOD
(NOPAT + D&A - capex - change in NWC, discounted at WACC) rather than a chart of accounts.
Its revenue lines still come from the caller.
"""

import re
from typing import TypeGuard

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.styles import Alignment

from server.modeling import schema
from server.modeling.builder import (
    FIRST_DATA_COL, LABEL_COL, MONEY, Cases, Sheet, col, finish, write_statement,
)
from server.modeling.builder import (
    FMT, HEAD_FILL, HEAD_FONT, SECTION_FONT, SUB_FONT, TITLE_FONT, TOP_BORDER,
    HEAD_FILL_RGB, TOPBOT_BORDER, TOTAL_FONT, prepared_line,
)

# Two wordings, because the one-size version was wrong on half the models. A point-in-time sheet
# such as credit capacity has no historical columns at all, and a footnote referring to columns
# that are not on the page reads as a copy-paste, which is not what you want on the only line of
# the file that says what has and has not been checked.
DISCLAIMER = ("Figures in the historical columns are as supplied to the model builder. "
              "Every other cell is a live Excel formula -- change an assumption and the "
              "model recomputes. Nothing here has been valued, audited or verified.")
DISCLAIMER_NO_PERIODS = ("The assumptions above are as supplied to the model builder. Every "
                         "other cell is a live Excel formula -- change an assumption and the "
                         "model recomputes. Nothing here has been valued, audited or verified.")

# A finance file whose magnitudes are unlabelled is not usable: 1,000 could be thousands,
# millions or dollars, and the reader has no way to tell. Saying so on the face of the sheet is
# better than leaving the line out, which is what used to happen and read as though someone had
# simply not filled it in.
UNITS_UNSTATED = "Units: NOT STATED -- ask whoever supplied the figures before relying on them"

# Stated on the sheet, not just in the code: the colour convention is only an auditability layer
# if the reader knows it is there.
FONT_LEGEND = ("Font convention: blue = supplied input, black = formula, "
               "green = link from another sheet.")


def _new_sheet(wb, model, spec, title=None, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = (title or model.sheet)[:31]
    sheet = Sheet(ws, spec.get("periods") or [], spec.get("forecast_periods") or [])
    company = spec.get("company") or "Model"
    units = str(spec.get("units") or "").strip()
    sheet.title(f"{company} -- {model.title}",
                f"Units: {units}" if units else UNITS_UNSTATED)
    sheet.note(model.note)
    sheet.assumptions_block(model, spec.get("assumptions") or {},
                            spec.get("scenarios"))
    sheet.period_header()
    return sheet


def _units_row(ws, col_idx: int, spec: dict, known: str | None = None) -> None:
    """Write the units line under a hand-built title.

    Five templates write their own title rather than going through `_new_sheet`, and every one of
    them silently had no units line at all -- so a reader saw bare magnitudes on a comps table, a
    SOTP and a variance with nothing to say whether they were thousands or millions. `known` is
    for the sheets the ENGINE sources itself: comps and ratios reconcile everything to USD
    millions on the way in, so that is a fact about the file rather than something to ask about.
    """
    units = known or str(spec.get("units") or "").strip()
    ws.cell(2, col_idx, f"Units: {units}" if units else UNITS_UNSTATED).font = SUB_FONT
    # An undated model is not a document anyone can file. The hand-built headers skipped
    # Sheet.title, so they skipped this too.
    ws.cell(3, col_idx, prepared_line()).font = SUB_FONT


def _footer(sheet: Sheet) -> None:
    sheet.blank()
    text = DISCLAIMER if sheet.periods else DISCLAIMER_NO_PERIODS
    sheet.ws.cell(sheet.cursor, LABEL_COL, text).font = SUB_FONT
    sheet.cursor += 1
    sheet.ws.cell(sheet.cursor, LABEL_COL, FONT_LEGEND).font = SUB_FONT


def build_statement(model: schema.ModelType, spec: dict) -> Workbook:
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)
    _footer(sheet)
    finish(wb)
    return wb


# --- three-statement --------------------------------------------------------------------

def build_three_statement(model: schema.ModelType, spec: dict) -> Workbook:
    """Income statement, cash flow and balance sheet on linked sheets.

    The link is by ROLE, not by label: a balance-sheet row marked role='cash' takes its
    forecast value from the cash flow statement's ending cash, and role='retained_earnings'
    rolls forward with the income statement's net income. The caller still names those rows
    whatever its company names them.
    """
    wb = Workbook()
    parts = {k: schema.MODEL_TYPES[k] for k in model.composite}
    sheets: dict[str, Sheet] = {}

    is_model = parts["income_statement"]
    sheets["income_statement"] = _new_sheet(wb, is_model, spec, first=True)
    write_statement(sheets["income_statement"], is_model, spec)
    _footer(sheets["income_statement"])

    cf_model = parts["cash_flow"]
    sheets["cash_flow"] = _new_sheet(wb, cf_model, spec)
    write_statement(sheets["cash_flow"], cf_model, spec)
    _footer(sheets["cash_flow"])

    is_sheet, cf_sheet = sheets["income_statement"], sheets["cash_flow"]

    # The debt schedule, when the caller gave tranches. Built BEFORE the balance sheet so its
    # rows exist for the linker, and its interest and repayment are pushed back into the two
    # statements already written -- see _link_debt_into_statements.
    debt_sheet, debt = _debt_schedule_sheet(wb, spec)
    if debt_sheet:
        _link_debt_into_statements(is_sheet, cf_sheet, debt_sheet, debt, spec)

    all_periods = list(spec.get("periods") or []) + list(spec.get("forecast_periods") or [])
    capex_sheet, capex_rows = _write_capex_block(wb, spec, all_periods)
    if capex_sheet:
        _link_capex_into_statements(is_sheet, cf_sheet, capex_sheet, capex_rows, spec)

    bs_model = parts["balance_sheet"]
    bs = _new_sheet(wb, bs_model, spec)

    def linker(sheet: Sheet, role: str, c: int) -> str | None:
        if role == "cash":
            ref = cf_sheet.ref("ending_cash", c)
            return f"='{cf_sheet.ws.title}'!{ref}" if ref else None
        if role == "retained_earnings":
            ni = is_sheet.ref("net_income", c)
            prior = f"{col(c - 1)}{sheet.rows.get('role:retained_earnings', 0)}"
            if ni and sheet.rows.get("role:retained_earnings"):
                return f"={prior}+'{is_sheet.ws.title}'!{ni}"
        if role == "debt" and debt_sheet:
            # The closing balance the schedule actually arrived at, not a figure re-derived
            # here. Two derivations of one number is two things to keep in step.
            return f"='{debt_sheet.ws.title}'!{col(c)}{debt['closing']}"
        if role == "ppe" and capex_sheet:
            return f"='{capex_sheet.ws.title}'!{col(c)}{capex_rows['closing']}"
        return None

    # The balance sheet does not forecast on its own (schema.BALANCE_SHEET.supports_forecast
    # is False) but in this composite the linked rows do, so it is built forecast-aware.
    linked = schema.ModelType(
        key=bs_model.key, title=bs_model.title, sheet=bs_model.sheet,
        sections=bs_model.sections, derived=bs_model.derived,
        assumptions=bs_model.assumptions, supports_forecast=True, note=bs_model.note,
    )
    # ...but only the LINKED rows project. A row with no driver gets no forecast value, so a
    # subtotal over it sums the driven rows and silently zeroes the rest, and the
    # assets - liabilities - equity check -- the one thing this model type exists to prove --
    # reads a large non-zero. That shipped: assets 0, liabilities 0, equity 625, check -625.
    # The links themselves are right and stay; the totals stop at the last column that can
    # carry an honest one, and omitted_blocks tells the user why.
    totals_through = (None if schema.balance_sheet_forecastable(spec)
                      else bs.first_forecast_col - 1)
    write_statement(bs, linked, spec, linker=linker, totals_through=totals_through)

    _tie_out(bs, cf_sheet, totals_through=totals_through)
    if debt_sheet:
        _debt_tie_out(bs, debt_sheet, debt, totals_through=totals_through)
    _footer(bs)
    finish(wb)
    return wb


def _debt_schedule_sheet(wb, spec: dict):
    """A fourth sheet carrying the tranche schedule, or (None, None) when there are no tranches.

    Every column is a data column here, forecast included. The schedule runs the length of the
    model -- a tranche does not stop amortising because the column heading says 2027 -- and
    `cash_available` is required for each of them (schema._validate_composite_debt), so there is
    nothing to project and no forecast half to distinguish. Building the sheet against a spec
    whose periods are ALL the periods is what expresses that, and it keeps the column letters
    aligned with the other three sheets, which is what makes the cross-sheet links work.
    """
    if not (spec.get("tranches") or []):
        return None, None
    ds_model = schema.MODEL_TYPES["debt_schedule"]
    flat = dict(spec,
                periods=list(spec.get("periods") or []) + list(spec.get("forecast_periods") or []),
                forecast_periods=[])
    ds = _new_sheet(wb, ds_model, flat)
    write_statement(ds, ds_model, flat)
    # Same sheet, so no qualifier: cash_available was written above by write_statement, and
    # requiring it (rather than reading the cash flow's operating rows) is what guarantees it is
    # stated pre-interest. See schema._validate_composite_debt.
    rows = _write_debt_block(ds, flat, list(ds.data_cols()), ds.rows["cash_available"])
    _footer(ds)
    return ds, rows


_DEPRECIATION_NOTE = (
    "Depreciation is charged on the GROSS asset base -- opening PP&E plus everything added since "
    "-- not on the written-down balance, and every addition is depreciated over the same life "
    "from the period it arrives. Per-asset vintages would need a life for each addition, which "
    "this block does not ask for.")


def _write_capex_block(wb, spec: dict, periods: list[str]):
    """PP&E rolling forward, with the depreciation method switchable from a cell.

    Returns (sheet, rows) or (None, None) when the caller supplied no capex.

    **The method is a CHOOSE over both arms, not a branch taken here.** An Excel formula cannot
    take its function name from a cell, so the only way to make the selector real is to compute
    straight-line and declining-balance side by side and pick between them. Deciding it in Python
    and emitting one function would look identical on the page and ship a selector that does
    nothing -- the reader would change the cell and watch the model not move, which is exactly
    the class of silent wrongness this engine exists to avoid. Both arms are always evaluated
    and neither can divide by zero, so unlike the `n/m` guards this does not need `IF`.

    `DDB` needs to know which period of the asset's life it is in and `SLN` does not, hence the
    age counter -- one literal `1` seeded in the first column with `=prior+1` after it, the same
    construction the DCF's discount period uses and exempted the same way.
    """
    capex = spec.get("capex")
    if not isinstance(capex, dict):
        return None, None

    ws = wb.create_sheet()
    ws.title = "Capex Schedule"
    sheet = Sheet(ws, periods, [])
    sheet.title(f"{spec.get('company') or 'Model'} -- Capital Expenditure and Depreciation",
                f"Units: {spec.get('units')}" if spec.get("units") else UNITS_UNSTATED)
    sheet.note(_DEPRECIATION_NOTE)

    b = col(FIRST_DATA_COL)
    ws.cell(sheet.cursor, LABEL_COL, "ASSUMPTIONS").font = SECTION_FONT
    sheet.cursor += 1
    methods = schema.DEPRECIATION_METHODS
    legend = " ".join(f"{i + 1}={m.replace('_', ' ')}" for i, m in enumerate(methods))
    chosen = capex.get("method") or methods[0]
    r_method = _kv(sheet, f"Depreciation method ({legend})",
                   methods.index(chosen) + 1, fmt="0")
    r_life = _kv(sheet, "Useful life (periods)", capex["life"], fmt="0.0")
    r_salvage = _kv(sheet, "Salvage value", capex["salvage"])
    sheet.blank()
    sheet.period_header()

    r_open = sheet.label_row("Opening PP&E")
    r_add = sheet.label_row("Additions (capital expenditure)")
    r_gross = sheet.label_row("Gross asset base (cumulative cost)")
    r_age = sheet.label_row("Period of the asset's life")
    r_dep = sheet.label_row("Depreciation")
    r_close = sheet.label_row("Closing PP&E", TOTAL_FONT)

    life, salv = f"${b}${r_life}", f"${b}${r_salvage}"
    for i, c in enumerate(sheet.data_cols()):
        cl, prev = col(c), col(c - 1)
        _put(sheet, r_add, c, capex["additions"][i])
        if i == 0:
            _put(sheet, r_open, c, capex["opening_ppe"])
            _put(sheet, r_gross, c, f"={cl}{r_open}+{cl}{r_add}")
            # The one literal in the block, and it is an index rather than financial data --
            # the same exemption the DCF's discount period carries, allowed by label and value.
            _put(sheet, r_age, c, 1)
        else:
            _put(sheet, r_open, c, f"={prev}{r_close}")
            _put(sheet, r_gross, c, f"={prev}{r_gross}+{cl}{r_add}")
            _put(sheet, r_age, c, f"={prev}{r_age}+1")
        _put(sheet, r_dep, c,
             f"=CHOOSE(${b}${r_method},"
             f"SLN({cl}{r_gross},{salv},{life}),"
             f"DDB({cl}{r_gross},{salv},{life},{cl}{r_age}))")
        _put(sheet, r_close, c, f"={cl}{r_open}+{cl}{r_add}-{cl}{r_dep}")

    _footer(sheet)
    return sheet, {"opening": r_open, "additions": r_add, "depreciation": r_dep,
                   "closing": r_close}


def _link_capex_into_statements(is_sheet: Sheet, cf_sheet: Sheet, cx: Sheet, capex_rows: dict,
                                spec: dict) -> None:
    """Depreciation onto the P&L's D&A line, capital expenditure into investing.

    `role="da"` is already consumed -- `schema.INCOME_STATEMENT` reconciles EBITDA through it --
    so the P&L end needs no new role, only a link on the row the caller already tagged. The sign
    is derived the same way the debt links derive theirs, and it matters more here: the add-back
    reads the row's orientation, so a depreciation charge arriving with the wrong sign would put
    EBITDA out by twice the charge while every figure on the page still looked reasonable.
    """
    title = cx.ws.title
    for sheet, role, src in ((is_sheet, "role:da", capex_rows["depreciation"]),
                             (cf_sheet, "role:capex", capex_rows["additions"])):
        row = sheet.rows.get(role)
        if not row:
            continue
        sec = _section_of_role(spec, role.split(":", 1)[1])
        contribution = (-1 if (sec and sec.deduction) else 1)
        contribution *= sheet.orientations.get(role, 1)
        sign = "" if contribution < 0 else "-"
        for c in sheet.data_cols():
            _put(sheet, row, c, f"={sign}'{title}'!{col(c)}{src}")


def _link_debt_into_statements(is_sheet: Sheet, cf_sheet: Sheet, ds: Sheet, debt: dict,
                               spec: dict) -> None:
    """Point the P&L's interest line and the cash flow's repayment line at the schedule.

    Written as a pass afterwards rather than through `write_statement`'s linker, because the
    linker only reaches FORECAST columns -- it exists to leave supplied actuals alone. Here the
    schedule is authoritative for every column: it computed interest off the opening balance the
    caller gave it, and a historical column showing the caller's own interest beside a schedule
    that disagrees is the two-sources-for-one-figure problem the link exists to remove.

    The sign is DERIVED, never assumed, because the same magnitude has to arrive with opposite
    signs depending on where the caller put the row. The schedule reports interest and repayment
    as positive magnitudes; what each row must contain is whatever makes them REDUCE the thing
    they belong to. Work it out from how the section reaches its subtotal:

      contribution = (-1 if the section is deducted else +1) x the section's sign orientation

    so the cell wants `-magnitude / contribution`. Interest in a cost block supplied as positives
    is subtracted, so it goes in positive; the same line in 'Other income / (expense)', which is
    ADDED to EBIT, goes in negative; and in a cost block the caller supplied as negatives it
    goes in negative again. Financing is added into the change in cash, so a repayment is
    negative there. Assuming any one of those would have been right a third of the time.
    """
    title = ds.ws.title
    for sheet, role, src in ((is_sheet, "role:interest", debt["interest"]),
                             (cf_sheet, "role:debt_repayment", debt["swept"])):
        row = sheet.rows.get(role)
        if not row:
            continue
        sec = _section_of_role(spec, role.split(":", 1)[1])
        contribution = (-1 if (sec and sec.deduction) else 1)
        contribution *= sheet.orientations.get(role, 1)
        sign = "" if contribution < 0 else "-"
        for c in sheet.data_cols():
            _put(sheet, row, c, f"={sign}'{title}'!{col(c)}{src}")


def _section_of_role(spec: dict, role: str) -> schema.Section | None:
    """Which section the caller put a role-tagged row in. The sign depends on it."""
    sections = spec.get("sections") or {}
    for part in ("income_statement", "cash_flow", "balance_sheet"):
        for sec in schema.MODEL_TYPES[part].sections:
            for row in sections.get(sec.key) or []:
                if isinstance(row, dict) and row.get("role") == role:
                    return sec
    return None


def _debt_tie_out(bs: Sheet, ds: Sheet, debt: dict, *, totals_through: int | None = None) -> None:
    """The counterpart to the cash tie-out: balance-sheet debt against the schedule's close.

    The cash row has been proved against the cash flow since v1; debt was asserted and not
    shown. Bounded to the same columns as the balance sheet's own totals, for the reason
    recorded on _tie_out -- a check written where neither side has a value reads 0 and proves
    nothing.
    """
    debt_row = bs.rows.get("role:debt")
    if not debt_row:
        return
    bs.blank()
    r = bs.label_row("Check: balance-sheet debt - debt schedule closing debt (must be 0)")
    for c in bs.data_cols():
        if totals_through is not None and c > totals_through:
            continue
        cell = bs.ws.cell(r, c,
                          f"={col(c)}{debt_row}-'{ds.ws.title}'!{col(c)}{debt['closing']}")
        cell.number_format = MONEY


def _tie_out(bs: Sheet, cf: Sheet, *, totals_through: int | None = None) -> None:
    """A visible proof that the sheets agree, rather than an assertion that they do.

    Bounded to the same columns as the balance sheet's own totals. The cash flow does not
    project either, so in a forecast column this compared an empty cell against the cash
    flow's empty cell and read 0 -- a check that cannot fail, which proves nothing while
    reading exactly like a check that passed.
    """
    cash_row = bs.rows.get("role:cash")
    if not cash_row:
        return
    bs.blank()
    r = bs.label_row("Check: balance-sheet cash - cash-flow ending cash (must be 0)")
    for c in bs.data_cols():
        if totals_through is not None and c > totals_through:
            continue
        end = cf.ref("ending_cash", c)
        if end:
            cell = bs.ws.cell(r, c, f"={col(c)}{cash_row}-'{cf.ws.title}'!{end}")
            cell.number_format = MONEY


# --- DCF --------------------------------------------------------------------------------

_BRIDGE = [
    # "Projected revenue" rather than "Revenue": the caller's own revenue block above
    # already carries that label, and two rows with one name is unreadable in a model
    # someone has to audit.
    ("dcf_revenue", "Projected revenue", None),
    ("dcf_ebit", "EBIT", "ebit_margin"),
    ("dcf_nopat", "NOPAT (EBIT x (1 - tax rate))", None),
    ("dcf_da", "Plus: D&A", "da_pct_revenue"),
    ("dcf_capex", "Less: capital expenditure", "capex_pct_revenue"),
    ("dcf_nwc", "Less: increase in net working capital", "nwc_pct_revenue"),
    ("dcf_fcf", "Unlevered free cash flow", None),
]


def _cost_of_capital(sheet: Sheet, spec: dict) -> str | None:
    """Derive WACC from its components, and return the cell to discount at.

    Returns None when the caller supplied a WACC directly, in which case the assumption cell is
    used as before.

    The point of writing this out rather than taking a number: WACC is the most contested input in
    a DCF and the one most often asserted. A reader who can see the risk-free rate, the beta and
    the weights can disagree with a specific step instead of the answer.
    """
    assumptions = spec.get("assumptions") or {}
    if isinstance(assumptions.get("wacc"), (int, float)):
        return None
    if not all(isinstance(assumptions.get(k), (int, float)) for k in schema.WACC_COMPONENTS):
        return None

    a = sheet.assumption
    b = col(FIRST_DATA_COL)
    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, "COST OF CAPITAL").font = SECTION_FONT
    sheet.cursor += 1
    r_coe = _kv(sheet, "Cost of equity (CAPM: risk-free + beta x equity risk premium)",
                f"={a('risk_free_rate')}+{a('beta')}*{a('equity_risk_premium')}",
                fmt=FMT["pct"])
    r_codat = _kv(sheet, "After-tax cost of debt (cost of debt x (1 - tax rate))",
                  f"={a('cost_of_debt')}*(1-{a('tax_rate')})", fmt=FMT["pct"])
    r_cap = _kv(sheet, "Total capital (equity + debt at market value)",
                f"={a('market_equity')}+{a('market_debt')}")
    r_we = _kv(sheet, "  equity weight", f"={a('market_equity')}/{b}{r_cap}", fmt=FMT["pct"])
    r_wd = _kv(sheet, "  debt weight", f"={a('market_debt')}/{b}{r_cap}", fmt=FMT["pct"])
    r_wacc = _kv(sheet, "WACC (weighted average cost of capital)",
                 f"={b}{r_we}*{b}{r_coe}+{b}{r_wd}*{b}{r_codat}", bold=True, fmt=FMT["pct"])
    # A visible proof that the weights are a partition, not two numbers that happen to look right.
    _kv(sheet, "Check: weights sum to 1 (must be 0)", f"={b}{r_we}+{b}{r_wd}-1")
    return f"${b}${r_wacc}"


def build_dcf(model: schema.ModelType, spec: dict) -> Workbook:
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)

    forecast = sheet.forecast
    fc0 = sheet.first_forecast_col
    fcn = fc0 + len(forecast) - 1
    rev_total = sheet.rows["revenue"]
    a = sheet.assumption
    # Everything downstream discounts at this, whether it was supplied or derived, so the two paths
    # cannot drift apart -- including the sensitivity grid, which perturbs it.
    wacc = _cost_of_capital(sheet, spec) or a("wacc")

    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, "FREE CASH FLOW BUILD").font = SECTION_FONT
    sheet.cursor += 1

    rows: dict[str, int] = {}
    for key, label, _ in _BRIDGE:
        rows[key] = sheet.label_row(label, TOTAL_FONT if key == "dcf_fcf" else None)

    for i in range(len(forecast)):
        c = fc0 + i
        cl = col(c)
        prev = col(c - 1)
        put = lambda key, f: _put(sheet, rows[key], c, f)  # noqa: E731

        # Year one grows off the last actual total revenue; later years off the year before.
        base = f"{prev}{rev_total}" if i == 0 else f"{prev}{rows['dcf_revenue']}"
        put("dcf_revenue", f"={base}*(1+{a('revenue_growth')})")
        put("dcf_ebit", f"={cl}{rows['dcf_revenue']}*{a('ebit_margin')}")
        put("dcf_nopat", f"={cl}{rows['dcf_ebit']}*(1-{a('tax_rate')})")
        put("dcf_da", f"={cl}{rows['dcf_revenue']}*{a('da_pct_revenue')}")
        put("dcf_capex", f"=-{cl}{rows['dcf_revenue']}*{a('capex_pct_revenue')}")
        put("dcf_nwc", f"=-({cl}{rows['dcf_revenue']}-{base})*{a('nwc_pct_revenue')}")
        put("dcf_fcf", f"={cl}{rows['dcf_nopat']}+{cl}{rows['dcf_da']}"
                       f"+{cl}{rows['dcf_capex']}+{cl}{rows['dcf_nwc']}")

    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, "DISCOUNTING").font = SECTION_FONT
    sheet.cursor += 1
    # Cash flows arrive THROUGH the year, not on 31 December. Discounting them all at a full year
    # understated the explicit period by (1+WACC)^0.5 - 1 -- about 4.4% at a 9% WACC, 5.4% at 11%
    # -- in the same direction every time. A client running the same model in their own sheet gets
    # 4-5% more and concludes the analyst does not know the convention.
    #
    # Mid-year is the default because it is the convention; year-end is available for a caller
    # whose cash flows genuinely arrive at the period end, and either way the sheet says which.
    mid_year = (spec.get("assumptions") or {}).get("mid_year_convention")
    mid_year = True if mid_year is None else bool(mid_year)
    offset = "-0.5" if mid_year else ""
    r_year = sheet.label_row("Discount period (years)")
    r_disc = sheet.label_row("Discounting convention")
    r_df = sheet.label_row("Discount factor")
    r_pv = sheet.label_row("PV of free cash flow")
    sheet.ws.cell(r_disc, FIRST_DATA_COL,
                  "mid-year" if mid_year else "year-end").font = SUB_FONT
    for i in range(len(forecast)):
        c = fc0 + i
        cl = col(c)
        # A counter, not a driver -- but written as a formula after the first column so the row
        # extends itself if someone adds a year, and so the one remaining literal on the sheet is
        # a single 1 rather than a hand-typed sequence a reader has to check.
        year = 1 if i == 0 else f"={col(c - 1)}{r_year}+1"
        sheet.ws.cell(r_year, c, year).number_format = "0"
        _put(sheet, r_df, c, f"=1/(1+{wacc})^({cl}{r_year}{offset})", "0.0000")
        _put(sheet, r_pv, c, f"={cl}{rows['dcf_fcf']}*{cl}{r_df}")

    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, "VALUATION").font = SECTION_FONT
    sheet.cursor += 1

    assumptions = spec.get("assumptions") or {}
    has_gordon = isinstance(assumptions.get("terminal_growth"), (int, float))
    has_exit = isinstance(assumptions.get("exit_multiple"), (int, float))
    v = FIRST_DATA_COL
    vc = col(v)

    r_pv_sum = _kv(sheet, "Sum of PV of forecast FCF",
                   f"=SUM({col(fc0)}{r_pv}:{col(fcn)}{r_pv})")
    r_tv = None
    r_tv_exit = None
    r_norm = None
    if has_gordon:
        # NORMALISE THE TERMINAL YEAR before capitalising it. Year N's working-capital investment
        # is sized to the FORECAST growth rate, so feeding that cash flow straight into a
        # perpetuity growing at a different rate carries the forecast's drag forever. On a model
        # growing 8% and a perpetuity at 2.5% that understates the terminal value materially, and
        # nothing on the sheet showed why.
        last = col(fcn)
        # The replacement drag is measured the same way the forecast measures it -- as the
        # increment on the PRIOR year's revenue -- so g/(1+g), not g. Written the other way the
        # adjustment stays non-zero even when the forecast and perpetuity growth rates are
        # identical, which is the tell that the base is off by a year.
        r_norm = _kv(
            sheet, "Normalised terminal FCF (working capital at the perpetuity growth rate)",
            f"={last}{rows['dcf_fcf']}-{last}{rows['dcf_nwc']}"
            f"-{last}{rows['dcf_revenue']}*({a('terminal_growth')}/(1+{a('terminal_growth')}))"
            f"*{a('nwc_pct_revenue')}")
        r_tv = _kv(sheet, "Terminal value (Gordon growth)",
                   f"={vc}{r_norm}*(1+{a('terminal_growth')})"
                   f"/({wacc}-{a('terminal_growth')})")
        # In a steady state a business reinvests to hold its asset base, so capex converges on
        # D&A. A terminal year with capex well above D&A is assuming the company under-earns its
        # depreciation forever while still growing -- internally impossible, and invisible until
        # the ratio is on the page.
        _kv(sheet, "Check: terminal capex / D&A (steady state is near 1.0x)",
            _guarded(f"-{last}{rows['dcf_capex']}/{last}{rows['dcf_da']}",
                     f"{last}{rows['dcf_da']}"), fmt=FMT["x"])
    if has_exit:
        r_tv_exit = _kv(sheet, "Terminal value (exit multiple x terminal EBITDA)",
                        f"=({col(fcn)}{rows['dcf_ebit']}+{col(fcn)}{rows['dcf_da']})"
                        f"*{a('exit_multiple')}")
    # When both methods are supplied the Gordon value drives the bridge and the exit
    # multiple sits beside it as a cross-check, rather than the two being averaged into a
    # number neither method produced.
    tv_row = r_tv if r_tv else r_tv_exit
    _ = tv_row
    r_pv_tv = _kv(sheet, "PV of terminal value", f"={vc}{tv_row}*{col(fcn)}{r_df}")
    r_ev = _kv(sheet, "Enterprise value", f"={vc}{r_pv_sum}+{vc}{r_pv_tv}", bold=True)

    # The cheapest credibility line in the whole file, and it was missing. A DCF where the
    # terminal value is 85% of enterprise value is not really a DCF -- it is a terminal-multiple
    # assumption with five years of decoration in front of it, and the reader is entitled to know
    # which they are looking at before they argue about the growth rate.
    _kv(sheet, "Terminal value as % of enterprise value",
        f"={vc}{r_pv_tv}/{vc}{r_ev}", fmt=FMT["pct"])

    r_eq = _kv(sheet, "Less: net debt -> equity value",
               f"={vc}{r_ev}-{a('net_debt')}", bold=True)
    # Row number unused, but _kv writes the row -- this is the per-share line, not a lookup.
    _kv(sheet, "Implied value per share",
        f"={vc}{r_eq}/{a('shares_outstanding')}", bold=True, fmt="#,##0.00")

    # Each method expressed in the other's units. A reviewer's first question about a Gordon TV is
    # "what exit multiple does that imply?", and about an exit multiple "what perpetuity growth is
    # baked in?". Both cells already existed adjacent and were never divided.
    sheet.blank()
    if has_gordon:
        terminal_ebitda = f"({col(fcn)}{rows['dcf_ebit']}+{col(fcn)}{rows['dcf_da']})"
        _kv(sheet, "Cross-check: exit multiple implied by the Gordon terminal value",
            _guarded(f"{vc}{r_tv}/{terminal_ebitda}", terminal_ebitda), fmt=FMT["x"])
    if has_exit:
        # Invert the Gordon formula for g:  TV = FCF*(1+g)/(w-g)  ->  g = (TV*w - FCF)/(TV + FCF).
        # Against the NORMALISED cash flow where there is one, so the implied growth is comparable
        # to the growth the Gordon route actually uses.
        last_fcf_ref = f"{vc}{r_norm}" if r_norm else f"{col(fcn)}{rows['dcf_fcf']}"
        _kv(sheet, "Cross-check: perpetuity growth implied by the exit multiple",
            _guarded(f"({vc}{r_tv_exit}*{wacc}-{last_fcf_ref})/({vc}{r_tv_exit}+{last_fcf_ref})",
                     f"{vc}{r_tv_exit}+{last_fcf_ref}"),
            fmt=FMT["pct"])

    # The Gordon perpetuity is undefined at g >= WACC. Validation refuses that when both are
    # literal inputs, but WACC may be DERIVED from CAPM components, in which case validation
    # cannot see it -- so the sheet says so itself.
    if has_gordon:
        _kv(sheet, "Check: WACC less terminal growth (must be above 0)",
            f"={wacc}-{a('terminal_growth')}", fmt=FMT["pct"])

    # The grid always perturbs the method that DRIVES the bridge, so its centre cell equals the
    # model's own answer. When both methods are supplied Gordon drives and the exit multiple is a
    # cross-check, so growth is the axis; when only the exit multiple was given it drives, and the
    # multiple is. An exit-multiple DCF used to get no sensitivity at all -- correct, in that a
    # Gordon grid would have contradicted the bridge above it, but it left the reader with a
    # single point estimate for the assumption most open to argument.
    # The grid must capitalise the SAME normalised terminal cash flow the bridge does, or its
    # centre cell stops equalling the model above it.
    last_fcf = f"${vc}${r_norm}" if r_norm else f"${col(fcn)}${rows['dcf_fcf']}"
    if has_gordon:
        _sensitivity(sheet, rows["dcf_fcf"], r_year, fc0, fcn, a, wacc,
                     axis_label="terminal growth", axis_base=a("terminal_growth"),
                     axis_steps=_GROWTH_STEPS, axis_fmt=FMT["pct"],
                     tv_expr=lambda w, g: f"{last_fcf}*(1+{g})/({w}-{g})",
                     guard_axis=True, offset=offset)
    elif has_exit:
        terminal_ebitda = f"(${col(fcn)}${rows['dcf_ebit']}+${col(fcn)}${rows['dcf_da']})"
        _sensitivity(sheet, rows["dcf_fcf"], r_year, fc0, fcn, a, wacc,
                     axis_label="exit multiple", axis_base=a("exit_multiple"),
                     axis_steps=_EXIT_STEPS, axis_fmt=FMT["x"],
                     tv_expr=lambda w, m: f"{terminal_ebitda}*{m}", offset=offset)

    _footer(sheet)
    finish(wb)
    return wb


# `formula` is usually an Excel formula string, but both helpers are also called with a bare
# number for the handful of cells that are genuine literals -- the depreciation-method selector
# and the asset-age counter seed. openpyxl accepts either, so the annotation is widened to match
# what the callers already pass rather than the callers being changed to match the annotation.
def _put(sheet: Sheet, r: int, c: int, formula: str | int | float, fmt: str = MONEY) -> None:
    cell = sheet.ws.cell(r, c, formula)
    cell.number_format = fmt


def _kv(sheet: Sheet, label: str, formula: str | int | float, bold: bool = False,
        fmt: str = MONEY) -> int:
    r = sheet.label_row(label, TOTAL_FONT if bold else None)
    cell = sheet.ws.cell(r, FIRST_DATA_COL, formula)
    cell.number_format = fmt
    if bold:
        cell.font = TOTAL_FONT
    return r


_WACC_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
_GROWTH_STEPS = (-0.01, -0.005, 0.0, 0.005, 0.01)
# Half a turn either side. A multiple is not a rate: an exit assumption argued in the room moves in
# half and whole turns, and +-2.0x off a 6x would span a different business.
_EXIT_STEPS = (-1.0, -0.5, 0.0, 0.5, 1.0)


def _sensitivity(sheet: Sheet, fcf_row: int, year_row: int, fc0: int, fcn: int, a, wacc: str, *,
                 axis_label: str, axis_base: str, axis_steps, axis_fmt: str, tv_expr,
                 guard_axis: bool = False, offset: str = "") -> None:
    """WACC against a second driver, as a grid of implied value per share.

    Each cell re-runs the WHOLE valuation at its own pair of inputs, as one formula: SUMPRODUCT
    over the FCF row for the explicit period, plus a discounted terminal value, less net debt,
    over shares. So the grid recomputes with the model rather than being a snapshot of it.

    `tv_expr(w, x)` supplies the terminal value for a given WACC cell `w` and second-axis cell
    `x`, which is the only part that differs between the two methods. Deliberately NOT a native
    Excel what-if Data Table -- see docs/MODELING.md section 3e for why a `TABLE()` cell would be
    a worse artifact here, and one this suite could not check.

    `guard_axis` is for the Gordon grid, whose second axis is a growth rate: the grid steps WACC
    down and growth up, so its corner cells can cross g >= WACC where the perpetuity is undefined.
    The exit-multiple grid has no such crossing and needs no guard.
    """
    sheet.blank(2)
    sheet.ws.cell(sheet.cursor, LABEL_COL,
                  "SENSITIVITY -- implied value per share").font = SECTION_FONT
    sheet.cursor += 1
    sheet.ws.cell(sheet.cursor, LABEL_COL,
                  f"rows: WACC   columns: {axis_label}").font = SUB_FONT
    sheet.cursor += 1

    fcf_rng = f"${col(fc0)}${fcf_row}:${col(fcn)}${fcf_row}"
    yr_rng = f"${col(fc0)}${year_row}:${col(fcn)}${year_row}"
    n = f"${col(fcn)}${year_row}"

    head = sheet.cursor
    sheet.ws.cell(head, LABEL_COL, f"WACC \\ {axis_label}").font = TOTAL_FONT
    axis_cells = []
    for j, step in enumerate(axis_steps):
        c = FIRST_DATA_COL + j
        cell = sheet.ws.cell(head, c, f"={axis_base}{step:+}")
        cell.number_format = axis_fmt
        cell.font = TOTAL_FONT
        axis_cells.append(f"{col(c)}${head}")
    sheet.cursor += 1

    for dw in _WACC_STEPS:
        r = sheet.cursor
        wcell = sheet.ws.cell(r, LABEL_COL, f"={wacc}{dw:+}")
        wcell.number_format = FMT["pct"]
        wcell.font = TOTAL_FONT
        w = f"$A${r}"
        for j, x in enumerate(axis_cells):
            c = FIRST_DATA_COL + j
            # The grid recomputes discounting inline rather than reading the discount-factor
            # row, so it needs the same convention or its centre cell stops equalling the
            # model above it -- the one property that makes the grid trustworthy.
            body = (f"(SUMPRODUCT({fcf_rng},(1+{w})^-({yr_rng}{offset}))"
                    f"+{tv_expr(w, x)}*(1+{w})^-({n}{offset})"
                    f"-{a('net_debt')})/{a('shares_outstanding')}")
            # A Gordon grid steps the WACC DOWN and the growth UP, so on a low-WACC model the
            # corner cells cross g >= w -- where the perpetuity is undefined. Unguarded, this grid
            # printed -2.3e17 in one cell and #DIV/0! in another, on the page a client looks at
            # longest. `n/m` is the same answer the rest of the engine gives for an undefined
            # figure, and it degrades the corner instead of destroying the table.
            formula = f"=IF({w}<={x},\"n/m\",{body})" if guard_axis else f"={body}"
            cell = sheet.ws.cell(r, c, formula)
            cell.number_format = "#,##0.00"
        sheet.cursor += 1
    sheet.blank()

# --- comps ------------------------------------------------------------------------------

# Column geometry. Sourced literals first, then the columns the engine derives. Column 1 is
# the company label. Market cap is computed from price x shares when both are supplied, so it
# is listed among the derived columns even though it can also arrive as a figure.
_PRICE, _SHARES, _MC, _CASH, _DEBT, _MI, _PREF, _NETD, _EV = range(2, 11)
_REV, _OPI, _DA, _EBITDA, _NI, _BV = range(11, 17)
# Consensus estimates sit next to the trailing figures they extend, and the trailing multiples
# are followed by their forward counterparts, because that is the order a reader compares them
# in. They are a different KIND of figure -- not as-filed, revised weekly -- so every one is
# labelled E, carries the fiscal year it applies to and the number of contributing analysts,
# and says so again in its cell comment and on the Sources sheet.
_FWD_REV, _FWD_EPS = 17, 18
_EVREV, _EVEBITDA, _EVEBIT, _PE, _PS, _PB = range(19, 25)
_FWD_EVREV, _FWD_PE = 25, 26
# A comps table that puts a September, a June and a December year-end side by side and calls
# the median a peer multiple is comparing four non-overlapping periods. Naming the period each
# row is on is the standard footnote, and the data was already captured and discarded.
_DILUTED, _DILUTION, _PERIOD, _FWD_PERIOD = 27, 28, 29, 30

# (column, driver key, header, is_market): the literal inputs, each carrying a source note.
# is_market marks live market data rather than an as-filed figure -- the two get different
# provenance, and conflating them would overstate what the filing supports.
_COMPS_INPUTS = [
    (_PRICE, "price", "Price", True),
    (_SHARES, "shares", "Shares (mm)", False),
    (_MC, "mktCap", "Mkt Cap", True),
    (_CASH, "cash", "Cash", False),
    (_DEBT, "debt", "Debt", False),
    (_MI, "minorityInterest", "Minority Int", False),
    (_PREF, "preferredStock", "Preferred", False),
    (_REV, "revenue", "Revenue", False),
    (_OPI, "operatingIncome", "Op Inc (EBIT)", False),
    (_DA, "da", "D&A", False),
    (_NI, "netIncome", "Net Income", False),
    (_BV, "bookValue", "Book Value", False),
    (_FWD_REV, "fwdRevenue", "Revenue FY1E", False),
    (_FWD_EPS, "fwdEps", "EPS FY1E", False),
    (_DILUTED, "dilutedShares", "Diluted sh (wtd avg)", False),
]
_COMPS_HEADERS = ["Company", "Price", "Shares (mm)", "Mkt Cap", "Cash", "Debt",
                  "Minority Int", "Preferred", "Net Debt",
                  "EV", "Revenue", "Op Inc (EBIT)", "D&A", "EBITDA", "Net Income",
                  "Book Value", "Revenue FY1E", "EPS FY1E",
                  "EV/Rev", "EV/EBITDA", "EV/EBIT", "P/E", "P/S", "P/B",
                  "Fwd EV/Rev", "Fwd P/E",
                  "Diluted sh (wtd avg)", "Dilution", "Income period", "Estimate period"]

# The multiples, and the metric each one implies a value from. `metric` is the denominator
# column, used by the implied-valuation block; `ev_based` decides whether an implied figure is
# an enterprise value (net debt must come off to reach equity) or already an equity value;
# `per_share` marks a multiple whose denominator is already PER SHARE, so multiplying it by the
# peer median gives a share price directly -- no net-debt bridge and no division by the share
# count, both of which would be applied a second time.
_MULT_COLS = [
    (_EVREV, "EV/Rev", _REV, True, False),
    (_EVEBITDA, "EV/EBITDA", _EBITDA, True, False),
    (_EVEBIT, "EV/EBIT", _OPI, True, False),
    (_PE, "P/E", _NI, False, False),
    (_PS, "P/S", _REV, False, False),
    (_PB, "P/B", _BV, False, False),
    (_FWD_EVREV, "Fwd EV/Rev (FY1E)", _FWD_REV, True, False),
    (_FWD_PE, "Fwd P/E (FY1E)", _FWD_EPS, False, True),
]

# Denominator column -> the driver key that has to be present for the multiple to mean anything.
# EBITDA is absent because it is derived on the sheet from two other drivers.
_METRIC_KEYS = {_REV: "revenue", _OPI: "operatingIncome", _NI: "netIncome", _BV: "bookValue",
                _FWD_REV: "fwdRevenue", _FWD_EPS: "fwdEps"}

# Peer statistics, per #35's spec: over exactly the peer range, never including the target.
# `n` last, and it is not decoration. Excel's MEDIAN steps over the literal "n/m" this sheet
# writes for a multiple a company cannot support -- which is right -- but it means a median over
# TWO of seven peers is formatted and presented identically to a median over seven. For
# EV/EBITDA in particular that happens routinely, because banks and any filer without a clean D&A
# tag drop out. "Peer median 9.4x" that is the average of two names is a diligence finding.
_COMPS_STATS = (("Median", "MEDIAN"), ("Mean", "AVERAGE"), ("Min", "MIN"), ("Max", "MAX"),
                ("n (peers with the multiple)", "COUNT"))


def _is_num(v) -> TypeGuard[float]:
    # TypeGuard rather than bool so the `_is_num(x) and x > 0` idiom this file uses everywhere
    # type-checks. It is an annotation only -- the returned value and every caller's behaviour
    # are unchanged; it just tells a checker what the isinstance() already proved.
    return isinstance(v, (int, float)) and not isinstance(v, bool)


_FWD_KEYS = ("fwdEps", "fwdRevenue")

# Hoisted out of the provenance string builder: it was rebuilt on every call, and as a literal
# there its keys typed as `str`, so looking up a basis that may be absent did not check. A
# missing basis still falls through to the default, exactly as before.
_BASIS_LABELS: dict = {"ltm": "LTM to", "annual": "FY to", "quarterly": "quarter to",
                       "instant": "as at"}


def _estimate_period(c: dict) -> str:
    """'FY1E to 2026-12-31 · 15 analysts', or empty when the row carries no estimate."""
    if not any(_is_num(c.get(k)) for k in _FWD_KEYS):
        return ""
    end = str(c.get("fwdPeriodEnd") or "").strip()
    # The EPS and revenue consensus rarely have the same contributor count. A range rather than
    # one of the two, so the column agrees with both cell comments instead of contradicting one.
    # Bound once with a walrus -- this looked up each key three times, which is also why the
    # _is_num check could not narrow the int() call.
    counts = sorted({int(n) for k in _FWD_KEYS
                     if _is_num(n := c.get(f"{k}Analysts")) and n > 0})
    parts = [f"FY1E to {end}" if end else "FY1E (period not stated)"]
    if counts:
        span = f"{counts[0]}" if len(counts) == 1 else f"{counts[0]}-{counts[-1]}"
        parts.append(f"{span} analyst{'' if counts[-1] == 1 else 's'}")
    return " · ".join(parts)


def _estimate_note(key: str, c: dict) -> str:
    """The cell comment for a consensus figure. Says what it is not, first."""
    what = "Consensus revenue" if key == "fwdRevenue" else "Consensus EPS"
    n = c.get(f"{key}Analysts")
    end = str(c.get("fwdPeriodEnd") or "").strip()
    lines = ["CONSENSUS ESTIMATE -- not an as-filed figure and not derivable from a filing.",
             f"{what} for the fiscal year ending {end}." if end
             else f"{what} for the current fiscal year (end date not stated).",
             f"Contributing analysts: {int(n)}." if _is_num(n) and n > 0
             else "Number of contributing analysts not stated.",
             "Source: Yahoo Finance. Estimates are revised continuously; this is the figure as "
             "at the prepared timestamp on this sheet."]
    return "\n".join(lines)


def _source_note(key: str, is_market: bool, src: dict | None, as_of) -> str | None:
    """The cell comment that makes a driver traceable to its source line."""
    if is_market:
        return f"Market data (yfinance){', as of ' + as_of if as_of else ''}."
    if not src:
        return None
    if src.get("derived"):
        return f"Derived: {src['derived']} (from {', '.join(src.get('from') or [])})."
    note = " · ".join(_prov_parts(src))
    # A figure summed from two filing lines has to name both, or the note sends a reader to a
    # number smaller than the cell they are checking.
    if src.get("plus"):
        note += f"\nPlus: {' · '.join(_prov_parts(src['plus']))}"
    if src.get("note"):
        note += f"\n{src['note']}"
    if src.get("basis") in ("annual", "quarterly"):
        note += f"\nPeriod basis: {src['basis']}."
    return note


def _prov_parts(src: dict) -> list[str]:
    parts = [f"Source: {src.get('form') or 'SEC filing'}"]
    # The FACT's own period, not the filing's fiscal-year frame. Labelling an annual revenue
    # "FY2025 Q3" because it appeared in a Q3 filing is worse than saying nothing, and `end` was
    # already being captured in `_prov` and then thrown away here.
    if src.get("end"):
        label = _BASIS_LABELS.get(src.get("basis"), "period to")
        parts.append(f"{label} {src['end']}")
    elif src.get("fy"):
        parts.append(f"FY{src['fy']}{' ' + src['fp'] if src.get('fp') else ''}")
    if src.get("tag"):
        parts.append(f"XBRL {src['tag']}")
    if src.get("accn"):
        parts.append(f"accession {src['accn']}")
    return parts


def build_comps(model: schema.ModelType, spec: dict) -> Workbook:
    """One row per company -- target first, then peers -- with the sourced figures as the only
    literals and every multiple a division formula over that row's own cells.

    Below the peer rows: MEDIAN/AVERAGE/MIN/MAX per multiple over **exactly the peer range**.
    The target is excluded from its own benchmark on purpose: including it drags the median
    toward the answer you are trying to test, which is how a comps table ends up agreeing with
    whatever it was pointed at. Below that: implied value per share from each summary multiple
    times the target's own metric, also formulas.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    target = spec.get("target") or {}
    peers = spec.get("peers") or []
    tgt_ticker = str(target.get("ticker") or "").upper()
    units = spec.get("units") or ""

    ws.cell(1, LABEL_COL, f"{model.title} -- {tgt_ticker}").font = TITLE_FONT
    _units_row(ws, LABEL_COL, spec, known=units or "USD millions")
    ws.cell(4, LABEL_COL, model.note).font = SUB_FONT

    head_row = 5
    for i, h in enumerate(_COMPS_HEADERS, start=1):
        cell = ws.cell(head_row, i, h)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="left" if i == 1 else "right")

    target_row = head_row + 1
    _comps_row(ws, target, target_row, is_target=True)
    peer_first = target_row + 1
    for i, p in enumerate(peers):
        _comps_row(ws, p, peer_first + i, is_target=False)
    peer_last = peer_first + len(peers) - 1

    stat_rows = _comps_stats(ws, peer_first, peer_last)
    _comps_implied(ws, target, target_row, stat_rows, max(peer_last, target_row))

    _comps_sources_sheet(wb, [target, *peers])
    ws.cell(ws.max_row + 2, LABEL_COL, DISCLAIMER).font = SUB_FONT
    ws.cell(ws.max_row + 1, LABEL_COL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    # Comps runs wider than the default metric columns; widen them to fit the headers.
    for i in range(FIRST_DATA_COL, _FWD_PE + 1):
        ws.column_dimensions[col(i)].width = 13
    return wb


def _comps_row(ws, c: dict, row: int, *, is_target: bool) -> None:
    """One company: its sourced figures as literals, everything else as a formula."""
    tkr = str(c.get("ticker") or "").upper()
    name = str(c.get("name") or "")
    label = ws.cell(row, LABEL_COL, f"{tkr} -- {name}".rstrip(" -"))
    if is_target:
        label.font = TOTAL_FONT

    src = c.get("sources") or {}

    # What period this row's income figures are on, so a reader can see at a glance that the
    # table mixes fiscal year ends -- or, once everything is trailing, that it does not.
    basis = c.get("basis")
    as_of = c.get("asOf")
    if as_of:
        period = ws.cell(row, _PERIOD,
                         f"{'LTM' if basis == 'ltm' else 'FY'} to {as_of}")
        period.font = SUB_FONT
        period.alignment = Alignment(horizontal="right")

    # What the consensus columns are ON, and how many people it is a consensus of. A forward
    # multiple with no period and no analyst count is a number the reader cannot check -- and a
    # "consensus" of two is a different object from a consensus of forty.
    fwd_note = _estimate_period(c)
    if fwd_note:
        cell = ws.cell(row, _FWD_PERIOD, fwd_note)
        cell.font = SUB_FONT
        cell.alignment = Alignment(horizontal="right")

    # The dilution gap, disclosed rather than silently applied. Market cap uses shares
    # OUTSTANDING against a price today; the diluted figure is a weighted average over the
    # reporting period, so substituting it would trade a small dilution error for a
    # period-mixing one. A full treasury-stock-method dilution needs option counts and strikes,
    # which are reported on a dimensional axis and are absent from companyfacts entirely.
    if _is_num(c.get("shares")) and _is_num(c.get("dilutedShares")):
        gap = ws.cell(row, _DILUTION,
                      f"={col(_DILUTED)}{row}/{col(_SHARES)}{row}-1")
        gap.number_format = FMT["pct"]

    have = {}
    for ci, key, _h, is_mkt in _COMPS_INPUTS:
        v = c.get(key)
        have[key] = _is_num(v)
        # Market cap is derived from price x shares when both are present, so it is written as
        # a formula below rather than as the figure the cache happened to hold.
        if key == "mktCap" and have.get("price") and have.get("shares"):
            continue
        if have[key]:
            cell = ws.cell(row, ci, v)
            cell.number_format = FMT["num"] if key == "shares" else MONEY
            # EPS is per share, so it is quoted to the cent like the price beside it rather
            # than in the millions format every other figure on the row uses.
            if key == "fwdEps":
                cell.number_format = "#,##0.00"
            note = (_estimate_note(key, c) if key in _FWD_KEYS
                    else _source_note(key, is_mkt, src.get(key), c.get("asOf")))
            if note:
                cell.comment = Comment(note, "ZLCG")

    if have["price"] and have["shares"]:
        ws.cell(row, _MC, f"={col(_PRICE)}{row}*{col(_SHARES)}{row}").number_format = MONEY
        have["mktCap"] = True
    if have["cash"] and have["debt"]:
        ws.cell(row, _NETD, f"={col(_DEBT)}{row}-{col(_CASH)}{row}").number_format = MONEY
    ev_ok = have["mktCap"] and have["cash"] and have["debt"]
    if ev_ok:
        ws.cell(row, _EV,
                f"={col(_MC)}{row}+{col(_NETD)}{row}"
                f"+N({col(_MI)}{row})+N({col(_PREF)}{row})").number_format = MONEY
    ebitda_ok = have["operatingIncome"] and have["da"]
    if ebitda_ok:
        ws.cell(row, _EBITDA, f"={col(_OPI)}{row}+{col(_DA)}{row}").number_format = MONEY

    def pos(key):
        """A multiple is only meaningful over a positive denominator -- a loss-making P/E or a
        negative book value is quoted n/m in practice, not as a negative multiple."""
        v = c.get(key)
        return _is_num(v) and v > 0

    ev = f"={col(_EV)}{row}"
    mc = f"={col(_MC)}{row}"
    px = f"={col(_PRICE)}{row}"
    _mult(ws, row, _EVREV, ev_ok and pos("revenue"), f"{ev}/{col(_REV)}{row}")
    _mult(ws, row, _EVEBITDA, ev_ok and ebitda_ok, f"{ev}/{col(_EBITDA)}{row}")
    _mult(ws, row, _EVEBIT, ev_ok and pos("operatingIncome"), f"{ev}/{col(_OPI)}{row}")
    _mult(ws, row, _PE, have["mktCap"] and pos("netIncome"), f"{mc}/{col(_NI)}{row}")
    _mult(ws, row, _PS, have["mktCap"] and pos("revenue"), f"{mc}/{col(_REV)}{row}")
    _mult(ws, row, _PB, have["mktCap"] and pos("bookValue"), f"{mc}/{col(_BV)}{row}")
    # Forward P/E is price over consensus EPS -- both per share -- while trailing P/E is market
    # cap over net income. The two reach the same ratio by different routes and the estimate
    # only exists per share, so this is the honest construction rather than grossing the EPS up
    # by a share count the consensus was not built from.
    _mult(ws, row, _FWD_PE, have["price"] and pos("fwdEps"), f"{px}/{col(_FWD_EPS)}{row}")
    _mult(ws, row, _FWD_EVREV, ev_ok and pos("fwdRevenue"), f"{ev}/{col(_FWD_REV)}{row}")


def _mult(ws, row: int, ci: int, ok: bool, formula: str, fmt: str = "x") -> None:
    """A multiple cell: the formula when its inputs exist, else the text n/m. Excel's MEDIAN,
    AVERAGE, MIN and MAX all skip text, so a row missing a driver drops out of the statistics
    instead of being counted as a zero.

    `fmt` because a control premium is a percentage while the multiples beside it are not.
    """
    if ok:
        cell = ws.cell(row, ci, formula)
        cell.number_format = FMT.get(fmt, FMT["x"])
    else:
        cell = ws.cell(row, ci, "n/m")
        cell.alignment = Alignment(horizontal="right")


def _comps_stats(ws, peer_first: int, peer_last: int) -> dict[str, int]:
    """MEDIAN/AVERAGE/MIN/MAX per multiple, over the peer rows only."""
    rows: dict[str, int] = {}
    r = peer_last + 2
    ws.cell(r - 1, LABEL_COL, "PEER STATISTICS (peers only, target excluded)").font = SUB_FONT
    for i, (label, fn) in enumerate(_COMPS_STATS):
        rr = r + i
        ws.cell(rr, LABEL_COL, label).font = TOTAL_FONT
        rows[fn] = rr
        for mult_col, _h, _metric, _ev, _ps in _MULT_COLS:
            rng = f"{col(mult_col)}{peer_first}:{col(mult_col)}{peer_last}"
            cell = ws.cell(rr, mult_col, f"={fn}({rng})")
            cell.number_format = FMT["num"] if fn == "COUNT" else FMT["x"]
            cell.font = TOTAL_FONT
            if i == 0:
                cell.border = TOP_BORDER
    return rows


def _comps_implied(ws, tgt: dict, target_row: int, stat_rows: dict, after: int) -> None:
    """Implied value per share from each peer multiple applied to the target's own metric.

    EV-based multiples imply an enterprise value, so net debt comes off to reach equity;
    equity multiples (P/E, P/S, P/B) already imply an equity value and must not have net debt
    deducted a second time.
    """
    median_row = stat_rows.get("MEDIAN")
    if not median_row:
        return
    r = after + len(_COMPS_STATS) + 3
    ws.cell(r, LABEL_COL, "IMPLIED VALUATION (median peer multiple x target metric)"
            ).font = SECTION_FONT
    r += 1

    shares = tgt.get("shares")
    shares_row = None
    if _is_num(shares) and shares > 0:
        ws.cell(r, LABEL_COL, "Target shares (mm)")
        ws.cell(r, FIRST_DATA_COL, shares).number_format = FMT["num"]
        shares_row = r
        r += 1

    b = col(FIRST_DATA_COL)
    net_debt_ok = _is_num(tgt.get("cash")) and _is_num(tgt.get("debt"))
    ebitda_ok = _is_num(tgt.get("operatingIncome")) and _is_num(tgt.get("da"))
    for mult_col, label, metric_col, ev_based, per_share in _MULT_COLS:
        metric_key = _METRIC_KEYS.get(metric_col)
        ok = ebitda_ok if metric_col == _EBITDA else (
            _is_num(metric := tgt.get(metric_key)) and metric > 0)
        if not ok or (ev_based and not net_debt_ok):
            continue
        # A per-share denominator gives a share price in one step. Bridging it for net debt or
        # dividing it by the share count would apply both a second time.
        if per_share:
            cell = ws.cell(r, LABEL_COL, f"{label}: implied value / share")
            cell.font = TOTAL_FONT
            vc = ws.cell(r, FIRST_DATA_COL,
                         f"={col(mult_col)}{median_row}*{col(metric_col)}{target_row}")
            vc.number_format, vc.font = "#,##0.00", TOTAL_FONT
            r += 2
            continue
        top = r
        ws.cell(top, LABEL_COL, f"{label}: implied {'EV' if ev_based else 'equity value'}")
        ws.cell(top, FIRST_DATA_COL,
                f"={col(mult_col)}{median_row}*{col(metric_col)}{target_row}"
                ).number_format = MONEY
        eq_row = top
        if ev_based:
            eq_row = top + 1
            ws.cell(eq_row, LABEL_COL, "  less net debt -> implied equity")
            ws.cell(eq_row, FIRST_DATA_COL,
                    f"={b}{top}-{col(_NETD)}{target_row}").number_format = MONEY
        r = eq_row + 1
        if shares_row:
            cell = ws.cell(r, LABEL_COL, "  implied value / share")
            cell.font = TOTAL_FONT
            vc = ws.cell(r, FIRST_DATA_COL, f"={b}{eq_row}/{b}{shares_row}")
            vc.number_format = "#,##0.00"
            vc.font = TOTAL_FONT
            r += 1
        r += 1

    # --- the range, and the chart of it ---------------------------------------------------
    # The deliverable a client expects is a RANGE, not a point estimate. Every input already
    # existed: the statistics block computes MIN, MEAN and MAX and the implied block used only
    # the median. A single number invites agreement; a football field invites the argument the
    # valuation is actually about.
    if not (shares_row and stat_rows.get("MIN") and stat_rows.get("MAX")):
        return
    _comps_football_field(ws, tgt, target_row, stat_rows, shares_row, r, net_debt_ok, ebitda_ok)


def _comps_football_field(ws, tgt, target_row, stat_rows, shares_row, r, net_debt_ok,
                          ebitda_ok) -> None:
    """Low / median / high implied value per share by method, and a floating-bar chart of it."""
    b = col(FIRST_DATA_COL)
    r += 1
    ws.cell(r, LABEL_COL, "VALUATION RANGE (implied value per share)").font = SECTION_FONT
    r += 1
    head = r
    for i, h in enumerate(("Method", "Low", "Median", "High", "Span")):
        cell = ws.cell(head, LABEL_COL + i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
    r += 1

    first_row = r
    for mult_col, label, metric_col, ev_based, per_share in _MULT_COLS:
        metric_key = _METRIC_KEYS.get(metric_col)
        ok = ebitda_ok if metric_col == _EBITDA else (
            _is_num(metric := tgt.get(metric_key)) and metric > 0)
        if not ok or (ev_based and not net_debt_ok):
            continue
        ws.cell(r, LABEL_COL, label)
        for i, stat in enumerate(("MIN", "MEDIAN", "MAX")):
            product = f"{col(mult_col)}{stat_rows[stat]}*{col(metric_col)}{target_row}"
            if per_share:
                formula = f"={product}"
            else:
                bridge = f"-{col(_NETD)}{target_row}" if ev_based else ""
                formula = f"=({product}{bridge})/{b}{shares_row}"
            cell = ws.cell(r, LABEL_COL + 1 + i, formula)
            cell.number_format = "#,##0.00"
        # The span is what the floating bar is drawn from: an invisible bar up to the low, then a
        # visible one across the range. openpyxl has no native floating-bar type, and this is the
        # standard construction rather than a workaround.
        ws.cell(r, LABEL_COL + 4,
                f"={col(LABEL_COL + 3)}{r}-{col(LABEL_COL + 1)}{r}").number_format = "#,##0.00"
        r += 1
    last_row = r - 1
    if last_row < first_row:
        return

    chart = BarChart()
    chart.type = "bar"           # horizontal bars, which is how a football field is read
    chart.grouping = "stacked"
    chart.overlap = 100
    chart.title = "Valuation range by method (per share)"
    chart.y_axis.title = None
    chart.x_axis.title = "Implied value per share"
    chart.height, chart.width = 1.6 * (last_row - first_row + 1) + 3, 18
    base = Reference(ws, min_col=LABEL_COL + 1, min_row=head, max_row=last_row)
    span = Reference(ws, min_col=LABEL_COL + 4, min_row=head, max_row=last_row)
    chart.add_data(base, titles_from_data=True)
    chart.add_data(span, titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=LABEL_COL, min_row=first_row, max_row=last_row))
    # The first series is the distance from zero to the low, and it is not part of the range --
    # so it is drawn with no fill and no outline, leaving only the bar between low and high.
    chart.series[0].graphicalProperties.noFill = True
    chart.series[0].graphicalProperties.line.noFill = True
    chart.series[1].graphicalProperties.solidFill = HEAD_FILL_RGB
    chart.legend = None
    ws.add_chart(chart, f"{col(LABEL_COL + 6)}{head}")


def _comps_sources_sheet(wb: Workbook, companies: list) -> None:
    ws = wb.create_sheet("Sources")
    # This sheet carries figures in its Value column, so it needs the same header block as any
    # other: what the numbers are denominated in, and when they were read. A provenance appendix
    # that cannot say as-of when it was pulled is not much of a citation.
    ws.cell(1, 1, "Sources -- every driver, and where it came from").font = TITLE_FONT
    ws.cell(2, 1, "Units: USD millions, except price (USD) and shares (millions)").font = SUB_FONT
    ws.cell(3, 1, prepared_line()).font = SUB_FONT
    headers = ["Company", "Driver", "Value", "Source / XBRL tag", "Form",
               "Fiscal period", "Accession", "EDGAR"]
    head_row = 5
    for i, h in enumerate(headers, start=1):
        cell = ws.cell(head_row, i, h)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
    r = head_row + 1
    for c in companies:
        tkr = str(c.get("ticker") or "").upper()
        src = c.get("sources") or {}
        derived_mktcap = _is_num(c.get("price")) and _is_num(c.get("shares"))
        for _ci, key, header, is_mkt in _COMPS_INPUTS:
            v = c.get(key)
            if not _is_num(v):
                continue
            # When price and shares are both present the sheet computes market cap from them,
            # so the cached figure is not what the workbook uses. Listing it here as a sourced
            # value would credit a number no cell reads -- exactly the "looks sourced but is
            # not" case this sheet exists to rule out.
            if key == "mktCap" and derived_mktcap:
                ws.cell(r, 1, tkr)
                ws.cell(r, 2, header)
                ws.cell(r, 4, "derived on the Comps sheet: price x shares")
                r += 1
                continue
            if key in _FWD_KEYS:
                # An estimate has no form, no accession and no filing to link to, and writing
                # "SEC filing" beside it -- which the else-branch default would have done --
                # would credit a source that does not exist for this number.
                n = c.get(f"{key}Analysts")
                source, form, accn, url = "CONSENSUS ESTIMATE (Yahoo Finance)", "", "", ""
                period = _estimate_period(c) or "current fiscal year"
                if _is_num(n) and n > 0:
                    source += f" -- {int(n)} analysts"
            elif is_mkt:
                source, form, period, accn, url = "market data (yfinance)", "", \
                    (f"as of {c.get('asOf')}" if c.get("asOf") else ""), "", ""
            else:
                s = src.get(key) or {}
                source = s.get("tag") or "SEC filing"
                form = s.get("form") or ""
                period = f"FY{s.get('fy')}{' ' + s['fp'] if s.get('fp') else ''}" \
                    if s.get("fy") else ""
                accn = s.get("accn") or ""
                url = s.get("url") or ""
            ws.cell(r, 1, tkr)
            ws.cell(r, 2, header)
            ws.cell(r, 3, v).number_format = MONEY
            ws.cell(r, 4, source)
            ws.cell(r, 5, form)
            ws.cell(r, 6, period)
            ws.cell(r, 7, accn)
            if url:
                link = ws.cell(r, 8, "filing")
                link.hyperlink = url
                link.style = "Hyperlink"
            r += 1
    ws.column_dimensions["A"].width = 12
    for cidx in "BCDEFG":
        ws.column_dimensions[cidx].width = 20


# --- debt schedule ----------------------------------------------------------------------

def build_debt_schedule(model: schema.ModelType, spec: dict) -> Workbook:
    """Tranched debt with mandatory amortisation and a cash sweep, entirely in formulas.

    Layout is two-pass -- every row's number is reserved before any formula is written -- because
    a tranche's sweep references the cash pool computed below it, and the pool references the total
    interest computed from the tranche blocks above.

    The one modelling decision that shapes everything: **interest is charged on the opening
    balance**. Charging it on the closing balance is circular (interest consumes cash, cash drives
    the sweep, the sweep sets the closing balance) and needs Excel's iterative calculation to
    settle. Opening-balance interest makes period n depend only on n-1, which is a chain -- so
    every figure here is verifiable, and a reader can follow the arithmetic without trusting a
    converged number they cannot reproduce.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)
    _write_debt_block(sheet, spec, list(sheet.data_cols()), sheet.rows["cash_available"])
    _footer(sheet)
    finish(wb)
    return wb


def _write_debt_block(sheet: Sheet, spec: dict, cols: list[int], cash_row: int,
                      opening_refs: list[str] | None = None,
                      cash_sheet: str | None = None) -> dict:
    """The tranche schedule and sweep waterfall, shared by the standalone schedule and the LBO.

    Returns the rows a caller may need to reference: `interest`, `mandatory`, `pool`, `swept`,
    `closing` (all totals) and `after_service` -- cash left once debt service is paid.

    Factored out rather than copied because the two caps below are the whole correctness of a
    sweep, and a second copy is a second place for them to drift apart.

    `cash_row` is the row supplying cash available for debt service, and `cash_sheet` names the
    sheet it lives on when that is not this one. Both existing callers keep it on their own
    sheet and pass nothing; the three-statement composite puts the schedule on a sheet of its
    own and reads the cash flow's, which is the only reason the qualifier exists. Column letters
    are shared across the composite -- every sheet lays the same period out in the same column --
    so only the sheet name has to change, not the geometry.

    **Whatever is passed must be stated PRE-interest.** The pool below deducts interest itself;
    a post-interest figure charges it twice and understates every repayment. The LBO's `cfads`
    is built precisely that way (EBITDA + tax + capex + NWC, with its own interest row left out).
    """
    # A reference to the cash row in column `c`, qualified when it lives on another sheet.
    def cash_at(cl: str) -> str:
        return f"'{cash_sheet}'!{cl}{cash_row}" if cash_sheet else f"{cl}{cash_row}"

    tranches = sorted(spec.get("tranches") or [],
                      key=lambda t: (t.get("priority") if isinstance(t.get("priority"), int)
                                     else 99))
    a = sheet.assumption

    # --- pass one: reserve every row -----------------------------------------------------
    sheet.blank()
    ws = sheet.ws
    ws.cell(sheet.cursor, LABEL_COL, "TRANCHES").font = SECTION_FONT
    sheet.cursor += 1

    blocks = []
    for t in tranches:
        label = str(t.get("label"))
        # An excluded tranche changes what the whole schedule answers -- with the only sweepable
        # facility repaid, a "100% cash sweep" model stops repaying anything and the reader has
        # to infer that from a hardcoded zero four rows down. Say it in the heading.
        if not t.get("sweepable", True):
            label += "  (EXCLUDED from the cash sweep)"
        ws.cell(sheet.cursor, LABEL_COL, label).font = TOTAL_FONT
        sheet.cursor += 1
        rows = {}
        # The rate and amortisation share are input CELLS, not numbers baked into the interest
        # formula. A rate embedded in `=B12*0.075` cannot be changed by the person reviewing the
        # model, which defeats the point of shipping a live workbook.
        revolver = _is_num(t.get("commitment"))
        spec_rows = [("rate", "  Interest rate"),
                     ("amort_pct", "  Mandatory amortisation (% of original)")]
        if revolver:
            spec_rows.append(("commitment", "  Commitment"))
            if _is_num(t.get("commitment_fee")):
                spec_rows.append(("fee_pct", "  Undrawn commitment fee"))
        spec_rows += [("opening", "  Opening balance"),
                      ("interest", "  Interest on the opening balance")]
        if revolver:
            # A revolver that can only repay is a term loan. Without a draw row a facility opened
            # at zero stayed at zero forever and a company with negative cash generation simply
            # ran a negative balance with nothing flagging it.
            spec_rows.append(("draw", "  Drawdown"))
            if _is_num(t.get("commitment_fee")):
                spec_rows.append(("fee", "  Undrawn commitment fee charged"))
        spec_rows += [("mandatory", "  Mandatory amortisation"),
                      ("sweep", "  Cash sweep"),
                      ("closing", "  Closing balance")]
        if revolver:
            spec_rows.append(("undrawn", "  Undrawn and available"))
        for key, text in spec_rows:
            rows[key] = sheet.label_row(text, TOTAL_FONT if key == "closing" else None)
        rows["_revolver"] = revolver
        blocks.append((t, rows))
        sheet.blank()

    ws.cell(sheet.cursor, LABEL_COL, "CASH SWEEP WATERFALL").font = SECTION_FONT
    sheet.cursor += 1
    revolvers = [(t, rows) for t, rows in blocks if rows["_revolver"]]
    r_interest = sheet.label_row("Total interest", TOTAL_FONT)
    r_fees = sheet.label_row("Total commitment fees", TOTAL_FONT) if any(
        _is_num(t.get("commitment_fee")) for t, _ in revolvers) else None
    r_mandatory = sheet.label_row("Total mandatory amortisation", TOTAL_FONT)
    r_shortfall = r_draw = None
    if revolvers:
        # The two rows that make a revolver a facility. A shortfall is what the business cannot
        # fund from operations and its own cash; the draw is what the revolver actually covers,
        # capped at what is still available. Anything left over after that is a genuine liquidity
        # gap, and it gets its own flag rather than being left as a quietly negative balance.
        r_shortfall = sheet.label_row("Cash shortfall before drawing")
        r_draw = sheet.label_row("Total revolver drawn", TOTAL_FONT)
    r_pool = sheet.label_row("Cash available to sweep (after interest, amortisation and minimum "
                             "cash)")
    pool_rows = [sheet.label_row(f"  Remaining after {t.get('label')}") for t, _ in blocks]
    # The pool is what the business COULD apply; the sweep is what it did. The two diverge the
    # moment the sweepable tranches are repaid or excluded, and the sheet used to print both
    # without connecting them -- 322.6 available to sweep on the same page as 6.0 of debt
    # repaid, leaving the reader to work out that the difference simply piles up in cash.
    r_applied = sheet.label_row("Cash sweep applied", TOTAL_FONT)
    r_unapplied = sheet.label_row(
        "Excess cash no sweepable tranche could take -- accumulates in cash")
    sheet.blank()
    r_swept = sheet.label_row("Total debt repaid (amortisation and sweep)", TOTAL_FONT)
    r_close = sheet.label_row("Total closing debt", TOTAL_FONT)
    sheet.blank()
    # Cash is a BALANCE, and it was not being carried. Every period charged the business for its
    # minimum cash again, and whatever it retained evaporated before the next column -- so an exit
    # bridge crediting "cash retained" picked up one year's residual instead of the whole hold.
    # With a partial sweep that leaks the unswept free cash flow of every year but the last, which
    # is easily 15-25% of exit equity. The value-creation bridge still tied, because both sides
    # used the same wrong number.
    r_cash_open = sheet.label_row("Cash balance, opening")
    r_cash_close = sheet.label_row("Cash balance, closing", TOTAL_FONT)
    r_check = sheet.label_row("Check: sweep never exceeds the cash available (must be 0 or less)")
    r_gap = sheet.label_row(
        "Check: liquidity gap the revolver could not cover (must be 0)") if revolvers else None

    # --- pass two: write the terms, then the formulas -------------------------------------
    b = col(FIRST_DATA_COL)
    for t, rows in blocks:
        ws.cell(rows["rate"], FIRST_DATA_COL, t.get("rate")).number_format = FMT["pct"]
        ws.cell(rows["amort_pct"], FIRST_DATA_COL,
                t.get("amortisation") or 0.0).number_format = FMT["pct"]
        if "fee_pct" in rows:
            ws.cell(rows["fee_pct"], FIRST_DATA_COL,
                    t.get("commitment_fee")).number_format = FMT["pct"]

    for ci, c in enumerate(cols):
        cl = col(c)
        prev = col(c - 1) if ci else None

        for bi, (t, rows) in enumerate(blocks):
            rate_ref = f"${b}${rows['rate']}"
            amort_ref = f"${b}${rows['amort_pct']}"
            # The original principal IS the first period's opening balance, so the amortisation
            # formula points at that cell rather than repeating the number. Amortisation off the
            # CURRENT balance would slow as the loan repaid, which is not how a term loan works.
            orig_ref = f"${b}${rows['opening']}"
            if ci == 0:
                # The balance the caller started with -- as a REFERENCE when one was supplied,
                # and only as a literal when the schedule stands alone.
                #
                # The LBO writes each tranche into sources & uses and the schedule wrote the same
                # number again, unlinked. Change the debt in sources and the schedule, the
                # interest, the sweep, the exit and the IRR all kept the old figure while the
                # "sources less uses" check still read zero -- the one place a reviewer's edit
                # produced a silently inconsistent model, in a workbook whose stated premise is
                # that everything is a live formula.
                ref = opening_refs[bi] if opening_refs and bi < len(opening_refs) else None
                cell = (ws.cell(rows["opening"], c, f"={ref}") if ref
                        else ws.cell(rows["opening"], c, t.get("opening")))
                cell.number_format = MONEY
            else:
                _put(sheet, rows["opening"], c, f"={prev}{rows['closing']}")
            _put(sheet, rows["interest"], c, f"={cl}{rows['opening']}*{rate_ref}")
            if rows["_revolver"] and "fee" in rows:
                # Charged on the UNDRAWN portion of the commitment, which is what the lender is
                # actually being paid to keep available.
                _put(sheet, rows["fee"], c,
                     f"=({cl}{rows['commitment']}-{cl}{rows['opening']})*${b}${rows['fee_pct']}")
            # Capped at what is actually outstanding, so a facility the sweep already repaid does
            # not keep amortising into a negative balance. A revolver has no scheduled
            # amortisation -- it is repaid by the sweep and redrawn as needed.
            _put(sheet, rows["mandatory"], c,
                 "=0" if rows["_revolver"]
                 else f"=MIN({cl}{rows['opening']},{orig_ref}*{amort_ref})")

        _put(sheet, r_interest, c,
             "=" + "+".join(f"{cl}{rows['interest']}" for _t, rows in blocks))
        if r_fees:
            _put(sheet, r_fees, c,
                 "=" + "+".join(f"{cl}{rows['fee']}" for _t, rows in blocks if "fee" in rows))
        _put(sheet, r_mandatory, c,
             "=" + "+".join(f"{cl}{rows['mandatory']}" for _t, rows in blocks))
        # Minimum cash is funded once at close and then CARRIED, so the opening balance is the
        # minimum in period one and the prior close thereafter.
        if ci == 0:
            _put(sheet, r_cash_open, c, f"={a('minimum_cash')}")
        else:
            _put(sheet, r_cash_open, c, f"={prev}{r_cash_close}")
        # Cash on hand once the period's operations and debt service are done, before any
        # revolver movement. Everything below keys off this one expression, and each step reads
        # only cells already written -- so a facility that draws when cash is short and repays
        # when it is not stays a one-pass chain rather than a circularity.
        fee_term = f"-{cl}{r_fees}" if r_fees else ""
        after_service = (f"{cl}{r_cash_open}+{cash_at(cl)}-{cl}{r_interest}{fee_term}"
                         f"-{cl}{r_mandatory}")

        if r_shortfall:
            # What the business cannot fund from operations and its own cash, having kept the
            # minimum balance. Mandatory amortisation used to be paid out of cash that might not
            # exist -- a company with negative cash generation still paid its 1% in the model.
            _put(sheet, r_shortfall, c,
                 f"=MAX(0,{a('minimum_cash')}-({after_service}))")
            # Allocate the shortfall across the facilities in priority order, carrying the
            # unmet remainder forward -- the same shape as the sweep waterfall below, and for
            # the same reason: each step must reference only cells already written.
            # r_shortfall and r_draw are created together under `if revolvers`, so one being
            # set means the other is. Same reason as the 13-week sweep: a None here would be
            # formatted into the formula rather than raising.
            assert r_draw is not None
            drawn, still_needed = [], f"{cl}{r_shortfall}"
            for t, rows in blocks:
                if not rows["_revolver"]:
                    continue
                ws.cell(rows["commitment"], c, t.get("commitment")).number_format = MONEY
                # Capped by what is still available on the facility, so a draw can never exceed
                # the commitment. Anything the revolvers cannot cover is a real liquidity gap,
                # flagged below rather than left as a quietly negative cash balance.
                _put(sheet, rows["draw"], c,
                     f"=MIN({still_needed},{cl}{rows['commitment']}-{cl}{rows['opening']})")
                drawn.append(f"{cl}{rows['draw']}")
                still_needed = f"({still_needed}-{cl}{rows['draw']})"
            _put(sheet, r_draw, c, ("=" + "+".join(drawn)) if drawn else "=0")

        draw_term = f"+{cl}{r_draw}" if r_draw else ""
        # Floored at zero -- a shortfall does not become a negative repayment. A period that had
        # to draw has nothing to sweep, which falls out of the arithmetic rather than needing a
        # rule of its own.
        _put(sheet, r_pool, c,
             f"=MAX(0,({after_service}{draw_term}-{a('minimum_cash')})*{a('sweep_pct')})")

        prior_pool = f"{cl}{r_pool}"
        for (t, rows), pool_row in zip(blocks, pool_rows):
            sweepable = t.get("sweepable", True)
            if sweepable:
                # Capped twice over: by the cash in the pool, and by what is left outstanding
                # after mandatory amortisation. Either cap alone would let the schedule repay
                # money it does not have, or more than it owes.
                _put(sheet, rows["sweep"], c,
                     f"=MIN({prior_pool},{cl}{rows['opening']}-{cl}{rows['mandatory']})")
            else:
                _put(sheet, rows["sweep"], c, "=0")
            _put(sheet, pool_row, c, f"={prior_pool}-{cl}{rows['sweep']}")
            prior_pool = f"{cl}{pool_row}"

        for _t, rows in blocks:
            drew = f"+{cl}{rows['draw']}" if rows["_revolver"] else ""
            _put(sheet, rows["closing"], c,
                 f"={cl}{rows['opening']}{drew}-{cl}{rows['mandatory']}-{cl}{rows['sweep']}")
            if rows["_revolver"]:
                # The figure a credit committee looks for first.
                _put(sheet, rows["undrawn"], c,
                     f"={cl}{rows['commitment']}-{cl}{rows['closing']}")

        sweeps = "+".join(f"{cl}{rows['sweep']}" for _t, rows in blocks)
        _put(sheet, r_applied, c, f"={sweeps}")
        _put(sheet, r_unapplied, c, f"={cl}{r_pool}-{cl}{r_applied}")
        _put(sheet, r_swept, c, f"={cl}{r_mandatory}+{cl}{r_applied}")
        _put(sheet, r_close, c,
             "=" + "+".join(f"{cl}{rows['closing']}" for _t, rows in blocks))
        # The balance carried into the next period. With a full sweep this settles at the minimum
        # cash balance; with a partial sweep the unswept remainder ACCUMULATES here, period on
        # period, which is what makes it a balance rather than a residual.
        _put(sheet, r_cash_close, c,
             f"={cl}{r_cash_open}+{cash_at(cl)}-{cl}{r_interest}{fee_term}"
             f"{draw_term}-{cl}{r_swept}")
        # A visible proof rather than an assertion: total sweep less the pool it came from.
        _put(sheet, r_check, c, f"={cl}{r_applied}-{cl}{r_pool}")
        if r_gap:
            # A shortfall the facilities could not cover. Non-zero here means the company runs
            # out of money in that period, which is the single most important thing a debt
            # schedule can tell you and used to appear only as a negative cash balance.
            _put(sheet, r_gap, c, f"={cl}{r_shortfall}-{cl}{r_draw}")

    return {"interest": r_interest, "mandatory": r_mandatory, "pool": r_pool, "swept": r_swept,
            "closing": r_close, "cash_open": r_cash_open, "cash_close": r_cash_close,
            "draw": r_draw, "fees": r_fees, "gap": r_gap,
            # `after_service` now names the closing cash BALANCE, which is what every caller
            # actually wanted -- the exit bridge in particular, which was crediting a single
            # period's residual as though it were the cash on the balance sheet at exit.
            "after_service": r_cash_close, "check": r_check}


# --- ratios -----------------------------------------------------------------------------

# Driver rows, in the order they read on a page: income statement, then balance sheet.
_RATIO_INPUT_ROWS = (
    ("revenue", "Revenue"),
    ("cogs", "Cost of revenue"),
    ("grossProfit", "Gross profit"),
    ("ebitda", "EBITDA"),
    ("operatingIncome", "Operating income (EBIT)"),
    ("interestExpense", "Interest expense"),
    ("pretaxIncome", "Pre-tax income"),
    ("taxExpense", "Income tax expense"),
    ("netIncome", "Net income"),
    ("assets", "Total assets"),
    ("currentAssets", "Current assets"),
    ("inventory", "Inventory"),
    ("receivables", "Accounts receivable"),
    ("payables", "Accounts payable"),
    ("currentLiabilities", "Current liabilities"),
    ("totalDebt", "Total debt"),
    ("cash", "Cash and equivalents"),
    ("equity", "Total equity"),
    # Prior-year balances, so a return ratio can divide a full year of income by an AVERAGE
    # balance rather than by the closing one. Apple's equity moved 62% in a single year on a live
    # probe -- on a closing denominator that understates ROE by about a quarter.
    ("capex", "Capital expenditure"),
    ("assetsPrior", "Total assets, prior year"),
    ("equityPrior", "Total equity, prior year"),
    ("totalDebtPrior", "Total debt, prior year"),
    ("cashPrior", "Cash and equivalents, prior year"),
)

# (key, label, format, needs, guard, formula). `formula` receives a resolver that turns a driver or
# an earlier ratio key into a cell reference in the column being written. Declared as data so a
# reader can check the arithmetic against a textbook without reading any layout code.
#
# `needs` is what makes a missing driver honest: a ratio whose inputs the filing does not provide
# is skipped entirely rather than computed against a blank cell treated as zero. A ratio may name
# an earlier ratio in `needs` -- ROIC needs NOPAT -- so the group is planned before it is written.
#
# `guard` names the single figure whose being zero makes the ratio meaningless, stated explicitly
# rather than parsed back out of the formula text: `receivables/revenue*365` ends in `*365`, and a
# guard inferred from the last division would test `revenue*365` instead of `revenue`.
_RATIO_GROUPS = (
    ("PROFITABILITY", (
        ("gross_margin", "Gross margin", "pct", ("grossProfit", "revenue"), "revenue",
         lambda r: f"{r('grossProfit')}/{r('revenue')}"),
        # Filers that report no gross profit line but do report cost of revenue: compute it,
        # rather than leaving a company with a perfectly derivable margin blank.
        ("gross_margin", "Gross margin", "pct", ("revenue", "cogs"), "revenue",
         lambda r: f"({r('revenue')}-{r('cogs')})/{r('revenue')}"),
        ("ebitda_margin", "EBITDA margin", "pct", ("ebitda", "revenue"), "revenue",
         lambda r: f"{r('ebitda')}/{r('revenue')}"),
        ("net_margin", "Net margin", "pct", ("netIncome", "revenue"), "revenue",
         lambda r: f"{r('netIncome')}/{r('revenue')}"),
        # A return ratio pairs a FLOW earned across the year with a STOCK measured at one
        # instant, so the denominator belongs on an AVERAGE balance. The average variants are
        # listed first and win wherever a prior-year balance exists; the period-end forms below
        # are the fallback, and their labels say so rather than leaving the reader to assume.
        ("roe", "Return on equity (ROE, average equity)", "pct",
         ("netIncome", "equity", "equityPrior"), "equity",
         lambda r: f"{r('netIncome')}/(({r('equity')}+{r('equityPrior')})/2)"),
        ("roe", "Return on equity (ROE, period-end equity)", "pct", ("netIncome", "equity"),
         "equity", lambda r: f"{r('netIncome')}/{r('equity')}"),
        ("roa", "Return on assets (ROA, average assets)", "pct",
         ("netIncome", "assets", "assetsPrior"), "assets",
         lambda r: f"{r('netIncome')}/(({r('assets')}+{r('assetsPrior')})/2)"),
        ("roa", "Return on assets (ROA, period-end assets)", "pct", ("netIncome", "assets"),
         "assets", lambda r: f"{r('netIncome')}/{r('assets')}"),
        # ROIC's intermediate steps are rows of their own. Folding them into one expression would
        # hide an effective tax rate that a reader has every reason to want to see.
        ("effective_tax", "Effective tax rate", "pct", ("taxExpense", "pretaxIncome"),
         "pretaxIncome", lambda r: f"{r('taxExpense')}/{r('pretaxIncome')}"),
        ("nopat", "NOPAT (EBIT x (1 - effective tax rate))", "money",
         ("operatingIncome", "effective_tax"), None,
         lambda r: f"{r('operatingIncome')}*(1-{r('effective_tax')})"),
        ("invested_capital", "Invested capital (debt + equity - cash)", "money",
         ("totalDebt", "equity", "cash"), None,
         lambda r: f"{r('totalDebt')}+{r('equity')}-{r('cash')}"),
        ("invested_capital_prior", "Invested capital, prior year", "money",
         ("totalDebtPrior", "equityPrior", "cashPrior"), None,
         lambda r: f"{r('totalDebtPrior')}+{r('equityPrior')}-{r('cashPrior')}"),
        ("roic", "Return on invested capital (ROIC, average capital)", "pct",
         ("nopat", "invested_capital", "invested_capital_prior"), "invested_capital",
         lambda r: f"{r('nopat')}/(({r('invested_capital')}+{r('invested_capital_prior')})/2)"),
        ("roic", "Return on invested capital (ROIC, period-end capital)", "pct",
         ("nopat", "invested_capital"), "invested_capital",
         lambda r: f"{r('nopat')}/{r('invested_capital')}"),
    )),
    ("LIQUIDITY", (
        ("current_ratio", "Current ratio", "x", ("currentAssets", "currentLiabilities"),
         "currentLiabilities", lambda r: f"{r('currentAssets')}/{r('currentLiabilities')}"),
        ("quick_ratio", "Quick ratio (excluding inventory)", "x",
         ("currentAssets", "inventory", "currentLiabilities"), "currentLiabilities",
         lambda r: f"({r('currentAssets')}-{r('inventory')})/{r('currentLiabilities')}"),
    )),
    ("LEVERAGE", (
        ("debt_ebitda", "Gross debt / EBITDA", "x", ("totalDebt", "ebitda"), "ebitda",
         lambda r: f"{r('totalDebt')}/{r('ebitda')}"),
        # NET leverage is the ratio every credit committee, every covenant and every rating
        # agency actually quotes. Gross alone reads a full turn or two higher for a cash-rich
        # issuer than the number in their own credit deck -- and `cash` was already a driver on
        # this sheet, used two rows above for invested capital.
        ("net_debt_ebitda", "Net debt / EBITDA", "x", ("totalDebt", "cash", "ebitda"), "ebitda",
         lambda r: f"({r('totalDebt')}-{r('cash')})/{r('ebitda')}"),
        ("debt_equity", "Debt / equity", "x", ("totalDebt", "equity"), "equity",
         lambda r: f"{r('totalDebt')}/{r('equity')}"),
        # A company with no debt reports no interest expense, so this guard fires in practice.
        # ABS on the denominator because filers tag interest expense with inconsistent sign: a
        # negatively-tagged expense produced a NEGATIVE coverage ratio, which is meaningless and
        # reads as a broken model rather than as a sign convention.
        ("interest_cover", "Interest coverage (EBIT / interest)", "x",
         ("operatingIncome", "interestExpense"), "interestExpense",
         lambda r: f"{r('operatingIncome')}/ABS({r('interestExpense')})"),
        # What a credit page leads with, and neither was here. EBITDA-less-capex coverage is the
        # cash test -- a capital-intensive borrower can cover interest comfortably on EBITDA and
        # not at all once it has funded its maintenance capex.
        ("ebitda_less_capex_cover", "EBITDA less capex / interest", "x",
         ("ebitda", "capex", "interestExpense"), "interestExpense",
         lambda r: f"({r('ebitda')}-ABS({r('capex')}))/ABS({r('interestExpense')})"),
        # Fixed-charge coverage: the test that actually binds in most middle-market and
        # sponsor-backed credits, because it charges the borrower for its amortisation and its
        # cash taxes rather than only its interest.
        ("fccr", "Fixed-charge coverage (EBITDA less capex and cash tax / interest)", "x",
         ("ebitda", "capex", "taxExpense", "interestExpense"), "interestExpense",
         lambda r: f"({r('ebitda')}-ABS({r('capex')})-ABS({r('taxExpense')}))"
                   f"/ABS({r('interestExpense')})"),
    )),
    ("EFFICIENCY", (
        ("dso", "Days sales outstanding (DSO)", "num", ("receivables", "revenue"), "revenue",
         lambda r: f"{r('receivables')}/{r('revenue')}*365"),
        ("dio", "Days inventory outstanding (DIO)", "num", ("inventory", "cogs"), "cogs",
         lambda r: f"{r('inventory')}/{r('cogs')}*365"),
        ("dpo", "Days payable outstanding (DPO)", "num", ("payables", "cogs"), "cogs",
         lambda r: f"{r('payables')}/{r('cogs')}*365"),
        ("ccc", "Cash conversion cycle (DSO + DIO - DPO)", "num", ("dso", "dio", "dpo"), None,
         lambda r: f"{r('dso')}+{r('dio')}-{r('dpo')}"),
    )),
    ("WORKING CAPITAL", (
        ("nwc", "Net working capital", "money", ("currentAssets", "currentLiabilities"), None,
         lambda r: f"{r('currentAssets')}-{r('currentLiabilities')}"),
    )),
)


def build_ratios(model: schema.ModelType, spec: dict) -> Workbook:
    """Ratio analysis: the supplied figures, then every ratio as a formula over them.

    Two rules keep it honest. A ratio whose drivers the filing does not provide is **omitted**, so
    the sheet never implies an analysis it could not perform -- banks report no cost of revenue and
    no classified balance sheet, and their margin and liquidity rows genuinely cannot exist. And
    every division is guarded, because a zero denominator is not hypothetical here: a company with
    no debt has no interest expense, and `EBIT/0` would render as `#DIV/0!` across the sheet.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    periods = list(spec.get("periods") or [])
    drivers = spec.get("drivers") or {}
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, LABEL_COL, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, LABEL_COL, spec, known=units or "USD millions")
    ws.cell(4, LABEL_COL, model.note).font = SUB_FONT

    head = 5
    ws.cell(head, LABEL_COL, "").fill = HEAD_FILL
    for i, label in enumerate(periods):
        cell = ws.cell(head, FIRST_DATA_COL + i, label)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(horizontal="right")

    rows: dict[str, int] = {}
    r = head + 1
    ws.cell(r, LABEL_COL, "AS FILED").font = SECTION_FONT
    r += 1
    for key, label in _RATIO_INPUT_ROWS:
        vals = drivers.get(key)
        if not isinstance(vals, list) or all(v is None for v in vals):
            continue
        ws.cell(r, LABEL_COL, label)
        for i, v in enumerate(vals[:len(periods)]):
            if _is_num(v):
                ws.cell(r, FIRST_DATA_COL + i, v).number_format = MONEY
        rows[key] = r
        r += 1

    for title, ratios in _RATIO_GROUPS:
        # Plan the group before writing it: a ratio may depend on an earlier ratio (ROIC on NOPAT,
        # the cash conversion cycle on DSO/DIO/DPO), so availability is checked against what this
        # group WILL contain, not only against the driver rows already on the sheet.
        planned: list[tuple] = []
        available = set(rows)
        for key, label, fmt, needs, guard, formula in ratios:
            if key in available or not all(n in available for n in needs):
                continue           # already satisfied by an earlier variant, or unavailable
            planned.append((key, label, fmt, guard, formula))
            available.add(key)
        if not planned:
            continue
        r += 1
        ws.cell(r, LABEL_COL, title).font = SECTION_FONT
        r += 1
        for key, label, _fmt, _guard, _formula in planned:
            ws.cell(r, LABEL_COL, label)
            rows[key] = r
            r += 1
        for key, _label, fmt, guard, formula in planned:
            for i in range(len(periods)):
                c = FIRST_DATA_COL + i
                ref = lambda k, c=c: f"{col(c)}{rows[k]}"  # noqa: E731
                cell = ws.cell(rows[key], c,
                               _guarded(formula(ref), ref(guard) if guard else None))
                cell.number_format = FMT.get(fmt, MONEY)

    ws.cell(r + 2, LABEL_COL, DISCLAIMER).font = SUB_FONT
    ws.cell(r + 3, LABEL_COL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    return wb


def _guarded(body: str, denominator: str | None) -> str:
    """Wrap a ratio so a zero denominator reads n/m instead of #DIV/0!.

    Not defensive padding: a company with no debt reports no interest expense and a services
    business reports no inventory, so zero denominators are ordinary here. `#DIV/0!` down a column
    reads as a broken model rather than as a ratio that does not apply.
    """
    if not denominator:
        return f"={body}"
    return f'=IF({denominator}=0,"n/m",{body})'


# --- LBO --------------------------------------------------------------------------------

# The operating projection. A valuation METHOD, like the DCF's bridge -- not a chart of accounts --
# so the rows are fixed while the revenue they build on is still the caller's own.
_LBO_PROJECTION = (
    ("revenue", "Revenue"),
    ("ebitda", "EBITDA"),
    ("da", "Less: D&A"),
    ("ebit", "EBIT"),
    ("interest", "Less: interest on opening debt"),
    ("pretax", "Pre-tax income"),
    ("tax", "Less: cash taxes"),
    ("capex", "Less: capital expenditure"),
    ("nwc", "Less: increase in net working capital"),
    ("cfads", "Cash available for debt service"),
)


def build_lbo(model: schema.ModelType, spec: dict) -> Workbook:
    """Sources and uses, an operating projection, the debt sweep, and the exit.

    Two things are deliberately NOT inputs, because letting a caller supply them would let the
    model assert something it has not shown:

      * **Sponsor equity is the plug** -- total uses less the debt raised. A typed equity cheque
        permits a sources-and-uses that does not balance, which is the first thing this block is
        supposed to prove.
      * **Returns are computed by Excel**, not here. MOIC is a formula over the exit equity and the
        entry cheque; IRR is `=IRR()` over the equity cash flow row.

    The whole model stays acyclic for the reason the debt schedule does: interest is charged on
    OPENING balances, so cash flow depends on the period before it rather than on itself. That is
    what lets every figure be reproduced instead of converged to.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)
    ws = sheet.ws
    a = sheet.assumption
    b = col(FIRST_DATA_COL)

    entry_col = FIRST_DATA_COL + sheet.n_hist - 1     # the column the entry revenue sits in
    hold = list(range(sheet.first_forecast_col, sheet.first_forecast_col + len(sheet.forecast)))
    rev_total = sheet.rows["revenue"]

    # --- sources and uses ----------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "SOURCES AND USES").font = SECTION_FONT
    sheet.cursor += 1
    r_entry_ebitda = _kv(sheet, "Entry EBITDA (entry revenue x margin)",
                         f"={col(entry_col)}{rev_total}*{a('ebitda_margin')}")
    r_price = _kv(sheet, "Purchase price / entry enterprise value",
                  f"={b}{r_entry_ebitda}*{a('entry_multiple')}", bold=True)
    r_fees = _kv(sheet, "Plus: transaction fees",
                 f"={b}{r_price}*{a('transaction_fee_pct')}")
    r_uses = _kv(sheet, "Total uses", f"={b}{r_price}+{b}{r_fees}", bold=True)

    tranches = sorted(spec.get("tranches") or [],
                      key=lambda t: (t.get("priority") if isinstance(t.get("priority"), int)
                                     else 99))
    src_rows = []
    for t in tranches:
        r = sheet.label_row(f"  {t.get('label')}")
        ws.cell(r, FIRST_DATA_COL, t.get("opening")).number_format = MONEY
        src_rows.append(r)
    r_debt = _kv(sheet, "Total debt raised",
                 "=" + "+".join(f"{b}{r}" for r in src_rows) if src_rows else "=0", bold=True)
    # The plug. Everything the debt does not fund, the sponsor writes a cheque for.
    r_equity = _kv(sheet, "Sponsor equity (the plug: total uses less debt raised)",
                   f"={b}{r_uses}-{b}{r_debt}", bold=True)
    _kv(sheet, "Check: sources less uses (must be 0)",
                     f"={b}{r_debt}+{b}{r_equity}-{b}{r_uses}")

    # --- operating projection ------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "OPERATING PROJECTION").font = SECTION_FONT
    sheet.cursor += 1
    proj: dict[str, int] = {}
    for key, label in _LBO_PROJECTION:
        proj[key] = sheet.label_row(label, TOTAL_FONT if key in ("ebitda", "cfads") else None)

    # --- debt schedule, sharing the standalone model's block -----------------------------
    debt = _write_debt_block(sheet, spec, hold, proj["cfads"],
                             opening_refs=[f"${b}${r}" for r in src_rows])

    # --- projection formulas (written now that the interest rows exist) ------------------
    for i, c in enumerate(hold):
        cl, prev = col(c), col(c - 1)
        base = f"{prev}{rev_total}" if i == 0 else f"{prev}{proj['revenue']}"
        _put(sheet, proj["revenue"], c, f"={base}*(1+{a('revenue_growth')})")
        _put(sheet, proj["ebitda"], c, f"={cl}{proj['revenue']}*{a('ebitda_margin')}")
        _put(sheet, proj["da"], c, f"=-{cl}{proj['revenue']}*{a('da_pct_revenue')}")
        _put(sheet, proj["ebit"], c, f"={cl}{proj['ebitda']}+{cl}{proj['da']}")
        _put(sheet, proj["interest"], c, f"=-{cl}{debt['interest']}")
        _put(sheet, proj["pretax"], c, f"={cl}{proj['ebit']}+{cl}{proj['interest']}")
        # Floored at zero: a loss year pays no cash tax, and a negative tax line would hand the
        # sponsor a refund the model has no basis for.
        _put(sheet, proj["tax"], c, f"=-MAX(0,{cl}{proj['pretax']})*{a('tax_rate')}")
        _put(sheet, proj["capex"], c, f"=-{cl}{proj['revenue']}*{a('capex_pct_revenue')}")
        _put(sheet, proj["nwc"], c,
             f"=-({cl}{proj['revenue']}-{base})*{a('nwc_pct_revenue')}")
        # Cash available for debt service is pre-interest: the sweep waterfall deducts interest
        # itself, and deducting it here as well would charge it twice.
        _put(sheet, proj["cfads"], c,
             f"={cl}{proj['ebitda']}+{cl}{proj['tax']}+{cl}{proj['capex']}+{cl}{proj['nwc']}")

    # --- exit and returns ----------------------------------------------------------------
    last = hold[-1]
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "EXIT AND RETURNS").font = SECTION_FONT
    sheet.cursor += 1
    r_exit_ebitda = _kv(sheet, "Exit-year EBITDA", f"={col(last)}{proj['ebitda']}")
    r_exit_ev = _kv(sheet, "Exit enterprise value (exit multiple x exit EBITDA)",
                    f"={b}{r_exit_ebitda}*{a('exit_multiple')}", bold=True)
    r_exit_debt = _kv(sheet, "Less: debt outstanding at exit", f"=-{col(last)}{debt['closing']}")
    r_exit_cash = _kv(sheet, "Plus: cash retained", f"={col(last)}{debt['after_service']}")
    r_exit_eq = _kv(sheet, "Equity value at exit",
                    f"={b}{r_exit_ev}+{b}{r_exit_debt}+{b}{r_exit_cash}", bold=True)
    _kv(sheet, "MOIC (multiple on invested capital)",
                 f"={b}{r_exit_eq}/{b}{r_equity}", bold=True, fmt=FMT["x"])

    # The equity cash flow: the cheque at entry, then nothing until the exit proceeds. Laid out
    # across the columns so IRR reads a range, and so a reader can see the shape of the investment.
    sheet.blank()
    r_ecf = sheet.label_row("Sponsor equity cash flow", TOTAL_FONT)
    _put(sheet, r_ecf, entry_col, f"=-{b}{r_equity}")
    for c in hold[:-1]:
        _put(sheet, r_ecf, c, "=0")
    _put(sheet, r_ecf, last, f"={b}{r_exit_eq}")
    _kv(sheet, "IRR over the equity cash flow",
                f"=IRR({col(entry_col)}{r_ecf}:{col(last)}{r_ecf})", bold=True,
                fmt=FMT["pct"])

    # Where the return came from. A single IRR hides whether the sponsor earned it by growing the
    # business, paying down debt, or simply selling at a higher multiple than it paid -- and those
    # are not equally repeatable, so an investment committee wants them separated.
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "VALUE CREATION").font = SECTION_FONT
    sheet.cursor += 1
    r_vc_growth = _kv(sheet, "  from EBITDA growth (at the entry multiple)",
                      f"=({b}{r_exit_ebitda}-{b}{r_entry_ebitda})*{a('entry_multiple')}")
    r_vc_mult = _kv(sheet, "  from multiple expansion (on exit EBITDA)",
                    f"={b}{r_exit_ebitda}*({a('exit_multiple')}-{a('entry_multiple')})")
    r_vc_debt = _kv(sheet, "  from debt paydown and retained cash",
                    f"=({b}{r_debt}-{col(last)}{debt['closing']})"
                    f"+{col(last)}{debt['after_service']}")
    # Fees are equity the sponsor put in and never gets back, so the bridge does not reconcile
    # without them -- and a value-creation bridge that does not add up is worse than none, because
    # it invites the reader to trust an attribution that is quietly missing a piece.
    r_vc_fees = _kv(sheet, "  less: transaction fees paid at entry", f"=-{b}{r_fees}")
    r_vc_total = _kv(sheet, "Total value created", "="
                     + "+".join(f"{b}{r}" for r in (r_vc_growth, r_vc_mult, r_vc_debt, r_vc_fees)),
                     bold=True)
    _kv(sheet, "Check: value created less (exit equity - sponsor equity) (must be 0)",
        f"={b}{r_vc_total}-({b}{r_exit_eq}-{b}{r_equity})")

    _footer(sheet)
    finish(wb)
    return wb


# --- precedent transactions -------------------------------------------------------------

# Column geometry. Deal facts first, then the multiples derived from them.
_PT_ACQ, _PT_TGT, _PT_DATE = 1, 2, 3
_PT_EV, _PT_REV, _PT_EBITDA, _PT_EBIT = 4, 5, 6, 7
_PT_OFFER, _PT_UNAFF = 8, 9
_PT_EVREV, _PT_EVEBITDA, _PT_EVEBIT, _PT_PREM = 10, 11, 12, 13
_PT_SOURCE = 14

_PT_HEADERS = ["Acquirer", "Target", "Announced", "Enterprise value", "Revenue", "EBITDA", "EBIT",
               "Offer / share", "Unaffected / share",
               "EV/Rev", "EV/EBITDA", "EV/EBIT", "Premium", "Source"]

# (column, key) for the supplied deal figures.
_PT_INPUTS = ((_PT_EV, "ev"), (_PT_REV, "revenue"), (_PT_EBITDA, "ebitda"), (_PT_EBIT, "ebit"),
              (_PT_OFFER, "offer_price"), (_PT_UNAFF, "unaffected_price"))

# (column, label, format) for the statistics rows.
_PT_STAT_COLS = ((_PT_EVREV, "EV/Rev", "x"), (_PT_EVEBITDA, "EV/EBITDA", "x"),
                 (_PT_EVEBIT, "EV/EBIT", "x"), (_PT_PREM, "Premium", "pct"))


def build_precedents(model: schema.ModelType, spec: dict) -> Workbook:
    """Transactions as rows, multiples as columns -- the comps layout applied to deals.

    The difference from comps is where the figures come from, and it is not a detail. Comps assembles
    itself from filings; a precedent set cannot, because a transaction's enterprise value lives in a
    press release rather than in a tagged fact. So every row carries the source it was given, printed
    on the sheet beside the multiple it produced, and the header says plainly that the deals are as
    supplied. A reader who cannot tell sourced figures from remembered ones has no way to weigh them.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    deals = spec.get("transactions") or []
    units = spec.get("units") or ""
    target = spec.get("target") or ""

    ws.cell(1, _PT_ACQ, f"{model.title}{' -- ' + target if target else ''}").font = TITLE_FONT
    _units_row(ws, _PT_ACQ, spec)
    if units:
        ws.cell(2, _PT_ACQ, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _PT_ACQ, model.note).font = SUB_FONT

    head = 5
    for i, h in enumerate(_PT_HEADERS, start=1):
        cell = ws.cell(head, i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(horizontal="left" if i <= 3 or i == _PT_SOURCE else "right")

    first = head + 1
    for i, d in enumerate(deals):
        r = first + i
        ws.cell(r, _PT_ACQ, str(d.get("acquirer") or ""))
        ws.cell(r, _PT_TGT, str(d.get("target") or ""))
        ws.cell(r, _PT_DATE, str(d.get("date") or ""))
        have = {}
        for c, key in _PT_INPUTS:
            v = d.get(key)
            have[key] = _is_num(v)
            if have[key]:
                ws.cell(r, c, v).number_format = MONEY
        # The source travels with the figures, not in a footnote. An unsourced row is refused in
        # validation, so anything here has at least been claimed.
        ws.cell(r, _PT_SOURCE, str(d.get("source") or ""))

        def pos(key):
            v = d.get(key)
            return _is_num(v) and v > 0

        ev = f"{col(_PT_EV)}{r}"
        _mult(ws, r, _PT_EVREV, have["ev"] and pos("revenue"), f"={ev}/{col(_PT_REV)}{r}")
        _mult(ws, r, _PT_EVEBITDA, have["ev"] and pos("ebitda"), f"={ev}/{col(_PT_EBITDA)}{r}")
        _mult(ws, r, _PT_EVEBIT, have["ev"] and pos("ebit"), f"={ev}/{col(_PT_EBIT)}{r}")
        # The control premium: what the acquirer paid over where the shares traded before the deal
        # leaked. Only meaningful with both prices, and only for a public target.
        _mult(ws, r, _PT_PREM, pos("offer_price") and pos("unaffected_price"),
              f"={col(_PT_OFFER)}{r}/{col(_PT_UNAFF)}{r}-1", fmt="pct")
    last = first + len(deals) - 1

    stat_rows = {}
    r = last + 2
    ws.cell(r - 1, _PT_ACQ, "STATISTICS (over the transactions supplied)").font = SUB_FONT
    for i, (label, fn) in enumerate(_COMPS_STATS):
        rr = r + i
        ws.cell(rr, _PT_ACQ, label).font = TOTAL_FONT
        stat_rows[fn] = rr
        for c, _h, fmt in _PT_STAT_COLS:
            cell = ws.cell(rr, c, f"={fn}({col(c)}{first}:{col(c)}{last})")
            cell.number_format = FMT.get(fmt, MONEY)
            cell.font = TOTAL_FONT
            if i == 0:
                cell.border = TOP_BORDER
    r += len(_COMPS_STATS)

    tm = spec.get("target_metrics") or {}
    if tm:
        r = _precedent_implied(ws, tm, stat_rows["MEDIAN"], r + 1, target)

    ws.cell(r + 1, _PT_ACQ,
            "The transactions above are AS SUPPLIED. The terminal cannot source deal multiples from "
            "filings, so each row states where its figures came from.").font = SUB_FONT
    ws.cell(r + 2, _PT_ACQ, DISCLAIMER).font = SUB_FONT
    ws.cell(r + 3, _PT_ACQ, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    for i in range(1, _PT_SOURCE + 1):
        ws.column_dimensions[col(i)].width = 30 if i in (1, 2, _PT_SOURCE) else 14
    return wb


def _precedent_implied(ws, tm: dict, median_row: int, r: int, target: str) -> int:
    """What the median deal implies for the target, on each metric it has."""
    ws.cell(r, _PT_ACQ, f"IMPLIED VALUE{' -- ' + target if target else ''} "
                        f"(median transaction multiple x the target's metric)").font = SECTION_FONT
    r += 1
    b = col(2)
    rows = {}
    for key, label in (("revenue", "Target revenue"), ("ebitda", "Target EBITDA"),
                       ("ebit", "Target EBIT"), ("net_debt", "Target net debt"),
                       ("shares", "Target shares"), ("unaffected_price", "Target price")):
        if _is_num(tm.get(key)):
            ws.cell(r, _PT_ACQ, label)
            ws.cell(r, 2, tm[key]).number_format = (FMT["num"] if key == "shares" else MONEY)
            rows[key] = r
            r += 1

    for mult_col, label, metric in ((_PT_EVEBITDA, "EV/EBITDA", "ebitda"),
                                    (_PT_EVREV, "EV/Revenue", "revenue"),
                                    (_PT_EVEBIT, "EV/EBIT", "ebit")):
        if metric not in rows:
            continue
        ev_row = r
        ws.cell(r, _PT_ACQ, f"{label}: implied enterprise value")
        ws.cell(r, 2, f"={col(mult_col)}{median_row}*{b}{rows[metric]}").number_format = MONEY
        r += 1
        if "net_debt" in rows:
            ws.cell(r, _PT_ACQ, "  less net debt -> implied equity")
            ws.cell(r, 2, f"={b}{ev_row}-{b}{rows['net_debt']}").number_format = MONEY
            eq_row = r
            r += 1
            if "shares" in rows:
                cell = ws.cell(r, _PT_ACQ, "  implied value / share")
                cell.font = TOTAL_FONT
                vc = ws.cell(r, 2, f"={b}{eq_row}/{b}{rows['shares']}")
                vc.number_format, vc.font = "#,##0.00", TOTAL_FONT
                r += 1
        r += 1

    # The premium route is a separate answer, not an average with the multiples: it values the shares
    # off where they actually trade, which is a different claim from a multiple on earnings.
    if "unaffected_price" in rows:
        cell = ws.cell(r, _PT_ACQ, "Premium route: implied value / share "
                                   "(target price x (1 + median premium))")
        cell.font = TOTAL_FONT
        vc = ws.cell(r, 2, f"={b}{rows['unaffected_price']}*(1+{col(_PT_PREM)}{median_row})")
        vc.number_format, vc.font = "#,##0.00", TOTAL_FONT
        r += 1
    return r


# --- merger / accretion-dilution --------------------------------------------------------

def build_merger(model: schema.ModelType, spec: dict) -> Workbook:
    """Pro-forma EPS against the acquirer standalone: is the deal accretive or dilutive?

    The consideration mix is the spine of it. Cash costs foregone interest, new debt costs real
    interest, and stock costs shares -- three different ways to pay, each diluting something
    different, which is exactly why a deal can be accretive on one mix and dilutive on another. The
    sheet proves the mix sums to 1 rather than assuming it.

    It also solves for the synergies that would make the deal EPS-neutral. That number is usually
    more informative than the accretion itself: "this needs 180m of synergies to break even" is a
    claim someone can test against the business, where "3.4% accretive" invites agreement.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    ws = sheet.ws
    a = sheet.assumption
    b = col(FIRST_DATA_COL)
    acq = spec.get("acquirer") or {}
    tgt = spec.get("target") or {}

    def party_block(title: str, party: dict) -> dict:
        sheet.blank()
        ws.cell(sheet.cursor, LABEL_COL, f"{title}: {party.get('name') or ''}").font = SECTION_FONT
        sheet.cursor += 1
        rows = {}
        for key, label, fmt in (("net_income", "  Net income", MONEY),
                                ("pretax_income", "  Pre-tax income", MONEY),
                                ("shares", "  Shares outstanding", FMT["num"]),
                                ("price", "  Share price", "#,##0.00")):
            if _is_num(party.get(key)):
                r = sheet.label_row(label)
                ws.cell(r, FIRST_DATA_COL, party[key]).number_format = fmt
                rows[key] = r
        return rows

    ar = party_block("ACQUIRER", acq)
    tr = party_block("TARGET", tgt)

    # --- the offer ---------------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "THE OFFER").font = SECTION_FONT
    sheet.cursor += 1
    r_price = _kv(sheet, "Purchase price for the equity (offer x target shares)",
                  f"={a('offer_price')}*{b}{tr['shares']}", bold=True)
    r_prem = None
    if "price" in tr:
        r_prem = _kv(sheet, "Premium to the target's share price",
                     f"={a('offer_price')}/{b}{tr['price']}-1", fmt=FMT["pct"])
    r_fees = _kv(sheet, "Transaction fees",
                 f"={b}{r_price}*{a('transaction_fee_pct')}"
                 if _is_num((spec.get('assumptions') or {}).get('transaction_fee_pct')) else "=0")

    # --- how it is paid for ------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "CONSIDERATION").font = SECTION_FONT
    sheet.cursor += 1
    r_cash = _kv(sheet, "  Cash", f"={b}{r_price}*{a('cash_pct')}")
    r_stock = _kv(sheet, "  Stock", f"={b}{r_price}*{a('stock_pct')}")
    r_newdebt = _kv(sheet, "  New debt", f"={b}{r_price}*{a('debt_pct')}")
    _kv(sheet, "Check: consideration less purchase price (must be 0)",
        f"={b}{r_cash}+{b}{r_stock}+{b}{r_newdebt}-{b}{r_price}")
    # Stock is issued at the acquirer's own price, so a higher-rated acquirer dilutes itself less
    # for the same cheque -- the reason stock deals favour the more expensive buyer.
    r_newsh = _kv(sheet, "New shares issued (stock consideration / acquirer price)",
                  f"={b}{r_stock}/{b}{ar['price']}", fmt=FMT["num"])
    r_pfsh = _kv(sheet, "Pro-forma shares outstanding",
                 f"={b}{ar['shares']}+{b}{r_newsh}", bold=True, fmt=FMT["num"])

    # --- what the price actually buys ----------------------------------------------------
    # Optional as a block: with no target book equity there is nothing to allocate against, so no
    # goodwill is claimed rather than a plausible-looking wrong one shown.
    asm = spec.get("assumptions") or {}
    r_amort = None
    r_ppa = None
    if _is_num(tgt.get("book_equity")):
        sheet.blank()
        ws.cell(sheet.cursor, LABEL_COL, "PURCHASE PRICE ALLOCATION").font = SECTION_FONT
        sheet.cursor += 1
        r_bv = sheet.label_row("  Target book equity acquired")
        ws.cell(r_bv, FIRST_DATA_COL, tgt["book_equity"]).number_format = MONEY
        r_excess = _kv(sheet, "Excess of purchase price over book value",
                       f"={b}{r_price}-{b}{r_bv}")
        r_wu = _kv(sheet, "  Write-up of tangible assets to fair value",
                   f"={a('asset_writeup')}" if _is_num(asm.get("asset_writeup")) else "=0")
        r_intan = _kv(sheet, "  Identified intangible assets",
                      f"={a('intangibles')}" if _is_num(asm.get("intangibles")) else "=0")
        # Fair-value step-ups are not deductible, so they carry a deferred tax liability that
        # increases goodwill. Leaving it out understates goodwill by the tax on every write-up.
        r_dtl = _kv(sheet, "  Less: deferred tax on the step-up",
                    f"=-({b}{r_wu}+{b}{r_intan})*{a('tax_rate')}")
        r_gw = _kv(sheet, "Goodwill created",
                   f"={b}{r_excess}-{b}{r_wu}-{b}{r_intan}-{b}{r_dtl}", bold=True)
        _kv(sheet, "Check: allocation less purchase price (must be 0)",
            f"={b}{r_bv}+{b}{r_wu}+{b}{r_intan}+{b}{r_dtl}+{b}{r_gw}-{b}{r_price}")
        r_ppa = (r_gw, r_wu, r_intan, r_dtl, r_bv)
        # The link that makes this more than a memo. New intangibles amortise, and that charge is
        # real against pro-forma earnings -- omitting it makes every deal with meaningful
        # intangibles look more accretive than it is.
        if _is_num(asm.get("intangibles")) and _is_num(asm.get("intangible_life")):
            r_amort = _kv(sheet, "Annual amortisation of the new intangibles",
                          f"={b}{r_intan}/{a('intangible_life')}")

    # --- pro-forma earnings ------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "PRO-FORMA EARNINGS").font = SECTION_FONT
    sheet.cursor += 1
    # Start from the two companies' REPORTED net income, and tax only the DEAL ADJUSTMENTS.
    #
    # This block used to add the two PRE-TAX incomes and apply one `tax_rate` to the total, while
    # the standalone EPS it is compared against used the acquirer's actual reported net income.
    # That silently re-taxes the acquirer's own earnings at an assumed rate, so the "accretion"
    # partly measures a tax-rate change rather than the deal. It is not a rounding item and it can
    # flip the sign: an acquirer earning 500 on 700 pre-tax (28.6% effective) against a 21%
    # assumption reported 13.05% accretion where the truth was 3.45%.
    #
    # Each side keeps its own effective rate by construction, because each side's reported net
    # income already embeds it. Only the adjustments -- synergies, interest, foregone interest,
    # amortisation -- are new income or expense, so only they are taxed.
    r_combined = _kv(sheet, "Combined net income (as reported, both sides)",
                     f"={b}{ar['net_income']}+{b}{tr['net_income']}")

    ws.cell(sheet.cursor, LABEL_COL, "  Deal adjustments, pre-tax").font = SUB_FONT
    sheet.cursor += 1
    r_syn = _kv(sheet, "  Plus: pre-tax synergies", f"={a('synergies')}"
                if _is_num((spec.get('assumptions') or {}).get('synergies')) else "=0")
    r_int = _kv(sheet, "  Less: interest on new debt",
                f"=-{b}{r_newdebt}*{a('cost_of_debt')}")
    # The cost of paying cash. Easy to leave out, and leaving it out makes every cash deal look
    # better than it is -- the acquirer gives up the return it was earning on that balance.
    r_foregone = _kv(sheet, "  Less: interest foregone on cash used",
                     f"=-{b}{r_cash}*{a('interest_on_cash')}")
    r_amort_exp = None
    if r_amort is not None:
        r_amort_exp = _kv(sheet, "  Less: amortisation of acquired intangibles",
                          f"=-{b}{r_amort}")
    adj_terms = f"{b}{r_syn}+{b}{r_int}+{b}{r_foregone}"
    if r_amort_exp is not None:
        adj_terms += f"+{b}{r_amort_exp}"
    r_adj = _kv(sheet, "Total deal adjustments, pre-tax", f"={adj_terms}")
    r_adj_tax = _kv(sheet, "Less: tax on the adjustments",
                    f"=-{b}{r_adj}*{a('tax_rate')}")

    # Transaction fees sit BELOW the tax line, not inside the adjustments. They are expensed under
    # ASC 805, but advisory and equity-issuance costs are largely non-deductible facilitative
    # costs, so giving them a full tax shield -- which the old ordering did -- overstates earnings.
    r_fees_exp = _kv(sheet, "Less: transaction fees expensed (not tax-effected)",
                     f"=-{b}{r_fees}")
    r_pfni = _kv(sheet, "Pro-forma net income",
                 f"={b}{r_combined}+{b}{r_adj}+{b}{r_adj_tax}+{b}{r_fees_exp}", bold=True)
    # Kept for the breakeven solve below, which works in pre-tax terms.
    # --- the answer --------------------------------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "ACCRETION / (DILUTION)").font = SECTION_FONT
    sheet.cursor += 1
    r_sa_eps = _kv(sheet, "Acquirer standalone EPS",
                   f"={b}{ar['net_income']}/{b}{ar['shares']}", fmt="#,##0.00")

    # Both bases, side by side. "Dilutive by 4% before synergies, accretive by 3% with 200 of
    # run-rate" is the entire conversation, and a headline that silently includes synergies invites
    # a reader to quote it as though the deal works unconditionally.
    r_pf_eps_pre = _kv(sheet, "Pro-forma EPS, before synergies",
                       f"=({b}{r_pfni}-{b}{r_syn}*(1-{a('tax_rate')}))/{b}{r_pfsh}",
                       fmt="#,##0.00")
    _kv(sheet, "Accretion / (dilution) %, before synergies",
        f"={b}{r_pf_eps_pre}/{b}{r_sa_eps}-1", fmt=FMT["pct"])
    r_pf_eps = _kv(sheet, "Pro-forma EPS, with synergies", f"={b}{r_pfni}/{b}{r_pfsh}",
                   bold=True, fmt="#,##0.00")
    _kv(sheet, "Accretion / (dilution) per share", f"={b}{r_pf_eps}-{b}{r_sa_eps}",
        fmt="#,##0.00")
    _kv(sheet, "Accretion / (dilution) %", f"={b}{r_pf_eps}/{b}{r_sa_eps}-1", bold=True,
        fmt=FMT["pct"])

    # --- what it would take to break even ----------------------------------------------
    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "BREAKEVEN").font = SECTION_FONT
    sheet.cursor += 1
    # Solve pro-forma EPS = standalone EPS for the synergies, through the corrected tax treatment.
    #
    #   pro-forma NI = combined NI + adjustments x (1 - t) - fees
    # so for EPS neutrality:
    #   adjustments = (standalone EPS x pro-forma shares - combined NI + fees) / (1 - t)
    # and the synergies needed are that, less the adjustments the deal already produces excluding
    # whatever synergies were assumed.
    r_req = _kv(sheet, "Net income needed for EPS neutrality",
                f"={b}{r_sa_eps}*{b}{r_pfsh}")
    r_req_adj = _kv(sheet, "Pre-tax adjustments needed to get there",
                    f"=({b}{r_req}-{b}{r_combined}-{b}{r_fees_exp})/(1-{a('tax_rate')})")
    _kv(sheet, "Synergies required to break even",
        f"={b}{r_req_adj}-{b}{r_adj}+{b}{r_syn}", bold=True)

    # --- pro-forma combined balance sheet --------------------------------------------------
    # Needs both sides' totals AND the allocation, since goodwill and the deferred tax are what
    # make the two halves meet. Absent any of them the block does not appear, rather than a
    # balance sheet that balances only because something was plugged.
    if r_ppa is not None and all(_is_num(p.get(k)) for p in (acq, tgt)
                                 for k in ("assets", "liabilities")):
        r_gw, r_wu, r_intan, r_dtl, r_bv = r_ppa
        sheet.blank()
        ws.cell(sheet.cursor, LABEL_COL, "PRO-FORMA BALANCE SHEET").font = SECTION_FONT
        sheet.cursor += 1

        rows_bs = {}
        for side, party in (("acquirer", acq), ("target", tgt)):
            for key, label in (("assets", "  Total assets"), ("liabilities", "  Total liabilities")):
                r = sheet.label_row(f"{party.get('name') or side}{label}")
                ws.cell(r, FIRST_DATA_COL, party[key]).number_format = MONEY
                rows_bs[f"{side}_{key}"] = r
        r_aeq = _kv(sheet, "Acquirer equity (assets less liabilities)",
                    f"={b}{rows_bs['acquirer_assets']}-{b}{rows_bs['acquirer_liabilities']}")
        # The target's own equity is not carried forward -- it is replaced by what was paid for
        # it. Proving it ties to the book equity used in the allocation stops the two halves of
        # this sheet quietly describing different companies.
        _kv(sheet, "Check: target equity less the book equity allocated (must be 0)",
            f"={b}{rows_bs['target_assets']}-{b}{rows_bs['target_liabilities']}-{b}{r_bv}")

        # Fees are paid in cash but only cost equity net of the tax relief, and the difference is
        # a deferred tax asset. Netting both sides to the after-tax number is the same balance
        # sheet with one row instead of two, and it keeps the identity exact.
        r_fees_net = _kv(sheet, "Transaction fees, net of tax",
                         f"=-{b}{r_fees}*(1-{a('tax_rate')})")
        r_pf_assets = _kv(
            sheet, "Pro-forma total assets",
            f"={b}{rows_bs['acquirer_assets']}+{b}{rows_bs['target_assets']}"
            f"+{b}{r_wu}+{b}{r_intan}+{b}{r_gw}-{b}{r_cash}+{b}{r_fees_net}", bold=True)
        r_pf_liab = _kv(
            sheet, "Pro-forma total liabilities",
            f"={b}{rows_bs['acquirer_liabilities']}+{b}{rows_bs['target_liabilities']}"
            f"+{b}{r_newdebt}-{b}{r_dtl}", bold=True)
        r_pf_eq = _kv(sheet, "Pro-forma equity",
                      f"={b}{r_aeq}+{b}{r_stock}+{b}{r_fees_net}", bold=True)
        _kv(sheet, "Check: assets less liabilities and equity (must be 0)",
            f"={b}{r_pf_assets}-{b}{r_pf_liab}-{b}{r_pf_eq}")

    _ = r_prem  # laid out for the reader; nothing downstream needs it
    _footer(sheet)
    finish(wb)
    return wb


# --- sum of the parts ---------------------------------------------------------------------

_SOTP_NAME, _SOTP_METRIC, _SOTP_VALUE, _SOTP_MULT, _SOTP_EV, _SOTP_PCT = range(1, 7)
_SOTP_BASIS, _SOTP_SRC = 7, 8
_SOTP_HEADERS = ["Segment", "Metric", "Metric value", "Multiple", "Segment value",
                 "% of total", "Basis", "Source"]

# Metrics whose multiple produces an EQUITY value rather than an enterprise value. A segment on
# one of these must not be charged consolidated net debt a second time.
_SOTP_EQUITY_METRICS = re.compile(
    r"net income|earnings|p/e\b|book value|p/b\b|nav|equity|market value|dividend", re.I)


def _sotp_is_equity(segment: dict) -> bool:
    """Whether this segment's multiple yields equity value.

    Read off the metric the caller named, unless they say outright. `basis: 'equity'` is the
    explicit escape hatch, because no keyword list covers every way a desk labels a captive
    finance arm.
    """
    stated = str(segment.get("basis") or "").strip().lower()
    if stated in ("equity", "enterprise"):
        return stated == "equity"
    return bool(_SOTP_EQUITY_METRICS.search(str(segment.get("metric") or "")))


def build_sotp(model: schema.ModelType, spec: dict) -> Workbook:
    """Each business valued on its own metric and multiple, then summed.

    Two things this gets right that a naive version does not:

    A **negative segment is carried, not dropped.** Corporate overhead with negative EBITDA is
    ordinary in a sum-of-the-parts, and it reduces the total. Dropping it -- or refusing it in
    validation and pushing the user to omit the line -- would overstate the company by exactly the
    cost they were trying to disclose.

    The **share of total is computed against the sum**, so a reader can see which business is
    actually carrying the valuation. A sum-of-the-parts where one segment is 80% of the value is a
    different argument from one where four segments each contribute a quarter, and the table should
    make that visible rather than leaving it to be worked out.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    segments = spec.get("segments") or []
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, _SOTP_NAME, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, _SOTP_NAME, spec)
    if units:
        ws.cell(2, _SOTP_NAME, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _SOTP_NAME, model.note).font = SUB_FONT

    # The assumptions sit above the table so the per-share bridge can reference them absolutely.
    sheet_rows = {}
    r = 5
    ws.cell(r, _SOTP_NAME, "ASSUMPTIONS").font = HEAD_FONT
    ws.cell(r, _SOTP_NAME).fill = HEAD_FILL
    ws.cell(r, 2).fill = HEAD_FILL
    # This template lays out its own assumption block, so it has to opt into cases explicitly --
    # see builder.Cases. Without this a validated scenario spec built a workbook with no cases in
    # it and nothing on the sheet or in the reply said so.
    cases = Cases(ws, spec.get("scenarios"))
    cases.header(r)
    r += 1
    if cases.on:
        cases.selector_row(r)
        r += 1
    assumptions = spec.get("assumptions") or {}
    for key, label, fmt in (("net_debt", "Net debt", MONEY),
                            ("shares_outstanding", "Shares outstanding", FMT["num"]),
                            ("conglomerate_discount", "Conglomerate discount", FMT["pct"])):
        if _is_num(assumptions.get(key)):
            ws.cell(r, _SOTP_NAME, label)
            cases.put(r, key, assumptions[key], fmt)
            sheet_rows[key] = r
            r += 1

    head = r + 1
    for i, h in enumerate(_SOTP_HEADERS, start=1):
        cell = ws.cell(head, i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(
            horizontal="left" if i in (_SOTP_NAME, _SOTP_METRIC, _SOTP_SRC) else "right")

    first = head + 1
    for i, s in enumerate(segments):
        rr = first + i
        ws.cell(rr, _SOTP_NAME, str(s.get("name") or ""))
        ws.cell(rr, _SOTP_METRIC, str(s.get("metric") or "EBITDA"))
        ws.cell(rr, _SOTP_VALUE, s.get("value")).number_format = MONEY
        ws.cell(rr, _SOTP_MULT, s.get("multiple")).number_format = FMT["x"]
        ws.cell(rr, _SOTP_EV,
                f"={col(_SOTP_VALUE)}{rr}*{col(_SOTP_MULT)}{rr}").number_format = MONEY
        # A conglomerate SOTP almost always contains a segment valued on an EQUITY metric -- a
        # captive finance arm at P/E, an insurance sub at P/BV, a listed stake at market. Summing
        # that into "enterprise value" and then deducting consolidated net debt charges the
        # segment's leverage twice, and finance arms are the most levered piece of the group. The
        # comps sheet already makes this distinction via `ev_based`; SOTP had no equivalent.
        ws.cell(rr, _SOTP_BASIS, "equity" if _sotp_is_equity(s) else "enterprise")
        ws.cell(rr, _SOTP_SRC, str(s.get("source") or ""))
    last = first + len(segments) - 1
    ev_rows = [first + i for i, s in enumerate(segments) if not _sotp_is_equity(s)]
    eq_rows = [first + i for i, s in enumerate(segments) if _sotp_is_equity(s)]

    r = last + 1
    ws.cell(r, _SOTP_NAME, "Total segment value").font = TOTAL_FONT
    total_ev = r
    cell = ws.cell(r, _SOTP_EV, f"=SUM({col(_SOTP_EV)}{first}:{col(_SOTP_EV)}{last})")
    cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOP_BORDER

    # Written after the total exists, since each share is measured against it.
    for i in range(len(segments)):
        rr = first + i
        pct = ws.cell(rr, _SOTP_PCT,
                      f"={col(_SOTP_EV)}{rr}/{col(_SOTP_EV)}{total_ev}")
        pct.number_format = FMT["pct"]

    b = col(2)
    r += 2
    ws.cell(r, _SOTP_NAME, "TO EQUITY").font = SECTION_FONT
    r += 1

    # Net debt comes off the ENTERPRISE-value segments only. An equity-metric segment already
    # nets its own leverage, so charging it consolidated net debt too double-counts the most
    # levered piece of the group.
    def total_of(rows):
        return "+".join(f"{col(_SOTP_EV)}{x}" for x in rows) if rows else "0"

    if eq_rows:
        ws.cell(r, _SOTP_NAME, "Segments valued on an enterprise metric")
        ws.cell(r, 2, f"={total_of(ev_rows)}").number_format = MONEY
        ev_sub = r
        r += 1
        ws.cell(r, _SOTP_NAME, "Segments valued on an equity metric (net debt already inside)")
        ws.cell(r, 2, f"={total_of(eq_rows)}").number_format = MONEY
        eq_sub = r
        r += 1
    else:
        ev_sub, eq_sub = None, None

    ev_base = f"{b}{ev_sub}" if ev_sub else f"{col(_SOTP_EV)}{total_ev}"
    if "net_debt" in sheet_rows:
        ws.cell(r, _SOTP_NAME, "Less: net debt")
        ws.cell(r, 2, f"=-{b}{sheet_rows['net_debt']}").number_format = MONEY
        nd_row = r
        r += 1
        ws.cell(r, _SOTP_NAME, "Net asset value before any discount").font = TOTAL_FONT
        cell = ws.cell(r, 2, f"={ev_base}+{b}{nd_row}"
                             + (f"+{b}{eq_sub}" if eq_sub else ""))
        cell.number_format, cell.font = MONEY, TOTAL_FONT
        prior = f"{b}{r}"
        nav_row = r
        r += 1
    else:
        prior = ev_base if not eq_sub else f"{ev_base}+{b}{eq_sub}"
        nav_row = None

    eq_row = nav_row
    # THE DISCOUNT APPLIES TO NAV, NOT TO ENTERPRISE VALUE. A holdco or conglomerate discount is
    # a discount to net asset value; taking it off EV first and then deducting the full net debt
    # is materially more aggressive. On EV 1,000, net debt 200 and a 10% discount that is 700
    # against the conventional 720, always understating equity, and it was never labelled as a
    # choice.
    if "conglomerate_discount" in sheet_rows and nav_row:
        ws.cell(r, _SOTP_NAME, "Less: conglomerate discount (applied to NAV)")
        ws.cell(r, 2, f"=-{prior}*{b}{sheet_rows['conglomerate_discount']}"
                ).number_format = MONEY
        disc_row = r
        r += 1
        ws.cell(r, _SOTP_NAME, "Equity value after discount").font = TOTAL_FONT
        cell = ws.cell(r, 2, f"={prior}+{b}{disc_row}")
        cell.number_format, cell.font = MONEY, TOTAL_FONT
        eq_row = r
        r += 1

    if eq_row and "shares_outstanding" in sheet_rows:
        ws.cell(r, _SOTP_NAME, "Implied value per share").font = TOTAL_FONT
        cell = ws.cell(r, 2, f"={b}{eq_row}/{b}{sheet_rows['shares_outstanding']}")
        cell.number_format, cell.font = "#,##0.00", TOTAL_FONT
        r += 1

    ws.cell(r + 1, _SOTP_NAME,
            "Segment figures above are AS SUPPLIED. The terminal cannot read segment financials "
            "out of filings reliably, so each segment states its source.").font = SUB_FONT
    ws.cell(r + 2, _SOTP_NAME, DISCLAIMER).font = SUB_FONT
    ws.cell(r + 3, _SOTP_NAME, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    # The label column keeps whatever `finish` sized it to from its own contents -- pinning it to
    # a fixed width here undid that and truncated the longer bridge rows.
    for i, width in ((_SOTP_METRIC, 14), (_SOTP_BASIS, 12), (_SOTP_SRC, 34)):
        ws.column_dimensions[col(i)].width = width
    return wb


# --- credit capacity ----------------------------------------------------------------------

def build_credit_capacity(model: schema.ModelType, spec: dict) -> Workbook:
    """How much more the company could borrow before it trips a covenant.

    Both tests are computed and the **tighter one binds**. That is the whole model: a company with
    room on leverage but none on interest coverage can borrow nothing, and reporting the leverage
    answer alone would be confidently wrong in the direction that gets people into trouble.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    ws = sheet.ws
    a = sheet.assumption
    b = col(FIRST_DATA_COL)

    asm = spec.get("assumptions") or {}
    # The agreement's definitions, not this model's assumptions. Both default to the conservative
    # reading, and the sheet names which was used so a reader can check it against the document.
    net_basis = asm.get("leverage_on_net_debt")
    net_basis = True if net_basis is None else bool(net_basis)
    cover_on_ebitda = bool(asm.get("coverage_on_ebitda"))
    cover_metric = a("ebitda") if cover_on_ebitda else a("ebit")
    cover_name = "EBITDA" if cover_on_ebitda else "EBIT"

    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "COVENANT DEFINITIONS USED").font = SECTION_FONT
    sheet.cursor += 1
    ws.cell(sheet.label_row("  Leverage tested on"), FIRST_DATA_COL,
            "net debt" if net_basis else "total debt").font = SUB_FONT
    ws.cell(sheet.label_row("  Coverage tested on"), FIRST_DATA_COL,
            f"{cover_name} / interest").font = SUB_FONT

    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "WHERE THE COVENANTS STAND TODAY").font = SECTION_FONT
    sheet.cursor += 1
    if not net_basis:
        r_netdebt = _kv(sheet, "Total debt (the covenant does not permit netting)",
                        f"={a('existing_debt')}")
    elif _is_num(asm.get("max_cash_netting")):
        # Netting was unconditional. Where an agreement permits it at all it usually caps it, and
        # applying uncapped netting to a capped covenant overstates capacity by the excess cash.
        r_netdebt = _kv(sheet, "Net debt (cash netted, up to the covenant cap)",
                        f"={a('existing_debt')}-MIN({a('cash')},{a('max_cash_netting')})")
    else:
        r_netdebt = _kv(sheet, "Net debt (existing debt less cash)",
                        f"={a('existing_debt')}-{a('cash')}")
    # Guarded, like the ratio sheet. A debt-free company reports no interest expense -- and "how
    # much more can we borrow?" is exactly the question such a company asks -- so zero here is
    # ordinary, not exotic. Unguarded it put #DIV/0! in three cells and propagated into the
    # binding-covenant and total-debt rows.
    r_lev = _kv(sheet, "Net debt / EBITDA",
                _guarded(f"{b}{r_netdebt}/{a('ebitda')}", a('ebitda')), fmt=FMT["x"])
    r_cov = _kv(sheet, f"{cover_name} / interest",
                _guarded(f"{cover_metric}/{a('existing_interest')}", a('existing_interest')),
                fmt=FMT["x"])
    _kv(sheet, "Headroom on the leverage covenant (turns)",
        _guarded(f"{a('max_leverage')}-{b}{r_lev}", a('ebitda')), fmt=FMT["x"])
    _kv(sheet, "Headroom on the coverage covenant (turns)",
        _guarded(f"{b}{r_cov}-{a('min_coverage')}", a('existing_interest')), fmt=FMT["x"])

    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "CAPACITY UNDER EACH TEST").font = SECTION_FONT
    sheet.cursor += 1
    # Leverage: net debt may reach cap x EBITDA, so the incremental amount is that less what is
    # already drawn.
    r_maxlev = _kv(sheet, f"Maximum {'net' if net_basis else 'total'} debt at the leverage "
                          f"covenant", f"={a('max_leverage')}*{a('ebitda')}")
    r_caplev = _kv(sheet, "  incremental debt available", f"={b}{r_maxlev}-{b}{r_netdebt}")
    # Coverage: interest may rise until EBIT/interest hits the floor. The room left, divided by the
    # rate on new money, is how much more can be borrowed.
    r_maxint = _kv(sheet, "Maximum interest at the coverage covenant",
                   _guarded(f"{cover_metric}/{a('min_coverage')}", a('min_coverage')))
    r_capcov = _kv(sheet, "  incremental debt available",
                   _guarded(f"({b}{r_maxint}-{a('existing_interest')})/{a('marginal_rate')}",
                            a('marginal_rate')))

    sheet.blank()
    # Two cell REFERENCES, not a range: r_maxint sits between the two capacity rows and a range
    # would sweep it in. Excel's MIN ignores text in reference arguments, so an "n/m" from either
    # guarded test drops out and the other test's answer stands, rather than the n/m propagating
    # into the headline.
    r_bind = _kv(sheet, "Incremental debt capacity (the tighter test)",
                 f"=MIN({b}{r_caplev},{b}{r_capcov})", bold=True)
    # Naming the binding covenant matters more than the number: it tells the reader which lever to
    # pull -- grow EBITDA, or refinance cheaper.
    # General, not money: this cell returns a word. A currency format on a text result is the
    # kind of detail that makes a reader wonder what else was not looked at.
    _kv(sheet, "Binding covenant",
        f'=IF({b}{r_caplev}<{b}{r_capcov},"leverage","interest coverage")', fmt="General")
    _kv(sheet, "Total debt after drawing it",
        f"={a('existing_debt')}+MAX(0,{b}{r_bind})")

    _footer(sheet)
    finish(wb)
    return wb


# --- 13-week cash flow ----------------------------------------------------------------------

def build_cash_13week(model: schema.ModelType, spec: dict) -> Workbook:
    """Weekly receipts and disbursements rolling forward from an opening balance.

    The deliverable is the **low point**, not the total. A company can finish the quarter
    comfortably and still be unable to make payroll in week nine, so each week is measured against
    the minimum balance it has to hold and against whatever revolver is left.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)
    ws = sheet.ws
    a = sheet.assumption
    cols = list(sheet.data_cols())
    receipts = sheet.rows["receipts"]
    disb = sheet.rows.get("disbursements")
    has_min = _is_num((spec.get("assumptions") or {}).get("minimum_cash"))
    has_rev = _is_num((spec.get("assumptions") or {}).get("revolver_capacity"))

    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "CASH POSITION").font = SECTION_FONT
    sheet.cursor += 1
    # Not "Opening cash": that is the assumption's label, and two rows with one name in a sheet
    # someone has to audit is the problem the DCF's bridge rows already avoid.
    r_open = sheet.label_row("Cash at the start of the week")
    r_net = sheet.label_row("Net cash flow")
    r_before = sheet.label_row("Cash before any revolver movement") if has_rev else None
    r_short = sheet.label_row("Shortfall to cover (0 if none)") if has_min else None
    # A revolver you can only subtract from is not a facility. The sheet reported "revolver still
    # available" while the closing balance went NEGATIVE -- showing a company operating on an
    # overdraft it had never drawn, with no debt balance and no interest on it.
    r_draw = sheet.label_row("Revolver drawn this week") if (has_min and has_rev) else None
    r_repay = sheet.label_row("Revolver repaid this week") if (has_min and has_rev) else None
    r_bal = sheet.label_row("Revolver balance", TOTAL_FONT) if (has_min and has_rev) else None
    r_close = sheet.label_row("Closing cash", TOTAL_FONT)
    r_head = sheet.label_row("Headroom over the minimum balance") if has_min else None
    r_rev = sheet.label_row("Revolver still available") if (has_min and has_rev) else None

    for i, c in enumerate(cols):
        cl = col(c)
        prev_c = col(c - 1)
        if i == 0:
            _put(sheet, r_open, c, f"={a('opening_cash')}")
        else:
            _put(sheet, r_open, c, f"={prev_c}{r_close}")
        # The disbursements section is a deduction, so write_statement has already oriented its
        # subtotal; subtracting it here would double-count the sign it detected.
        net = f"={cl}{receipts}" + (f"-{cl}{disb}" if disb else "")
        _put(sheet, r_net, c, net)

        if not r_draw:
            _put(sheet, r_close, c, f"={cl}{r_open}+{cl}{r_net}")
            if r_head:
                # r_head and r_short are both created under `has_min`, so one existing means the
                # other does. Asserted rather than assumed because the failure is silent: an
                # f-string formats None into the formula instead of raising, and the sheet then
                # looks finished while the cell is broken (see
                # tests/test_modeling_no_none_in_formulas.py).
                assert r_short is not None
                _put(sheet, r_head, c, f"={cl}{r_close}-{a('minimum_cash')}")
                # Floored at zero so a comfortable week reports no shortfall rather than a
                # negative one, which would read as spare cash of the wrong sign.
                _put(sheet, r_short, c, f"=MAX(0,-{cl}{r_head})")
            continue

        # Reaching here means r_draw exists, which means `has_min and has_rev`. Every row below
        # is created under that same condition or a weaker one (r_before on has_rev, r_short and
        # r_head on has_min), so all of them exist too. Stated as an assertion because the
        # alternative failure is invisible -- None formats into an f-string as the word "None"
        # rather than raising, leaving a broken formula on a sheet that looks complete.
        assert (r_before is not None and r_short is not None and r_repay is not None
                and r_bal is not None and r_head is not None and r_rev is not None)

        # With a facility the week runs: cash before any revolver movement, draw what the
        # minimum balance requires, repay what the surplus allows, then close. Each line reads
        # only cells already written, so the roll stays a one-pass chain.
        _put(sheet, r_before, c, f"={cl}{r_open}+{cl}{r_net}")
        _put(sheet, r_short, c, f"=MAX(0,{a('minimum_cash')}-{cl}{r_before})")
        prev_bal = f"{prev_c}{r_bal}" if i else "0"
        # Capped by what is left on the facility -- a draw cannot exceed the commitment.
        _put(sheet, r_draw, c,
             f"=MIN({cl}{r_short},{a('revolver_capacity')}-{prev_bal})")
        # Repay from cash above the minimum, but never more than is outstanding.
        _put(sheet, r_repay, c,
             f"=MIN(MAX(0,{cl}{r_before}-{a('minimum_cash')}),{prev_bal})")
        _put(sheet, r_bal, c, f"={prev_bal}+{cl}{r_draw}-{cl}{r_repay}")
        _put(sheet, r_close, c, f"={cl}{r_before}+{cl}{r_draw}-{cl}{r_repay}")
        _put(sheet, r_head, c, f"={cl}{r_close}-{a('minimum_cash')}")
        _put(sheet, r_rev, c, f"={a('revolver_capacity')}-{cl}{r_bal}")

    sheet.blank()
    ws.cell(sheet.cursor, LABEL_COL, "THE LOW POINT").font = SECTION_FONT
    sheet.cursor += 1
    first_c, last_c = col(cols[0]), col(cols[-1])
    _kv(sheet, "Lowest closing cash in the period",
        f"=MIN({first_c}{r_close}:{last_c}{r_close})", bold=True)
    if r_short:
        _kv(sheet, "Largest weekly shortfall against the minimum",
            f"=MAX({first_c}{r_short}:{last_c}{r_short})", bold=True)
        _kv(sheet, "Weeks below the minimum balance",
            f"=COUNTIF({first_c}{r_short}:{last_c}{r_short},\">0\")", fmt=FMT["num"])
    if r_bal:
        # With a facility in the model the low point stops being the headline -- the company does
        # not run out, it borrows -- so the peak DRAW becomes the number that matters. It is the
        # figure a treasurer takes to a lender, and the week it happens is when they need it.
        _kv(sheet, "Peak revolver drawn", f"=MAX({first_c}{r_bal}:{last_c}{r_bal})", bold=True)
        _kv(sheet, "Weeks with the revolver drawn",
            f"=COUNTIF({first_c}{r_bal}:{last_c}{r_bal},\">0\")", fmt=FMT["num"])
        _kv(sheet, "Check: revolver capacity left at the peak (must be 0 or more)",
            f"={a('revolver_capacity')}-MAX({first_c}{r_bal}:{last_c}{r_bal})")

    _footer(sheet)
    finish(wb)
    return wb


# --- budget variance --------------------------------------------------------------------------

_VAR_LABEL, _VAR_ACTUAL, _VAR_BUDGET, _VAR_VAR, _VAR_PCT, _VAR_FLAG = range(1, 7)


def build_variance(model: schema.ModelType, spec: dict) -> Workbook:
    """Actual against budget, line by line.

    `is_cost` carries the whole meaning of the favourable/unfavourable column. For revenue, actual
    above budget is favourable; for a cost it is the opposite. A single signed variance with no
    sense of direction reports overspending as a positive result, which is backwards on every
    expense row on the page.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    lines = spec.get("lines") or []
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, _VAR_LABEL, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, _VAR_LABEL, spec)
    if units:
        ws.cell(2, _VAR_LABEL, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _VAR_LABEL, model.note).font = SUB_FONT

    head = 5
    for i, h in enumerate(["Line item", "Actual", "Budget", "Variance", "Variance %",
                           "Favourable?"], start=1):
        cell = ws.cell(head, i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(horizontal="left" if i in (1, 6) else "right")

    first = head + 1
    for i, row in enumerate(lines):
        r = first + i
        is_cost = bool(row.get("is_cost"))
        ws.cell(r, _VAR_LABEL, str(row.get("label") or ""))
        ws.cell(r, _VAR_ACTUAL, row.get("actual")).number_format = MONEY
        ws.cell(r, _VAR_BUDGET, row.get("budget")).number_format = MONEY
        ws.cell(r, _VAR_VAR,
                f"={col(_VAR_ACTUAL)}{r}-{col(_VAR_BUDGET)}{r}").number_format = MONEY
        ws.cell(r, _VAR_PCT,
                f'=IF({col(_VAR_BUDGET)}{r}=0,"n/m",'
                f'{col(_VAR_VAR)}{r}/ABS({col(_VAR_BUDGET)}{r}))').number_format = FMT["pct"]
        # The comparison flips for a cost line, which is why is_cost has to travel with the row.
        test = "<=0" if is_cost else ">=0"
        ws.cell(r, _VAR_FLAG,
                f'=IF({col(_VAR_VAR)}{r}{test},"favourable","unfavourable")')
    last = first + len(lines) - 1

    # SUBTOTAL BY SIGN, then a real bottom line. A single "Total" summed revenue and costs
    # together, so on a pack where costs are positive magnitudes it read revenue PLUS payroll
    # PLUS rent -- not a subtotal of anything. It also carried no variance % and no verdict, so
    # the one row a reader looks at first was the one row with nothing to say.
    income_rows = [first + i for i, ln in enumerate(lines) if not bool(ln.get("is_cost"))]
    cost_rows = [first + i for i, ln in enumerate(lines) if bool(ln.get("is_cost"))]

    def subtotal(label, rows_, r, *, bold=True):
        ws.cell(r, _VAR_LABEL, label).font = TOTAL_FONT if bold else None
        for c in (_VAR_ACTUAL, _VAR_BUDGET, _VAR_VAR):
            body = "+".join(f"{col(c)}{x}" for x in rows_) if rows_ else "0"
            cell = ws.cell(r, c, f"={body}")
            cell.number_format = MONEY
            if bold:
                cell.font, cell.border = TOTAL_FONT, TOP_BORDER
        return r

    r = last + 1
    if income_rows and cost_rows:
        subtotal("Total income", income_rows, r, bold=False)
        r += 1
        subtotal("Total costs", cost_rows, r, bold=False)
        r += 1

    # Net = income less costs, which is the figure the pack is actually about. Costs may arrive
    # as positive magnitudes or as negatives, so the sign is read off the data the same way the
    # statements read a deduction block -- summing blind would flip it for one of the two.
    costs_positive = all((ln.get("actual") or 0) >= 0 for ln in lines if ln.get("is_cost"))
    sign = "-" if (cost_rows and costs_positive) else "+"
    ws.cell(r, _VAR_LABEL, "Net" if cost_rows else "Total").font = TOTAL_FONT
    for c in (_VAR_ACTUAL, _VAR_BUDGET, _VAR_VAR):
        inc = "+".join(f"{col(c)}{x}" for x in income_rows) or "0"
        cst = "+".join(f"{col(c)}{x}" for x in cost_rows)
        body = f"{inc}{sign}({cst})" if cst else inc
        cell = ws.cell(r, c, f"={body}")
        cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOPBOT_BORDER
    ws.cell(r, _VAR_PCT,
            f'=IF({col(_VAR_BUDGET)}{r}=0,"n/m",'
            f'{col(_VAR_VAR)}{r}/ABS({col(_VAR_BUDGET)}{r}))').number_format = FMT["pct"]
    # A net result BETTER than budget is favourable whichever way the lines were signed.
    ws.cell(r, _VAR_FLAG,
            f'=IF({col(_VAR_VAR)}{r}>=0,"favourable","unfavourable")').font = TOTAL_FONT

    ws.cell(r + 2, _VAR_LABEL, DISCLAIMER).font = SUB_FONT
    ws.cell(r + 3, _VAR_LABEL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions[col(_VAR_FLAG)].width = 16
    return wb


# --- real estate --------------------------------------------------------------------------

def build_real_estate(model: schema.ModelType, spec: dict) -> Workbook:
    """NOI from the rent roll, a cap-rate valuation struck off it, and -- only when the loan
    terms are complete -- debt service coverage and cash-on-cash off a level-payment mortgage.

    The mortgage is deliberately NOT the tranched cash-sweep debt schedule the LBO and
    debt_schedule model types share. A single fixed-rate real-estate loan amortises on its own
    schedule with a constant payment; there is no second facility to prioritise against and
    nothing for a sweep to do, so PMT() over the loan terms is the whole debt block.
    """
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)
    a = sheet.assumption
    noi_row = sheet.rows["noi"]
    b = col(FIRST_DATA_COL)

    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, "VALUATION").font = SECTION_FONT
    sheet.cursor += 1
    r_value = sheet.label_row("Property value (NOI / cap rate)", TOTAL_FONT)
    for c in sheet.data_cols():
        _put(sheet, r_value, c, f"={col(c)}{noi_row}/{a('cap_rate')}")
        sheet.ws.cell(r_value, c).font = TOTAL_FONT

    loan, rate, years = a("loan_amount"), a("interest_rate"), a("amortization_years")
    if loan and rate and years:
        sheet.blank()
        sheet.ws.cell(sheet.cursor, LABEL_COL, "DEBT SERVICE").font = SECTION_FONT
        sheet.cursor += 1
        # PMT returns a negative number for a positive loan balance (Excel's outflow
        # convention), so the leading minus turns it into the positive amount actually paid.
        r_service = _kv(sheet, "Annual debt service (level payment)",
                        f"=-PMT({rate},{years},{loan})", bold=True)
        r_dscr = sheet.label_row("Debt service coverage ratio (NOI / debt service)")
        r_cf = sheet.label_row("Cash flow after debt service")
        for c in sheet.data_cols():
            cl = col(c)
            _put(sheet, r_dscr, c,
                _guarded(f"{cl}{noi_row}/{b}{r_service}", f"{b}{r_service}"), fmt=FMT["x"])
            _put(sheet, r_cf, c, f"={cl}{noi_row}-{b}{r_service}")

        r_equity = _kv(sheet, "Equity invested (entry value less loan)",
                       f"={b}{r_value}-{loan}", bold=True)
        r_coc = sheet.label_row("Cash-on-cash return (cash flow after debt service / equity)")
        for c in sheet.data_cols():
            _put(sheet, r_coc, c,
                _guarded(f"{col(c)}{r_cf}/{b}{r_equity}", f"{b}{r_equity}"), fmt=FMT["pct"])

    _footer(sheet)
    finish(wb)
    return wb


# --- FX hedge analysis ---------------------------------------------------------------------

_FX_LABEL, _FX_CCY, _FX_DIR, _FX_NOTIONAL = 1, 2, 3, 4
_FX_HEDGE_RATIO, _FX_FWD_RATE = 5, 6
_FX_UNHEDGED_VAL, _FX_HEDGED_VAL, _FX_BENEFIT = 7, 8, 9
_FX_HEADERS = ["Exposure", "Currency", "Direction", "Notional (FX)", "Hedge ratio",
               "Forward rate", "Value if unhedged (at spot)", "Value as hedged",
               "Hedge benefit / (cost)"]


def build_fx_hedge(model: schema.ModelType, spec: dict) -> Workbook:
    """Each FX exposure valued twice -- once entirely at spot, once blended across whatever
    share was locked in at a forward rate -- so the hedge's benefit or cost is the difference
    between two figures the caller supplied, never typed directly.

    A receivable and a payable carry OPPOSITE signs: a receivable is money coming in (a
    stronger foreign currency helps), a payable is money going out (a stronger foreign currency
    hurts). Summing them unsigned would net two exposures that move in opposite directions as
    if they moved together.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    exposures = spec.get("exposures") or []
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, _FX_LABEL, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, _FX_LABEL, spec)
    if units:
        ws.cell(2, _FX_LABEL, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _FX_LABEL, model.note).font = SUB_FONT

    r = 5
    ws.cell(r, _FX_LABEL, "ASSUMPTIONS").font = HEAD_FONT
    ws.cell(r, _FX_LABEL).fill = HEAD_FILL
    ws.cell(r, 2).fill = HEAD_FILL
    # Hand-built sheet, so it opts into cases explicitly -- see builder.Cases. A spot-rate
    # scenario is the natural stress test here: toggle the case and every exposure's unhedged
    # and hedged value, and the benefit between them, recomputes off the one cell.
    cases = Cases(ws, spec.get("scenarios"))
    cases.header(r)
    r += 1
    if cases.on:
        cases.selector_row(r)
        r += 1
    assumptions = spec.get("assumptions") or {}
    ws.cell(r, _FX_LABEL, "Spot rate")
    cases.put(r, "spot_rate", assumptions["spot_rate"], FMT["num"])
    spot_row = r
    spot = f"${col(2)}${spot_row}"
    r += 2

    head = r
    for i, h in enumerate(_FX_HEADERS, start=1):
        cell = ws.cell(head, i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(
            horizontal="left" if i in (_FX_LABEL, _FX_CCY, _FX_DIR) else "right")

    first = head + 1
    for i, e in enumerate(exposures):
        rr = first + i
        direction = str(e.get("direction") or "")
        sign = "1" if direction == "receivable" else "-1"
        hedge_ratio = e.get("hedge_ratio") or 0
        fwd_rate = e.get("forward_rate")

        ws.cell(rr, _FX_LABEL, str(e.get("label") or ""))
        ws.cell(rr, _FX_CCY, str(e.get("currency") or ""))
        ws.cell(rr, _FX_DIR, direction)
        ws.cell(rr, _FX_NOTIONAL, e.get("notional")).number_format = MONEY
        ws.cell(rr, _FX_HEDGE_RATIO, hedge_ratio).number_format = FMT["pct"]
        if hedge_ratio and fwd_rate is not None:
            ws.cell(rr, _FX_FWD_RATE, fwd_rate).number_format = "#,##0.0000"

        notional_c, ratio_c, fwd_c = col(_FX_NOTIONAL), col(_FX_HEDGE_RATIO), col(_FX_FWD_RATE)
        ws.cell(rr, _FX_UNHEDGED_VAL,
                f"={sign}*{notional_c}{rr}*{spot}").number_format = MONEY
        if hedge_ratio and fwd_rate is not None:
            hedged_formula = (f"={sign}*{notional_c}{rr}*"
                              f"({ratio_c}{rr}*{fwd_c}{rr}+(1-{ratio_c}{rr})*{spot})")
        else:
            hedged_formula = f"={col(_FX_UNHEDGED_VAL)}{rr}"
        ws.cell(rr, _FX_HEDGED_VAL, hedged_formula).number_format = MONEY
        ws.cell(rr, _FX_BENEFIT,
                f"={col(_FX_HEDGED_VAL)}{rr}-{col(_FX_UNHEDGED_VAL)}{rr}").number_format = MONEY

    last = first + len(exposures) - 1
    r = last + 1
    ws.cell(r, _FX_LABEL, "Total net FX exposure").font = TOTAL_FONT
    for c in (_FX_UNHEDGED_VAL, _FX_HEDGED_VAL, _FX_BENEFIT):
        cell = ws.cell(r, c, f"=SUM({col(c)}{first}:{col(c)}{last})")
        cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOP_BORDER

    ws.cell(r + 2, _FX_LABEL, DISCLAIMER).font = SUB_FONT
    ws.cell(r + 3, _FX_LABEL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    return wb


# --- bond pricing ---------------------------------------------------------------------------

_BOND_LABEL = 1

# (assumption key, row label, number format) -- written in this order, and only for a key that
# is actually in the spec, so the optional credit-risk pair only appears when both are given.
_BOND_ASSUMPTION_ROWS = (
    ("face_value", "Face value", MONEY),
    ("coupon_rate", "Coupon rate (annual)", FMT["pct"]),
    ("coupons_per_year", "Coupons per year", FMT["num"]),
    ("years_to_maturity", "Years to maturity", FMT["num"]),
    ("discount_rate", "Discount rate (yield to maturity, annual)", FMT["pct"]),
    ("credit_spread", "Credit spread over the risk-free curve", FMT["pct"]),
    ("recovery_rate", "Assumed recovery rate in default", FMT["pct"]),
)


def build_bond_pricing(model: schema.ModelType, spec: dict) -> Workbook:
    """Price = the PV of every coupon plus the final principal, discounted at the given yield.

    The coupon schedule is generated, not supplied: face value, coupon rate, coupons per year
    and years to maturity are the bond's whole chart of cash flows, so asking the caller to
    also hand over a period-by-period schedule would be pure friction. Each period's principal
    repayment is a hand-written 0 except the last, which is the same "the arm not taken is
    written as a literal 0 formula" convention build_lbo uses for the equity cash-flow row in
    every hold year but the exit.

    Prices FROM a yield; does not solve FOR one. Reproducing Excel's YIELD() would need an
    iterative search over rates to match a given price, which is exactly the kind of solve
    CLAUDE.md rule 5 rules out of this engine.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    a = spec.get("assumptions") or {}
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, _BOND_LABEL, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, _BOND_LABEL, spec)
    if units:
        ws.cell(2, _BOND_LABEL, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _BOND_LABEL, model.note).font = SUB_FONT

    r = 5
    ws.cell(r, _BOND_LABEL, "ASSUMPTIONS").font = HEAD_FONT
    ws.cell(r, _BOND_LABEL).fill = HEAD_FILL
    ws.cell(r, 2).fill = HEAD_FILL
    cases = Cases(ws, spec.get("scenarios"))
    cases.header(r)
    r += 1
    if cases.on:
        cases.selector_row(r)
        r += 1
    rows: dict[str, int] = {}
    for key, label, fmt in _BOND_ASSUMPTION_ROWS:
        if key not in a:
            continue
        ws.cell(r, _BOND_LABEL, label)
        cases.put(r, key, a[key], fmt)
        rows[key] = r
        r += 1
    r += 1

    b = col(2)
    face = f"${b}${rows['face_value']}"
    coupon_rate = f"${b}${rows['coupon_rate']}"
    cpy = f"${b}${rows['coupons_per_year']}"
    ytm = f"${b}${rows['discount_rate']}"
    n_periods = round(a["coupons_per_year"] * a["years_to_maturity"])

    head = r
    ws.cell(head, _BOND_LABEL, "Period").font = HEAD_FONT
    ws.cell(head, _BOND_LABEL).fill = HEAD_FILL
    for i in range(n_periods):
        c = FIRST_DATA_COL + i
        cell = ws.cell(head, c, 1 if i == 0 else f"={col(c - 1)}{head}+1")
        cell.font, cell.fill, cell.number_format = HEAD_FONT, HEAD_FILL, "0"

    r_coupon = head + 1
    r_principal = r_coupon + 1
    r_cf = r_principal + 1
    r_df = r_cf + 1
    r_pv = r_df + 1
    ws.cell(r_coupon, _BOND_LABEL, "Coupon payment")
    ws.cell(r_principal, _BOND_LABEL, "Principal repayment")
    ws.cell(r_cf, _BOND_LABEL, "Total cash flow").font = TOTAL_FONT
    ws.cell(r_df, _BOND_LABEL, "Discount factor")
    ws.cell(r_pv, _BOND_LABEL, "PV of cash flow")

    for i in range(n_periods):
        c = FIRST_DATA_COL + i
        cl = col(c)
        is_last = i == n_periods - 1
        ws.cell(r_coupon, c, f"={face}*{coupon_rate}/{cpy}").number_format = MONEY
        ws.cell(r_principal, c, f"={face}" if is_last else "=0").number_format = MONEY
        cf_cell = ws.cell(r_cf, c, f"={cl}{r_coupon}+{cl}{r_principal}")
        cf_cell.number_format, cf_cell.font = MONEY, TOTAL_FONT
        df_cell = ws.cell(r_df, c, f"=1/(1+{ytm}/{cpy})^{cl}{head}")
        df_cell.number_format = "0.0000"
        ws.cell(r_pv, c, f"={cl}{r_cf}*{cl}{r_df}").number_format = MONEY

    last_col = col(FIRST_DATA_COL + n_periods - 1)
    r = r_pv + 2
    ws.cell(r, _BOND_LABEL, "Bond price (PV of all cash flows)").font = TOTAL_FONT
    cell = ws.cell(r, 2, f"=SUM({b}{r_pv}:{last_col}{r_pv})")
    cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOP_BORDER
    r_price = r
    r += 1
    ws.cell(r, _BOND_LABEL, "Price as % of face value")
    ws.cell(r, 2, f"={b}{r_price}/{face}").number_format = FMT["pct"]

    if "credit_spread" in rows and "recovery_rate" in rows:
        spread_ref = f"${b}${rows['credit_spread']}"
        recovery_ref = f"${b}${rows['recovery_rate']}"
        years_ref = f"${b}${rows['years_to_maturity']}"
        r += 2
        ws.cell(r, _BOND_LABEL, "CREDIT RISK").font = SECTION_FONT
        r += 1
        r_hazard = r
        ws.cell(r_hazard, _BOND_LABEL,
                "Implied hazard rate (credit spread / (1 - recovery))")
        ws.cell(r_hazard, 2, f"={spread_ref}/(1-{recovery_ref})").number_format = FMT["pct"]
        r += 1
        r_pd1 = r
        ws.cell(r_pd1, _BOND_LABEL, "Implied 1-year default probability")
        ws.cell(r_pd1, 2, f"=1-EXP(-{b}{r_hazard})").number_format = FMT["pct"]
        r += 1
        r_surv = r
        ws.cell(r_surv, _BOND_LABEL, "Cumulative survival probability to maturity")
        ws.cell(r_surv, 2, f"=EXP(-{b}{r_hazard}*{years_ref})").number_format = FMT["pct"]
        r += 1
        ws.cell(r, _BOND_LABEL, "Cumulative default probability to maturity")
        ws.cell(r, 2, f"=1-{b}{r_surv}").number_format = FMT["pct"]
        r += 1

    ws.cell(r + 1, _BOND_LABEL, DISCLAIMER_NO_PERIODS).font = SUB_FONT
    ws.cell(r + 2, _BOND_LABEL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    return wb


# --- portfolio value-at-risk ------------------------------------------------------------------

# A calendar convention, not caller data -- the same role 252 trading days/year plays in
# server/risk_analytics.py's own annualisation of daily volatility.
_VAR_TRADING_DAYS_PER_YEAR = 252

_PVAR_LABEL, _PVAR_VALUE, _PVAR_VOL, _PVAR_UNDIV = 1, 2, 3, 4
_PVAR_HEADERS = ["Position", "Value", "Volatility (annualised)", "Undiversified VaR"]


def build_portfolio_var(model: schema.ModelType, spec: dict) -> Workbook:
    """Parametric (variance-covariance) VaR, deliberately the undiversified special case unless
    the caller supplies the portfolio's own volatility.

    Summing each position's own VaR is only correct if every position moves in lockstep --
    correlation 1 -- which is the one correlation assumption that needs no input, because it is
    the assumption of NO diversification. A genuinely diversified figure needs either a full
    correlation matrix (N positions need N(N-1)/2 pairwise correlations, and asking for that
    does not scale past a handful of names) or the portfolio's own measured volatility, which is
    exactly what `portfolio_volatility` is for.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = model.sheet[:31]
    positions = spec.get("positions") or []
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""

    ws.cell(1, _PVAR_LABEL, f"{company} -- {model.title}").font = TITLE_FONT
    _units_row(ws, _PVAR_LABEL, spec)
    if units:
        ws.cell(2, _PVAR_LABEL, f"Units: {units}").font = SUB_FONT
    ws.cell(4, _PVAR_LABEL, model.note).font = SUB_FONT

    r = 5
    ws.cell(r, _PVAR_LABEL, "ASSUMPTIONS").font = HEAD_FONT
    ws.cell(r, _PVAR_LABEL).fill = HEAD_FILL
    ws.cell(r, 2).fill = HEAD_FILL
    cases = Cases(ws, spec.get("scenarios"))
    cases.header(r)
    r += 1
    if cases.on:
        cases.selector_row(r)
        r += 1
    a = spec.get("assumptions") or {}
    rows: dict[str, int] = {}
    for key, label, fmt in (
        ("confidence_level", "Confidence level", FMT["pct"]),
        ("time_horizon_days", "Time horizon (days)", FMT["num"]),
        ("portfolio_volatility", "Portfolio volatility (annualised)", FMT["pct"]),
    ):
        if key not in a:
            continue
        ws.cell(r, _PVAR_LABEL, label)
        cases.put(r, key, a[key], fmt)
        rows[key] = r
        r += 1
    r += 1

    b = col(2)
    conf = f"${b}${rows['confidence_level']}"
    horizon = f"${b}${rows['time_horizon_days']}"
    z_score = f"NORMSINV({conf})"
    scale = f"SQRT({horizon}/{_VAR_TRADING_DAYS_PER_YEAR})"

    head = r
    for i, h in enumerate(_PVAR_HEADERS, start=1):
        cell = ws.cell(head, i, h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(horizontal="left" if i == _PVAR_LABEL else "right")

    first = head + 1
    for i, p in enumerate(positions):
        rr = first + i
        ws.cell(rr, _PVAR_LABEL, str(p.get("label") or ""))
        ws.cell(rr, _PVAR_VALUE, p.get("value")).number_format = MONEY
        ws.cell(rr, _PVAR_VOL, p.get("volatility")).number_format = FMT["pct"]
        value_c, vol_c = col(_PVAR_VALUE), col(_PVAR_VOL)
        ws.cell(rr, _PVAR_UNDIV,
                f"={value_c}{rr}*{vol_c}{rr}*{z_score}*{scale}").number_format = MONEY
    last = first + len(positions) - 1

    r = last + 1
    ws.cell(r, _PVAR_LABEL, "Total value").font = TOTAL_FONT
    r_total_value = r
    cell = ws.cell(r, _PVAR_VALUE, f"=SUM({col(_PVAR_VALUE)}{first}:{col(_PVAR_VALUE)}{last})")
    cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOP_BORDER
    r += 1
    ws.cell(r, _PVAR_LABEL,
            "Undiversified portfolio VaR (assumes every position moves together)").font = TOTAL_FONT
    r_undiv_total = r
    cell = ws.cell(r, _PVAR_UNDIV,
                   f"=SUM({col(_PVAR_UNDIV)}{first}:{col(_PVAR_UNDIV)}{last})")
    cell.number_format, cell.font, cell.border = MONEY, TOTAL_FONT, TOP_BORDER

    if "portfolio_volatility" in rows:
        port_vol = f"${b}${rows['portfolio_volatility']}"
        r += 2
        ws.cell(r, _PVAR_LABEL, "DIVERSIFIED PORTFOLIO RISK").font = SECTION_FONT
        r += 1
        r_div = r
        ws.cell(r_div, _PVAR_LABEL,
                "Diversified portfolio VaR (at the portfolio's own volatility)").font = TOTAL_FONT
        cell = ws.cell(r_div, _PVAR_VALUE,
                       f"={col(_PVAR_VALUE)}{r_total_value}*{port_vol}*{z_score}*{scale}")
        cell.number_format, cell.font = MONEY, TOTAL_FONT
        r += 1
        ws.cell(r, _PVAR_LABEL, "Diversification benefit (undiversified less diversified)")
        ws.cell(r, _PVAR_VALUE,
                f"={col(_PVAR_UNDIV)}{r_undiv_total}-{col(_PVAR_VALUE)}{r_div}").number_format = MONEY
        r += 1

    ws.cell(r + 1, _PVAR_LABEL, DISCLAIMER_NO_PERIODS).font = SUB_FONT
    ws.cell(r + 2, _PVAR_LABEL, FONT_LEGEND).font = SUB_FONT
    finish(wb)
    return wb


BUILDERS = {
    "income_statement": build_statement,
    "balance_sheet": build_statement,
    "cash_flow": build_statement,
    "dcf": build_dcf,
    "three_statement": build_three_statement,
    "comps": build_comps,
    "debt_schedule": build_debt_schedule,
    "ratios": build_ratios,
    "lbo": build_lbo,
    "precedents": build_precedents,
    "merger": build_merger,
    "sotp": build_sotp,
    "credit_capacity": build_credit_capacity,
    "cash_13week": build_cash_13week,
    "variance": build_variance,
    "real_estate": build_real_estate,
    "fx_hedge": build_fx_hedge,
    "bond_pricing": build_bond_pricing,
    "portfolio_var": build_portfolio_var,
}
