"""Turns a validated spec into a worksheet whose every derived cell is an Excel formula.

Two rules the rest of this package depends on:

  * Caller figures go into cells as numbers, exactly once, in the historical columns. They
    are the only literals in the file.
  * Everything else -- subtotals, relationships, forecast columns, checks -- is a formula
    string referencing those cells. openpyxl does NOT evaluate formulas, and that is the
    point rather than a limitation: nothing in this process ever computes a number that
    lands in the workbook, so there is no path by which a figure can appear that the
    spreadsheet cannot re-derive in front of the user.

Layout is two-pass. Pass one assigns a row number to every row that will exist, so a
formula may reference a row defined below it (cash flow's beginning-cash points at ending
cash). Pass two writes the cells.
"""

from datetime import datetime, timezone

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from server.modeling import schema

LABEL_COL = 1
FIRST_DATA_COL = 2

TITLE_FONT = Font(bold=True, size=13)
SUB_FONT = Font(italic=True, size=9, color="666666")
HEAD_FONT = Font(bold=True, size=10, color="FFFFFF")
SECTION_FONT = Font(bold=True, size=10)
TOTAL_FONT = Font(bold=True)
CHECK_FONT = Font(bold=True, italic=True)
def prepared_line() -> str:
    """When the file was built. An undated model is not a document anyone can file.

    Deliberately says PREPARED and not "as at": this is the build timestamp, which is a fact
    about the file. The as-of date of the FIGURES belongs to whoever supplied them, and claiming
    the two are the same would be exactly the kind of quiet assertion this engine avoids.
    """
    return f"Prepared {datetime.now(timezone.utc):%d %b %Y %H:%M} UTC"


# Past this the label column starts crowding the figures off a printed page, and a label that
# long is better shortened than accommodated.
_LABEL_COL_MAX = 78

HEAD_FILL_RGB = "1F3864"
HEAD_FILL = PatternFill("solid", fgColor=HEAD_FILL_RGB)
ASSUM_FILL = PatternFill("solid", fgColor="FFF2CC")
TOP_BORDER = Border(top=Side(style="thin"))
TOPBOT_BORDER = Border(top=Side(style="thin"), bottom=Side(style="double"))

FMT = {
    "pct": "0.0%",
    "x": '0.0"x"',
    "num": "#,##0",
    "money": "#,##0.0;(#,##0.0)",
}
MONEY = "#,##0.0;(#,##0.0)"


def col(idx: int) -> str:
    return get_column_letter(idx)


class Cases:
    """Base / upside / downside columns beside an assumption block.

    One cell and a `CHOOSE`, and that is enough because of the invariant the engine already
    keeps: nothing downstream holds a number, every formula reaches its driver through the
    assumption CELL. Make that cell a choice and the bridge, the sweep, the returns and the
    sensitivity grid all recompute on the toggle without knowing cases exist.

    A separate object rather than a method on `Sheet` because several templates lay out their
    own assumption block. If the machinery lived inside `Sheet`, those templates would accept a
    validated scenario spec and then quietly ship a file with no cases in it -- the same class of
    failure as a wrong figure, since the reader cannot tell.

    The case values sit in their own columns as ordinary editable inputs, so a reader sees all
    three side by side and can change any of them, rather than a base case with hidden
    alternatives. A case that does not vary a driver repeats the base value: each column has to
    be a complete set of inputs on its own.
    """

    def __init__(self, ws, scenarios: dict | None, first_col: int = FIRST_DATA_COL):
        self.ws = ws
        self.first_col = first_col
        self.overrides = {k: v for k, v in (scenarios or {}).items() if isinstance(v, dict)}
        self.names = ["Base"] + list(self.overrides)
        self.selector: str | None = None

    @property
    def on(self) -> bool:
        return len(self.names) > 1

    def header(self, row: int) -> None:
        """Case names across the top of the block. Call on the same row as its heading."""
        if not self.on:
            return
        active = self.ws.cell(row, self.first_col, "Active")
        active.font, active.fill = HEAD_FONT, HEAD_FILL
        for i, name in enumerate(self.names):
            cell = self.ws.cell(row, self.first_col + 1 + i, name.title())
            cell.font, cell.fill = HEAD_FONT, HEAD_FILL
            cell.alignment = Alignment(horizontal="right")

    def selector_row(self, row: int) -> None:
        """The one cell a reader changes. Its index is a selector, not financial data -- the
        single literal in the block that nobody supplied, and it is labelled as what it is."""
        if not self.on:
            return
        legend = " ".join(f"{i + 1}={n.title()}" for i, n in enumerate(self.names))
        self.ws.cell(row, LABEL_COL, f"CASE ({legend})").font = TOTAL_FONT
        self.selector = f"${col(self.first_col)}${row}"
        cell = self.ws.cell(row, self.first_col, 1)
        cell.number_format, cell.fill, cell.font = "0", ASSUM_FILL, TOTAL_FONT

    def put(self, row: int, key: str, value, fmt: str):
        """The active cell for one assumption, plus its case columns if any case varies it."""
        if not (self.on and any(key in o for o in self.overrides.values())):
            cell = self.ws.cell(row, self.first_col, value)
            cell.number_format, cell.fill = fmt, ASSUM_FILL
            return cell
        refs = []
        for i, name in enumerate(self.names):
            c = self.first_col + 1 + i
            v = value if i == 0 else self.overrides[name].get(key, value)
            alt = self.ws.cell(row, c, v)
            alt.number_format, alt.fill = fmt, ASSUM_FILL
            refs.append(f"{col(c)}{row}")
        cell = self.ws.cell(row, self.first_col, f"=CHOOSE({self.selector},{','.join(refs)})")
        cell.number_format = fmt
        return cell


