"""Evaluate a generated workbook's own formulas and check the answer against arithmetic
computed independently here.

The other modeling tests assert that derived cells ARE formulas. These assert the formulas
are RIGHT -- that they reference the cells they meant to and compose into the valuation they
claim. openpyxl never evaluates anything, so without this the engine could emit a
well-formed workbook full of off-by-one cell references and every other test would pass.

The evaluator below is a deliberately small Excel subset (cell refs, ranges, SUM,
SUMPRODUCT, arithmetic) -- enough for what these templates emit, and no more.
"""

import io
import re
import statistics

import openpyxl
import pytest
from openpyxl.utils import column_index_from_string, get_column_letter

from server import modeling

CELL = re.compile(r"\$?([A-Z]{1,2})\$?(\d+)")
RANGE = re.compile(r"\$?([A-Z]{1,2})\$?(\d+):\$?([A-Z]{1,2})\$?(\d+)")
SUMPRODUCT = re.compile(r"^\(SUMPRODUCT\((.+?),\((.+?)\)\^-(.+?)\)(.*)$")
AGG = re.compile(r"^(AVERAGE|MEDIAN|MIN|MAX)\((.+?)\)(.*)$", re.DOTALL)


CROSS_SHEET = re.compile(r"'([^']+)'!(\$?[A-Z]{1,2}\$?\d+)")


class Evaluator:
    """Holds the whole workbook so a cross-sheet reference resolves on the sheet it names,
    which is exactly what the three-statement links depend on being right."""

    def __init__(self, wb, ws):
        self.wb = wb
        self.ws = ws

    def on(self, name):
        return Evaluator(self.wb, self.wb[name])

    def _cells(self, m):
        c0, r0, c1, r1 = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
        return [f"{get_column_letter(c)}{r}"
                for c in range(column_index_from_string(c0), column_index_from_string(c1) + 1)
                for r in range(r0, r1 + 1)]

    def value(self, coord, seen=frozenset()):
        key = (self.ws.title, coord)
        if key in seen:
            raise AssertionError(f"circular reference through {self.ws.title}!{coord}")
        raw = self.ws[coord].value
        if not isinstance(raw, str):
            return raw or 0
        if not raw.startswith("="):
            return raw
        return self._expr(raw[1:], seen | {key})

    def _expr(self, expr, seen):
        sp = SUMPRODUCT.match(expr)
        if sp:
            a_rng, base, exp_rng, rest = sp.groups()
            a_cells = self._cells(RANGE.match(a_rng))
            e_cells = self._cells(RANGE.match(exp_rng))
            b = self._expr(base, seen)
            total = sum(self.value(a, seen) * b ** -self.value(e, seen)
                        for a, e in zip(a_cells, e_cells))
            return self._expr(f"({total!r}{rest}", seen)
        agg = AGG.match(expr)
        if agg:
            fn, rng, rest = agg.groups()
            # Excel's AVERAGE/MEDIAN/MIN/MAX ignore blank cells and text. That is not a detail
            # here: comps writes the literal "n/m" into a multiple a company cannot support, and
            # relies on the peer statistics stepping over it. An evaluator that fed that text to
            # statistics.median would raise where Excel quietly excludes the row -- so the
            # harness would disagree with the file it is meant to be checking.
            vals = []
            for x in self._cells(RANGE.match(rng)):
                raw = self.ws[x].value
                if raw is None or (isinstance(raw, str) and not raw.startswith("=")):
                    continue
                v = self.value(x, seen)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(v)
            if not vals:
                raise AssertionError(f"{fn} over {rng} has no numeric cells")
            result = {"AVERAGE": statistics.fmean, "MEDIAN": statistics.median,
                      "MIN": min, "MAX": max}[fn](vals)
            # No leading "(" here, unlike the SUMPRODUCT branch above: that regex consumes the
            # opening paren of the expression it matches and so has to put one back, whereas
            # this one consumes only the aggregate's own parentheses. Adding one left an
            # unclosed "(26.15" for a bare =MEDIAN(...) and eval raised SyntaxError.
            return self._expr(f"{result!r}{rest}", seen)
        # Cross-sheet refs first: they must not be seen by the plain-cell substitution,
        # which would resolve them against the wrong sheet.
        expr = CROSS_SHEET.sub(
            lambda m: repr(self.on(m.group(1)).value(m.group(2).replace("$", ""), seen)), expr)
        expr = RANGE.sub(lambda m: repr(sum(self.value(x, seen) for x in self._cells(m))), expr)
        expr = re.sub(r"SUM\(([^)]*)\)", r"(\1)", expr)
        expr = CELL.sub(lambda m: repr(self.value(m.group(1) + m.group(2), seen)), expr)
        return eval(expr.replace("^", "**"))  # noqa: S307 -- input is our own generated text

    def row_for(self, label):
        for c in self.ws["A"]:
            if c.value == label:
                return c.row
        raise AssertionError(f"no row labelled {label!r}")

    def at(self, label, col=2):
        return self.value(self.ws.cell(self.row_for(label), col).coordinate)


