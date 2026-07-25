"""One builder per model type. Each consumes the caller's own line items and writes only
relationships, so the labels in the finished workbook are the labels that were supplied.

The DCF is the one place with a fixed row list, and those rows are a valuation METHOD
(NOPAT + D&A - capex - change in NWC, discounted at WACC) rather than a chart of accounts.
Its revenue lines still come from the caller.
"""

from openpyxl import Workbook

from server.modeling import schema
from server.modeling.builder import (
    FIRST_DATA_COL, LABEL_COL, MONEY, Sheet, col, finish, write_statement,
)
from server.modeling.builder import FMT, SECTION_FONT, SUB_FONT, TOTAL_FONT

DISCLAIMER = ("Figures in the historical columns are as supplied to the model builder. "
              "Every other cell is a live Excel formula -- change an assumption and the "
              "model recomputes. Nothing here has been valued, audited or verified.")


def _new_sheet(wb, model, spec, title=None, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = (title or model.sheet)[:31]
    sheet = Sheet(ws, spec.get("periods") or [], spec.get("forecast_periods") or [])
    company = spec.get("company") or "Model"
    units = spec.get("units") or ""
    sheet.title(f"{company} -- {model.title}",
                f"Units: {units}" if units else "")
    sheet.note(model.note)
    sheet.assumptions_block(model, spec.get("assumptions") or {})
    sheet.period_header()
    return sheet


def _footer(sheet: Sheet) -> None:
    sheet.blank()
    sheet.ws.cell(sheet.cursor, LABEL_COL, DISCLAIMER).font = SUB_FONT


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

    bs_model = parts["balance_sheet"]
    bs = _new_sheet(wb, bs_model, spec)

    is_sheet, cf_sheet = sheets["income_statement"], sheets["cash_flow"]

    def linker(sheet: Sheet, role: str, c: int) -> str | None:
        if role == "cash":
            ref = cf_sheet.ref("ending_cash", c)
            return f"='{cf_sheet.ws.title}'!{ref}" if ref else None
        if role == "retained_earnings":
            ni = is_sheet.ref("net_income", c)
            prior = f"{col(c - 1)}{sheet.rows.get('role:retained_earnings', 0)}"
            if ni and sheet.rows.get("role:retained_earnings"):
                return f"={prior}+'{is_sheet.ws.title}'!{ni}"
        return None

    # The balance sheet does not forecast on its own (schema.BALANCE_SHEET.supports_forecast
    # is False) but in this composite the linked rows do, so it is built forecast-aware.
    linked = schema.ModelType(
        key=bs_model.key, title=bs_model.title, sheet=bs_model.sheet,
        sections=bs_model.sections, derived=bs_model.derived,
        assumptions=bs_model.assumptions, supports_forecast=True, note=bs_model.note,
    )
    write_statement(bs, linked, spec, linker=linker)

    _tie_out(bs, cf_sheet)
    _footer(bs)
    finish(wb)
    return wb


def _tie_out(bs: Sheet, cf: Sheet) -> None:
    """A visible proof that the sheets agree, rather than an assertion that they do."""
    cash_row = bs.rows.get("role:cash")
    if not cash_row:
        return
    bs.blank()
    r = bs.label_row("Check: balance-sheet cash - cash-flow ending cash (must be 0)")
    for c in bs.data_cols():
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


def build_dcf(model: schema.ModelType, spec: dict) -> Workbook:
    wb = Workbook()
    sheet = _new_sheet(wb, model, spec, first=True)
    write_statement(sheet, model, spec)

    forecast = sheet.forecast
    fc0 = sheet.first_forecast_col
    fcn = fc0 + len(forecast) - 1
    rev_total = sheet.rows["revenue"]
    a = sheet.assumption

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
    r_year = sheet.label_row("Discount period (years)")
    r_df = sheet.label_row("Discount factor")
    r_pv = sheet.label_row("PV of free cash flow")
    for i in range(len(forecast)):
        c = fc0 + i
        cl = col(c)
        sheet.ws.cell(r_year, c, i + 1).number_format = "0"
        _put(sheet, r_df, c, f"=1/(1+{a('wacc')})^{cl}{r_year}", "0.0000")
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
    if has_gordon:
        r_tv = _kv(sheet, "Terminal value (Gordon growth)",
                   f"={col(fcn)}{rows['dcf_fcf']}*(1+{a('terminal_growth')})"
                   f"/({a('wacc')}-{a('terminal_growth')})")
    if has_exit:
        r_tv_exit = _kv(sheet, "Terminal value (exit multiple x terminal EBITDA)",
                        f"=({col(fcn)}{rows['dcf_ebit']}+{col(fcn)}{rows['dcf_da']})"
                        f"*{a('exit_multiple')}")
    # When both methods are supplied the Gordon value drives the bridge and the exit
    # multiple sits beside it as a cross-check, rather than the two being averaged into a
    # number neither method produced.
    tv_row = r_tv if r_tv else r_tv_exit
    r_pv_tv = _kv(sheet, "PV of terminal value", f"={vc}{tv_row}*{col(fcn)}{r_df}")
    r_ev = _kv(sheet, "Enterprise value", f"={vc}{r_pv_sum}+{vc}{r_pv_tv}", bold=True)
    r_eq = _kv(sheet, "Less: net debt -> equity value",
               f"={vc}{r_ev}-{a('net_debt')}", bold=True)
    r_ps = _kv(sheet, "Implied value per share",
               f"={vc}{r_eq}/{a('shares_outstanding')}", bold=True, fmt="#,##0.00")

    if has_gordon:
        _sensitivity(sheet, rows["dcf_fcf"], r_year, fc0, fcn, a, r_ps)

    _footer(sheet)
    finish(wb)
    return wb


def _put(sheet: Sheet, r: int, c: int, formula: str, fmt: str = MONEY) -> None:
    cell = sheet.ws.cell(r, c, formula)
    cell.number_format = fmt


def _kv(sheet: Sheet, label: str, formula: str, bold: bool = False,
        fmt: str = MONEY) -> int:
    r = sheet.label_row(label, TOTAL_FONT if bold else None)
    cell = sheet.ws.cell(r, FIRST_DATA_COL, formula)
    cell.number_format = fmt
    if bold:
        cell.font = TOTAL_FONT
    return r


_WACC_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
_GROWTH_STEPS = (-0.01, -0.005, 0.0, 0.005, 0.01)


def _sensitivity(sheet: Sheet, fcf_row: int, year_row: int, fc0: int, fcn: int,
                 a, base_ps_row: int) -> None:
    """WACC x terminal growth grid. Each cell re-runs the whole valuation at its own pair of
    inputs as a single formula -- SUMPRODUCT over the FCF row for the explicit period, plus a
    discounted Gordon terminal value -- so the grid recomputes with the model instead of
    being a snapshot of it."""
    sheet.blank(2)
    sheet.ws.cell(sheet.cursor, LABEL_COL,
                  "SENSITIVITY -- implied value per share").font = SECTION_FONT
    sheet.cursor += 1
    sheet.ws.cell(sheet.cursor, LABEL_COL,
                  "rows: WACC   columns: terminal growth").font = SUB_FONT
    sheet.cursor += 1

    fcf_rng = f"${col(fc0)}${fcf_row}:${col(fcn)}${fcf_row}"
    yr_rng = f"${col(fc0)}${year_row}:${col(fcn)}${year_row}"
    n = f"${col(fcn)}${year_row}"
    last_fcf = f"${col(fcn)}${fcf_row}"

    head = sheet.cursor
    sheet.ws.cell(head, LABEL_COL, "WACC \\ g").font = TOTAL_FONT
    g_cells = []
    for j, dg in enumerate(_GROWTH_STEPS):
        c = FIRST_DATA_COL + j
        cell = sheet.ws.cell(head, c, f"={a('terminal_growth')}{dg:+}")
        cell.number_format = FMT["pct"]
        cell.font = TOTAL_FONT
        g_cells.append(f"{col(c)}${head}")
    sheet.cursor += 1

    for dw in _WACC_STEPS:
        r = sheet.cursor
        wcell = sheet.ws.cell(r, LABEL_COL, f"={a('wacc')}{dw:+}")
        wcell.number_format = FMT["pct"]
        wcell.font = TOTAL_FONT
        w = f"$A${r}"
        for j, g in enumerate(g_cells):
            c = FIRST_DATA_COL + j
            formula = (
                f"=(SUMPRODUCT({fcf_rng},(1+{w})^-{yr_rng})"
                f"+{last_fcf}*(1+{g})/({w}-{g})*(1+{w})^-{n}"
                f"-{a('net_debt')})/{a('shares_outstanding')}"
            )
            cell = sheet.ws.cell(r, c, formula)
            cell.number_format = "#,##0.00"
        sheet.cursor += 1
    sheet.blank()

def build_comps(model: schema.ModelType, spec: dict) -> Workbook:
    """One row per company (target first, then peers): ticker, price, shares, eps, revenue,
    bookValue as supplied, then P/E, P/S, P/B as division formulas over that row's own cells
    (never a hardcoded value). Below the peer rows: AVERAGE/MEDIAN/MIN/MAX per multiple,
    live formulas over exactly the peer range. Below that: implied value per share = target's
    own metric x the chosen summary multiple, also a formula.
    """
    raise NotImplementedError("build_comps: peer table, multiples, summary stats, implied value")


BUILDERS = {
    "income_statement": build_statement,
    "balance_sheet": build_statement,
    "cash_flow": build_statement,
    "dcf": build_dcf,
    "three_statement": build_three_statement,
    "comps": build_comps,
}