class Sheet:
    """A worksheet under construction: tracks where each named row landed."""

    def __init__(self, ws, periods: list[str], forecast: list[str]):
        self.ws = ws
        self.periods = list(periods)
        self.forecast = list(forecast)
        self.all_periods = self.periods + self.forecast
        self.rows: dict[str, int] = {}
        self.assumption_rows: dict[str, int] = {}
        # section key -> +1 / -1, filled by write_statement from the supplied data.
        self.orientations: dict[str, int] = {}
        # Set by assumptions_block when the spec carries scenarios.
        self.case_cell: str | None = None
        self.cursor = 1

    # --- geometry -------------------------------------------------------------------
    @property
    def n_hist(self) -> int:
        return len(self.periods)

    @property
    def first_forecast_col(self) -> int:
        return FIRST_DATA_COL + self.n_hist

    def data_cols(self) -> range:
        return range(FIRST_DATA_COL, FIRST_DATA_COL + len(self.all_periods))

    def ref(self, name: str, c: int) -> str | None:
        row = self.rows.get(name)
        return f"{col(c)}{row}" if row else None

    def assumption(self, key: str) -> str | None:
        row = self.assumption_rows.get(key)
        return f"${col(FIRST_DATA_COL)}${row}" if row else None

    # --- writing --------------------------------------------------------------------
    def blank(self, n: int = 1) -> None:
        self.cursor += n

    def title(self, text: str, subtitle: str = "") -> None:
        self.ws.cell(self.cursor, LABEL_COL, text).font = TITLE_FONT
        self.cursor += 1
        if subtitle:
            self.ws.cell(self.cursor, LABEL_COL, subtitle).font = SUB_FONT
            self.cursor += 1
        self.ws.cell(self.cursor, LABEL_COL, prepared_line()).font = SUB_FONT
        self.cursor += 2

    def note(self, text: str) -> None:
        if not text:
            return
        cell = self.ws.cell(self.cursor, LABEL_COL, text)
        cell.font = SUB_FONT
        cell.alignment = Alignment(wrap_text=False)
        self.cursor += 2

    def assumptions_block(self, model: schema.ModelType, values: dict,
                          scenarios: dict | None = None) -> None:
        """The input block, optionally as a set of cases the reader can switch between.

        Scenarios cost almost nothing here and change the whole model, because every downstream
        formula already references the assumption CELL through `Sheet.assumption`. Make that cell
        a `CHOOSE` over the cases and the entire workbook -- every subtotal, the sweep, the
        returns, the sensitivity grid -- recomputes on one toggle. Nothing else has to know.

        See `Cases` for how the switching works and why it lives outside this class.
        """
        cases = Cases(self.ws, scenarios)
        head = self.ws.cell(self.cursor, LABEL_COL, "ASSUMPTIONS")
        head.font = HEAD_FONT
        head.fill = HEAD_FILL
        self.ws.cell(self.cursor, FIRST_DATA_COL).fill = HEAD_FILL
        cases.header(self.cursor)
        self.cursor += 1

        if cases.on:
            cases.selector_row(self.cursor)
            self.case_cell = cases.selector
            self.cursor += 1

        for a in model.assumptions:
            val = values.get(a.key)
            if val is None:
                continue
            self.ws.cell(self.cursor, LABEL_COL, a.label)
            cases.put(self.cursor, a.key, val, FMT.get(a.fmt, MONEY))
            self.assumption_rows[a.key] = self.cursor
            self.cursor += 1
        self.cursor += 1

    def period_header(self) -> None:
        self.ws.cell(self.cursor, LABEL_COL, "").fill = HEAD_FILL
        for i, label in enumerate(self.all_periods):
            c = FIRST_DATA_COL + i
            cell = self.ws.cell(self.cursor, c, label)
            cell.font = HEAD_FONT
            cell.fill = HEAD_FILL
            cell.alignment = Alignment(horizontal="right")
        self.cursor += 1

    def label_row(self, text: str, font=None) -> int:
        cell = self.ws.cell(self.cursor, LABEL_COL, text)
        if font:
            cell.font = font
        row = self.cursor
        self.cursor += 1
        return row