def sheet(data, name=None):
    wb = openpyxl.load_workbook(io.BytesIO(data))
    return Evaluator(wb, wb[name] if name else wb.active)


DCF_ASSUMPTIONS = {
    "revenue_growth": 0.06, "ebit_margin": 0.19, "tax_rate": 0.24, "da_pct_revenue": 0.08,
    "capex_pct_revenue": 0.09, "nwc_pct_revenue": 0.01, "wacc": 0.08,
    "terminal_growth": 0.02, "net_debt": 900.0, "shares_outstanding": 120.0,
}


def independent_dcf(base_revenue, years, a):
    """The same DCF, written here from scratch. If this and the workbook agree, the
    workbook's cell references are right."""
    prev, pv, fcf = base_revenue, 0.0, None
    for t in range(1, years + 1):
        rev = prev * (1 + a["revenue_growth"])
        fcf = (rev * a["ebit_margin"] * (1 - a["tax_rate"])
               + rev * a["da_pct_revenue"]
               - rev * a["capex_pct_revenue"]
               - (rev - prev) * a["nwc_pct_revenue"])
        pv += fcf / (1 + a["wacc"]) ** t
        prev = rev
    tv = fcf * (1 + a["terminal_growth"]) / (a["wacc"] - a["terminal_growth"])
    ev = pv + tv / (1 + a["wacc"]) ** years
    return ev, (ev - a["net_debt"]) / a["shares_outstanding"]


@pytest.fixture
def dcf():
    data, _ = modeling.build({
        "model_type": "dcf",
        "company": "Northern Grid Co",
        "periods": ["FY2023", "FY2024"],
        "forecast_periods": ["FY2025", "FY2026", "FY2027"],
        "sections": {"revenue": [
            {"label": "Turbine capacity payments", "values": [400.0, 300.0]},
            {"label": "Renewable energy credits", "values": [55.0, 160.0]},
        ]},
        "assumptions": dict(DCF_ASSUMPTIONS),
    })
    return sheet(data)


def test_dcf_reproduces_an_independently_computed_valuation(dcf):
    ev, per_share = independent_dcf(460.0, 3, DCF_ASSUMPTIONS)
    assert dcf.at("Enterprise value") == pytest.approx(ev, abs=1e-9)
    assert dcf.at("Implied value per share") == pytest.approx(per_share, abs=1e-9)


def test_dcf_grows_revenue_off_the_supplied_total_not_a_single_line(dcf):
    """The bridge starts from the SUM of the caller's revenue rows -- 300 + 160, not 300."""
    assert dcf.at("Total revenue", col=3) == pytest.approx(460.0)
    assert dcf.at("Projected revenue", col=4) == pytest.approx(460.0 * 1.06)