def _sum_formula(sheet: Sheet, terms, c: int, multiplier: str | None) -> str | None:
    """Signed sum of the named rows in column `c`, optionally scaled by an assumption.

    A term's sign is multiplied by its section's orientation (see schema.orientation), so a
    cost block supplied as negatives is ADDED rather than subtracted. Without this,
    `revenue - costs` over an exported statement computes revenue + costs -- which is not a
    formatting nit but a wrong gross profit, in a file whose whole purpose is being right.
    """
    pieces = []
    for sign, name in terms:
        ref = sheet.ref(name, c)
        if ref is None:
            continue
        sign *= sheet.orientations.get(name, 1)
        pieces.append(("-" if sign < 0 else "+") + ref)
    if not pieces:
        return None
    body = "".join(pieces).lstrip("+")
    if multiplier:
        m = sheet.assumption(multiplier)
        if m is None:
            return None
        return f"=({body})*{m}" if len(pieces) > 1 else f"={body}*{m}"
    return f"={body}"


def write_statement(sheet: Sheet, model: schema.ModelType, spec: dict, *,
                    linker=None, totals_through: int | None = None) -> None:
    """Lay out one statement: caller rows, subtotals, relationships.

    `linker(sheet, role, c)` may return a formula string for a forecast cell whose value
    comes from another sheet (three-statement mode). It is only ever consulted for forecast
    columns, so supplied actuals are never overwritten.

    `totals_through` is the last column that gets a subtotal or a derived row. Rows still
    project past it; only the arithmetic OVER them stops. That distinction exists because a
    subtotal is a claim about every row in its range: where some of those rows have no
    forecast driver, `SUM` reads the blanks as zero and reports a total that is simply wrong,
    rather than one that is missing. A missing total a reader can see; a wrong one they
    cannot. Default None means every column, which is what every caller but the
    three-statement balance sheet wants.
    """
    sections = spec.get("sections") or {}
    forecast = (sheet.forecast if model.supports_forecast and model.forecast_sections
                else [])
    sheet.orientations.update(schema.orientations(model, spec))

    # --- pass one: reserve a row for everything that will exist ---------------------
    plan: list[tuple] = []
    row_at = sheet.cursor

    for sec in model.sections:
        rows = sections.get(sec.key) or []
        if not rows:
            continue
        plan.append(("section", sec, row_at))
        row_at += 1
        item_rows = []
        for item in rows:
            item_rows.append((item, row_at))
            # Register role rows during PLANNING, not at write time. `present` below is built
            # from sheet.rows, so a derived row that requires role:da could never see it if the
            # key only appeared once _write_item ran in pass two. The role also inherits its
            # section's orientation: a D&A line in a cost block supplied as negatives must still
            # add back as a positive, and _sum_formula reads the sign from this map by row key.
            role = item.get("role")
            if role:
                sheet.rows[f"role:{role}"] = row_at
                if sec.key in sheet.orientations:
                    sheet.orientations[f"role:{role}"] = sheet.orientations[sec.key]
            row_at += 1
        plan.append(("items", sec, item_rows))
        sheet.rows[sec.key] = row_at
        plan.append(("subtotal", sec, item_rows, row_at))
        row_at += 2

    present = set(sheet.rows)
    for d in model.derived:
        if any(r not in present for r in d.requires):
            continue
        if any(r in present for r in d.excludes):
            continue
        if d.key in present:
            continue
        sheet.rows[d.key] = row_at
        present.add(d.key)
        plan.append(("derived", d, row_at))
        row_at += 1

    # --- pass two: write ------------------------------------------------------------
    for entry in plan:
        kind = entry[0]
        if kind == "section":
            _, sec, r = entry
            # The detected sign convention is stated on the sheet, not applied silently --
            # a reader checking the gross-profit formula needs to see why it adds.
            suffix = (" (supplied as negative figures)"
                      if sheet.orientations.get(sec.key, 1) < 0 else "")
            sheet.ws.cell(r, LABEL_COL, sec.title + suffix).font = SECTION_FONT
        elif kind == "items":
            _, sec, item_rows = entry
            for item, r in item_rows:
                _write_item(sheet, sec, item, r, forecast, linker)
        elif kind == "subtotal":
            _, sec, item_rows, r = entry
            sheet.ws.cell(r, LABEL_COL, sec.subtotal).font = TOTAL_FONT
            if item_rows:
                top, bot = item_rows[0][1], item_rows[-1][1]
                for c in sheet.data_cols():
                    if not forecast and c >= sheet.first_forecast_col:
                        continue
                    if totals_through is not None and c > totals_through:
                        continue
                    cell = sheet.ws.cell(r, c, f"=SUM({col(c)}{top}:{col(c)}{bot})")
                    cell.number_format = MONEY
                    cell.font = TOTAL_FONT
                    cell.border = TOP_BORDER
        elif kind == "derived":
            _, d, r = entry
            _write_derived(sheet, d, r, forecast, totals_through)

    sheet.cursor = row_at + 1