def test_sensitivity_grid_centre_equals_the_base_case(dcf):
    ws = dcf.ws
    grid = [(c.row, c.column) for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=(SUMPRODUCT(")]
    rows = sorted({r for r, _ in grid})
    cols = sorted({c for _, c in grid})
    assert (len(rows), len(cols)) == (5, 5)
    centre = ws.cell(rows[2], cols[2]).coordinate
    assert dcf.value(centre) == pytest.approx(dcf.at("Implied value per share"), abs=1e-9)


def test_sensitivity_grid_moves_the_right_way(dcf):
    ws = dcf.ws
    grid = [(c.row, c.column) for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=(SUMPRODUCT(")]
    rows = sorted({r for r, _ in grid})
    cols = sorted({c for _, c in grid})
    across = [dcf.value(ws.cell(rows[2], c).coordinate) for c in cols]
    down = [dcf.value(ws.cell(r, cols[2]).coordinate) for r in rows]
    assert across == sorted(across), "value must rise with terminal growth"
    assert down == sorted(down, reverse=True), "value must fall as WACC rises"


def test_income_statement_arithmetic_ties_out():
    data, _ = modeling.build({
        "model_type": "income_statement",
        "periods": ["FY2025"],
        "sections": {
            "revenue": [{"label": "Intermodal haulage", "values": [800.0]},
                        {"label": "Bulk commodity haulage", "values": [200.0]}],
            "cost_of_revenue": [{"label": "Crew and fuel", "values": [400.0]}],
            "operating_expenses": [{"label": "Yard and dispatch overhead", "values": [100.0]}],
        },
        "assumptions": {"tax_rate": 0.25},
    })
    ev = sheet(data)
    assert ev.at("Total revenue") == 1000.0
    assert ev.at("Gross profit") == 600.0
    assert ev.at("Operating income (EBIT)") == 500.0
    assert ev.at("Income tax expense") == pytest.approx(125.0)
    assert ev.at("Net income") == pytest.approx(375.0)


def test_balance_check_evaluates_to_zero_when_the_sheet_balances():
    data, _ = modeling.build({
        "model_type": "balance_sheet",
        "periods": ["FY2025"],
        "sections": {
            "assets": [{"label": "Regulatory assets", "values": [340.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [180.0]}],
            "equity": [{"label": "Common shareholders' capital", "values": [160.0]}],
        },
    })
    ev = sheet(data)
    assert ev.at("Check: assets - liabilities - equity (must be 0)") == 0.0


def test_balance_check_is_non_zero_when_it_does_not_balance():
    """The check has to be capable of failing, or it proves nothing."""
    data, _ = modeling.build({
        "model_type": "balance_sheet",
        "periods": ["FY2025"],
        "sections": {
            "assets": [{"label": "Regulatory assets", "values": [340.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [180.0]}],
            "equity": [{"label": "Common shareholders' capital", "values": [150.0]}],
        },
    })
    ev = sheet(data)
    assert ev.at("Check: assets - liabilities - equity (must be 0)") == 10.0


def test_cash_flow_rolls_the_closing_balance_into_the_next_period():
    data, _ = modeling.build({
        "model_type": "cash_flow",
        "periods": ["FY2024", "FY2025"],
        "sections": {
            "operating": [{"label": "Cash from customers net of suppliers",
                           "values": [90.0, 105.0]}],
            "investing": [{"label": "Turbine overhaul spend", "values": [-40.0, -52.0]}],
        },
        "assumptions": {"opening_cash": 25.0},
    })
    ev = sheet(data)
    assert ev.at("Ending cash", col=2) == 75.0            # 25 + 90 - 40
    assert ev.at("Beginning cash", col=3) == 75.0         # rolled forward
    assert ev.at("Ending cash", col=3) == 128.0           # 75 + 105 - 52


def test_three_statement_cash_tie_out_evaluates_to_zero():
    data, _ = modeling.build({
        "model_type": "three_statement",
        "periods": ["FY2025"],
        "forecast_periods": ["FY2026"],
        "sections": {
            "revenue": [{"label": "Intermodal haulage", "values": [1000.0]}],
            "cost_of_revenue": [{"label": "Crew and fuel", "values": [400.0]}],
            "operating": [{"label": "Cash from customers net of suppliers", "values": [90.0]}],
            "assets": [{"label": "Treasury float", "values": [115.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [200.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [200.0]}],
            "equity": [{"label": "Accumulated surplus", "values": [115.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.10, "cost_growth": 0.05,
                        "opening_cash": 25.0},
    })
    bs = sheet(data, "Balance Sheet")
    tie = "Check: balance-sheet cash - cash-flow ending cash (must be 0)"
    assert bs.at(tie, col=2) == 0.0