def _write_item(sheet: Sheet, sec: schema.Section, item: dict, r: int,
                forecast: list[str], linker) -> None:
    sheet.ws.cell(r, LABEL_COL, str(item.get("label", "")))
    values = item.get("values") or []
    for i, val in enumerate(values[:sheet.n_hist]):
        cell = sheet.ws.cell(r, FIRST_DATA_COL + i, val)
        cell.number_format = MONEY
    role = item.get("role")
    if role:
        sheet.rows[f"role:{role}"] = r
    if not forecast:
        return
    growth = sheet.assumption(sec.growth) if sec.growth else None
    for i in range(len(forecast)):
        c = sheet.first_forecast_col + i
        formula = linker(sheet, role, c) if (linker and role) else None
        if formula is None and growth:
            formula = f"={col(c - 1)}{r}*(1+{growth})"
        if formula is None:
            continue
        cell = sheet.ws.cell(r, c, formula)
        cell.number_format = MONEY


def _write_derived(sheet: Sheet, d: schema.Derived, r: int, forecast: list[str],
                   totals_through: int | None = None) -> None:
    label = sheet.ws.cell(r, LABEL_COL, d.label)
    if d.check:
        label.font = CHECK_FONT
    elif d.emphasis:
        label.font = TOTAL_FONT
    for c in sheet.data_cols():
        if not forecast and c >= sheet.first_forecast_col:
            continue
        if totals_through is not None and c > totals_through:
            continue
        if d.kind == "opening":
            if c == FIRST_DATA_COL:
                ref = sheet.assumption(d.opening_assumption or "")
                formula = f"={ref}" if ref else None
            else:
                prior = sheet.ref(d.terms[0][1], c - 1) if d.terms else None
                formula = f"={prior}" if prior else None
        else:
            formula = _sum_formula(sheet, d.terms, c, d.multiplier)
        if formula is None:
            continue
        cell = sheet.ws.cell(r, c, formula)
        cell.number_format = MONEY
        if d.check:
            cell.font = CHECK_FONT
        elif d.emphasis:
            cell.font = TOTAL_FONT
            cell.border = TOPBOT_BORDER


# The standard banking convention for reading a model at a glance: blue is something a person
# typed, black is arithmetic, green comes from another sheet. It is the auditability layer -- a
# reviewer can tell an assumption from a calculation without clicking into cells.
INPUT_COLOR = "0000FF"
FORMULA_COLOR = "000000"
LINK_COLOR = "008000"


def _mark_provenance(ws) -> None:
    """Colour every value cell by what it actually is, read off the cell itself.

    Deliberately a pass over the finished sheet rather than a rule applied at each of the ~70
    write sites: it cannot miss one, it applies to templates written later without their authors
    having to remember, and it made the convention retroactive across comps and the DCF for free.

    Text is left alone -- labels, headers, notes and the `n/m` markers keep their own styling, and
    colouring a label blue would say "input" about a row title.
    """
    for row in ws.iter_rows():
        for cell in row:
            v = cell.value
            if isinstance(v, str):
                if not v.startswith("="):
                    continue
                color = LINK_COLOR if "'!" in v else FORMULA_COLOR
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                color = INPUT_COLOR
            else:
                continue
            f = cell.font
            cell.font = Font(name=f.name, size=f.size, bold=f.bold, italic=f.italic, color=color)


def _header_row(ws) -> int:
    """The last row of the sheet's own headings -- the period header where there is one, else the
    title block. Everything above it should stay on screen when the reader scrolls."""
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 40)):
        for cell in row:
            if cell.fill is not None and getattr(cell.fill, "fgColor", None) is not None \
                    and cell.fill.fgColor.rgb == f"00{HEAD_FILL_RGB}":
                return cell.row
    return 0


def finish(wb) -> None:
    """Column widths, the font convention, print setup, and the recalculate-on-open flag.

    Without that flag a reader can see empty derived cells until they force a recalc, which reads
    as a broken file rather than as an unevaluated one.

    The rest is presentation, and it is not decoration: these files get scrolled, printed and
    passed around. A ninety-row LBO whose period headings scroll off the top, or that prints
    across four ragged pages, is a model someone has to fight before they can read it -- and a
    reader who is fighting the file is not checking the arithmetic.
    """
    for ws in wb.worksheets:
        # Size the label column to what is actually in it. A fixed 46 truncated real rows -- the
        # debt schedule has a 71-character label with a figure beside it -- and a truncated label
        # is the first thing a reader notices and the last thing they forgive. Only labels with a
        # VALUE beside them can truncate: a section heading or the footer note sits above empty
        # cells and overflows across them, which is ordinary and reads fine, so widening for
        # those would leave every sheet with a column nobody wants.
        longest = max((len(c.value) for c in ws["A"]
                       if isinstance(c.value, str) and ws.cell(c.row, 2).value is not None),
                      default=0)
        ws.column_dimensions["A"].width = min(max(longest + 1, 46), _LABEL_COL_MAX)
        for i in range(FIRST_DATA_COL, FIRST_DATA_COL + 24):
            ws.column_dimensions[col(i)].width = 14

        # Freeze BELOW the period headings, not just left of column A. Freezing "B1" kept the
        # labels but let the column headings scroll away, so on the long models a reader ended up
        # counting columns to work out which year they were looking at.
        head = _header_row(ws)
        ws.freeze_panes = f"{col(FIRST_DATA_COL)}{head + 1}" if head else "B1"

        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_options.horizontalCentered = True
        # Repeat the label column and the headings on every printed page, so page three is still
        # readable on its own.
        ws.print_title_cols = "A:A"
        if head:
            ws.print_title_rows = f"1:{head}"
        ws.sheet_properties.tabColor = HEAD_FILL_RGB

        _mark_provenance(ws)
    wb.calculation.fullCalcOnLoad = True
