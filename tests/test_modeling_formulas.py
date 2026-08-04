"""Evaluate a generated workbook's own formulas and check the answer against arithmetic
computed independently here.

The other modeling tests assert that derived cells ARE formulas. These assert the formulas
are RIGHT -- that they reference the cells they meant to and compose into the valuation they
claim. openpyxl never evaluates anything, so without this the engine could emit a
well-formed workbook full of off-by-one cell references and every other test would pass.

The evaluator below is a deliberately small Excel subset -- cell refs, ranges, arithmetic, and
the worksheet functions the templates actually emit.

How it stays small: `_expr` ends in `eval()` with no globals dict, so names resolve against THIS
module's globals. A worksheet function is therefore just a module-level `def` here -- no parser
branch -- as long as its arguments survive substitution as Python values. That is why a range
substitutes to a **list literal** rather than to its own sum: `SUM(B5:B9)` and `MIN(B10,C12)` and
`NPV(rate,B5:B9)` then all fall out of ordinary function calls.

An earlier version summed ranges during substitution and deleted the text `SUM(`, with
`MEDIAN`/`MIN`/`MAX` handled by a regex anchored to the start of the formula. That quietly got
three things wrong, all of which a debt schedule would have hit: `MIN(B10,C12)` matched the range
regex at offset 0 and **ignored its second argument**, `SUM(B5:B9,C3)` evaluated to a Python tuple,
and `=B5/MEDIAN(C1:C9)` raised `NameError` because the aggregate was not the leading token.
"""

import datetime  # noqa: F401 -- resolved by the eval() in _expr when a date cell is substituted
import io
import math
import re
import statistics

import openpyxl
import pytest
from openpyxl.utils import column_index_from_string, get_column_letter

from server import modeling

CELL = re.compile(r"\$?([A-Z]{1,2})\$?(\d+)")
RANGE = re.compile(r"\$?([A-Z]{1,2})\$?(\d+):\$?([A-Z]{1,2})\$?(\d+)")
CROSS_SHEET = re.compile(r"'([^']+)'!(\$?[A-Z]{1,2}\$?\d+)")


# --- worksheet functions, callable straight from an emitted formula ----------------------

class Arr(list):
    """A substituted range, with element-wise arithmetic.

    Excel evaluates an array expression term by term, which the DCF sensitivity grid depends on:
    `SUMPRODUCT(fcf_range, (1+wacc)^-year_range)` raises the discount base to each year in turn.
    A plain list cannot do that, so ranges substitute as `Arr([...])` -- the constructor call is
    emitted into the expression text and `eval` resolves it from this module.

    Note `__add__` is element-wise, not list concatenation.
    """

    def _map(self, fn):
        return Arr(fn(v) for v in self)

    def _zip(self, other, fn):
        if isinstance(other, list):
            return Arr(fn(a, b) for a, b in zip(self, other))
        return Arr(fn(v, other) for v in self)

    def __neg__(self):
        return self._map(lambda v: -v)

    def __add__(self, o):
        return self._zip(o, lambda a, b: a + b)

    def __radd__(self, o):
        return self._zip(o, lambda a, b: b + a)

    def __sub__(self, o):
        return self._zip(o, lambda a, b: a - b)

    def __rsub__(self, o):
        return self._zip(o, lambda a, b: b - a)

    def __mul__(self, o):
        return self._zip(o, lambda a, b: a * b)

    def __rmul__(self, o):
        return self._zip(o, lambda a, b: b * a)

    def __truediv__(self, o):
        return self._zip(o, lambda a, b: a / b)

    def __rtruediv__(self, o):
        return self._zip(o, lambda a, b: b / a)

    def __pow__(self, o):
        return self._zip(o, lambda a, b: a ** b)

    def __rpow__(self, o):
        return self._zip(o, lambda a, b: b ** a)


# Excel's aggregates ignore blank cells and text. That is not a nicety here: comps writes the
# literal "n/m" into a multiple a company cannot support and relies on the peer statistics
# stepping over it, so `_numbers` is what keeps the harness agreeing with the file it checks.

def _numbers(*args):
    out = []
    for a in args:
        for v in (a if isinstance(a, list) else [a]):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(v)
    return out


def SUM(*args):
    return sum(_numbers(*args))


def AVERAGE(*args):
    return statistics.fmean(_require(_numbers(*args), "AVERAGE"))


def MEDIAN(*args):
    return statistics.median(_require(_numbers(*args), "MEDIAN"))


def MIN(*args):
    return min(_require(_numbers(*args), "MIN"))


def MAX(*args):
    return max(_require(_numbers(*args), "MAX"))


def COUNT(*args):
    """Excel's COUNT: numeric cells only, so the "n/m" a company cannot support drops out --
    which is exactly what makes the count worth printing beside the median."""
    return len(_numbers(*args))


def SUMPRODUCT(*args):
    lists = [a if isinstance(a, list) else [a] for a in args]
    return sum(_product(vals) for vals in zip(*lists))


def _product(vals):
    out = 1.0
    for v in vals:
        out *= v
    return out


def _require(vals, fn):
    if not vals:
        raise AssertionError(f"{fn} over no numeric cells -- the range is blank or all text")
    return vals


def N(v):
    """Excel's N: a number passes through, anything else becomes 0.

    The enterprise value bridge adds minority interest and preferred stock, and most companies
    have neither -- so those cells are blank or read `n/m`. Without N a single absent claim would
    turn the whole EV into an error, which is the opposite of what "this company has no minority
    interest" should mean.
    """
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def ABS(v):
    """Excel's ABS. Used where a percentage is taken against a figure that may be negative -- a
    variance over a budgeted cost divides by the magnitude, or the sign flips twice and reads
    backwards."""
    return abs(v)


def NORMSINV(p):
    """Excel's NORMSINV (the standard normal inverse CDF, aka the z-score for a confidence
    level). The portfolio VaR model derives its z-score from the confidence level the caller
    gave, via this formula, rather than a hardcoded z-score constant for "95%" or "99%" --
    which would be a number nobody supplied sitting in the workbook."""
    return statistics.NormalDist().inv_cdf(p)


def EXP(v):
    """Excel's EXP. The bond model's hazard-rate survival probability is exp(-hazard * t) --
    a closed-form reduced-form credit model, not an iterative solve, so it needs no goal-seek
    and no circularity switch."""
    return math.exp(v)


def SQRT(v):
    """Excel's SQRT. The portfolio VaR model's square-root-of-time scaling from an annualised
    volatility to the given horizon."""
    return math.sqrt(v)


def CHOOSE(index, *branches):
    return branches[int(index) - 1]


def COUNTIF(rng, criteria):
    """Count cells matching a criteria string like ">0" or "<=100".

    Excel takes the criteria as text, which survives substitution untouched -- the cell regex needs
    a letter followed by digits, and `">0"` has neither -- so this only has to parse the operator.
    """
    text = str(criteria).strip()
    for op in ("<=", ">=", "<>", "<", ">", "="):
        if text.startswith(op):
            threshold = float(text[len(op):])
            test = {"<=": lambda v: v <= threshold, ">=": lambda v: v >= threshold,
                    "<>": lambda v: v != threshold, "<": lambda v: v < threshold,
                    ">": lambda v: v > threshold, "=": lambda v: v == threshold}[op]
            return sum(1 for v in _numbers(rng) if test(v))
    threshold = float(text)
    return sum(1 for v in _numbers(rng) if v == threshold)


def NPV(rate, *args):
    # Excel discounts the FIRST value at t=1, not t=0. Getting this wrong would make the harness
    # disagree with the workbook by one period of discounting.
    vals = _numbers(*args)
    return sum(v / (1 + rate) ** (i + 1) for i, v in enumerate(vals))


def SLN(cost, salvage, life):
    return (cost - salvage) / life


def DDB(cost, salvage, life, period, factor=2.0):
    """Double-declining balance, floored so accumulated depreciation never passes salvage."""
    book, rate = cost, factor / life
    for _ in range(int(period) - 1):
        book -= min(book * rate, max(0.0, book - salvage))
    return min(book * rate, max(0.0, book - salvage))


def PMT(rate, nper, pv, fv=0.0):
    """Excel's sign convention: a loan taken in as positive pv repays as a negative payment."""
    if rate == 0:
        return -(pv + fv) / nper
    f = (1 + rate) ** nper
    return -(pv * f + fv) * rate / (f - 1)


def IPMT(rate, per, nper, pv, fv=0.0):
    balance = pv
    payment = PMT(rate, nper, pv, fv)
    interest = -balance * rate
    for _ in range(int(per) - 1):
        balance += payment + interest
        interest = -balance * rate
    return interest


def PPMT(rate, per, nper, pv, fv=0.0):
    return PMT(rate, nper, pv, fv) - IPMT(rate, per, nper, pv, fv)


def IRR(values, guess=0.1):  # noqa: ARG001 -- Excel takes a guess; bisection does not need it
    """Bracketed bisection over the sign change.

    Deliberately not Newton: a cash-flow stream with several sign changes admits several roots,
    and Newton's answer depends on where it starts. Bisection over an explicit bracket is
    reproducible, which is what a test needs. Compare with a loose tolerance -- Excel's own
    iteration may settle on a different root of the same polynomial.
    """
    vals = _numbers(values)

    def npv_at(r):
        return sum(v / (1 + r) ** i for i, v in enumerate(vals))

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv_at(lo), npv_at(hi)
    if f_lo * f_hi > 0:
        raise AssertionError("IRR: no sign change in [-99.99%, 1000%] -- the stream has no root")
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv_at(mid)
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def XIRR(values, dates, guess=0.1):  # noqa: ARG001
    """Irregular-date IRR on Excel's fixed 365-day basis.

    `dates` arrive as datetimes because `value()` returns a non-string cell unchanged, so this
    must consume them itself -- a date must never reach the numeric substitution.
    """
    vals = _numbers(values)
    days = [(d - dates[0]).days / 365.0 for d in dates]

    def npv_at(r):
        return sum(v / (1 + r) ** t for v, t in zip(vals, days))

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv_at(lo), npv_at(hi)
    if f_lo * f_hi > 0:
        raise AssertionError("XIRR: no sign change in [-99.99%, 1000%]")
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv_at(mid)
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def _split_args(expr, start):
    """Split a call's arguments at top-level commas. Returns (args, index past the ')').

    Needed because a non-greedy regex mis-splits the moment an argument contains its own call or
    comma -- which IF's arms routinely do.
    """
    args, depth, cur, i = [], 0, "", start
    while i < len(expr):
        c = expr[i]
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                args.append(cur)
                return args, i + 1
            depth -= 1
        elif c == "," and depth == 0:
            args.append(cur)
            cur = ""
            i += 1
            continue
        cur += c
        i += 1
    raise AssertionError(f"unbalanced parentheses from offset {start}: {expr}")


class Evaluator:
    """Holds the whole workbook so a cross-sheet reference resolves on the sheet it names,
    which is exactly what the three-statement links depend on being right."""

    def __init__(self, wb, ws, memo=None):
        self.wb = wb
        self.ws = ws
        # Shared across the sheets of one workbook. Every reference otherwise re-walks its whole
        # subtree, which is exponential in chain depth -- fine for a DCF, not for a schedule whose
        # every period references several prior rows. Safe because cycles are rejected below and
        # the cells never change while a test runs.
        self.memo = {} if memo is None else memo

    def on(self, name):
        return Evaluator(self.wb, self.wb[name], self.memo)

    def _cells(self, m):
        c0, r0, c1, r1 = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
        return [f"{get_column_letter(c)}{r}"
                for c in range(column_index_from_string(c0), column_index_from_string(c1) + 1)
                for r in range(r0, r1 + 1)]

    def value(self, coord, seen=frozenset()):
        key = (self.ws.title, coord)
        if key in seen:
            # `seen` is the current ancestor chain, so a diamond is fine and only a true cycle
            # lands here. A model that needs Excel's iterative solve cannot be checked by this
            # harness at all -- this is a one-pass walk with no fixed point -- so the failure is
            # deliberately loud rather than a silently wrong number.
            raise AssertionError(f"circular reference through {self.ws.title}!{coord}")
        if key in self.memo:
            return self.memo[key]
        raw = self.ws[coord].value
        if not isinstance(raw, str):
            out = raw or 0
        elif not raw.startswith("="):
            out = raw
        else:
            out = self._expr(raw[1:], seen | {key})
        self.memo[key] = out
        return out

    def _in_range(self, coord, seen):
        """A cell as it appears inside a range.

        Blanks stay `None` rather than becoming 0. `value()` maps an empty cell to 0, which is
        right for a bare reference but wrong inside an aggregate -- Excel's MEDIAN ignores a blank
        and would otherwise be dragged toward zero by it. The slot is kept rather than dropped so
        two ranges in one SUMPRODUCT stay aligned.
        """
        if self.ws[coord].value is None:
            return None
        return self.value(coord, seen)

    def _if(self, expr, seen):
        """Expand IF(cond, a, b) by evaluating only the arm that is taken.

        It cannot be an ordinary function like the others: Python evaluates both arguments, and
        the commonest reason to emit IF is a divide guard -- `IF(B7=0,0,B5/B7)` would raise
        ZeroDivisionError exactly where Excel short-circuits. So the arms stay as text until one
        is chosen. Innermost-first, so a nested IF in the discarded arm is never evaluated.
        """
        while True:
            i = expr.find("IF(")
            if i < 0 or (i > 0 and (expr[i - 1].isalnum() or expr[i - 1] == "_")):
                # not found, or part of a longer name -- leave it to eval to complain
                return expr
            args, j = _split_args(expr, i + 3)
            if len(args) != 3:
                raise AssertionError(f"IF needs 3 arguments, got {len(args)}: {expr[i:j]}")
            cond, a, b = args
            # Excel's equality and inequality operators are not Python's.
            cond_py = re.sub(r"(?<![<>=!])=(?!=)", "==", cond).replace("<>", "!=")
            taken = a if self._expr(cond_py, seen) else b
            expr = expr[:i] + repr(self._expr(taken, seen)) + expr[j:]

    def _expr(self, expr, seen):
        # Cross-sheet refs first: they must not be seen by the plain-cell substitution,
        # which would resolve them against the wrong sheet.
        expr = CROSS_SHEET.sub(
            lambda m: repr(self.on(m.group(1)).value(m.group(2).replace("$", ""), seen)), expr)
        if "IF(" in expr:
            expr = self._if(expr, seen)
        # A range becomes a list, not its sum, so the worksheet functions above receive what
        # Excel would pass them -- and a range used bare in arithmetic is a visible TypeError
        # rather than a silent implicit sum.
        expr = RANGE.sub(
            lambda m: f"Arr({[self._in_range(x, seen) for x in self._cells(m)]!r})", expr)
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


def independent_dcf(base_revenue, years, a, mid_year=True):
    """The same DCF, written here from scratch. If this and the workbook agree, the
    workbook's cell references are right.

    Mid-year by default, matching the engine. Cash flows arrive THROUGH the year, so discounting
    them all at a full year understates the explicit period by (1+WACC)^0.5 - 1 -- 3.9% at this
    fixture's 8% WACC, and always in the same direction. The terminal value takes the SAME factor
    as year N, which is the consistent treatment: a perpetuity of mid-year cash flows is worth
    (1+WACC)^0.5 more than one of year-end cash flows.
    """
    offset = 0.5 if mid_year else 0.0
    prev, pv, fcf, rev = base_revenue, 0.0, None, base_revenue
    nwc_drag = 0.0
    for t in range(1, years + 1):
        rev = prev * (1 + a["revenue_growth"])
        nwc_drag = (rev - prev) * a["nwc_pct_revenue"]
        fcf = (rev * a["ebit_margin"] * (1 - a["tax_rate"])
               + rev * a["da_pct_revenue"]
               - rev * a["capex_pct_revenue"]
               - nwc_drag)
        pv += fcf / (1 + a["wacc"]) ** (t - offset)
        prev = rev

    # Normalise the terminal year before capitalising it: year N's working-capital investment is
    # sized to the FORECAST growth rate, and feeding that into a perpetuity growing at a different
    # rate carries the forecast's drag forever.
    g_t = a["terminal_growth"]
    normalised = fcf + nwc_drag - rev * (g_t / (1 + g_t)) * a["nwc_pct_revenue"]
    tv = normalised * (1 + a["terminal_growth"]) / (a["wacc"] - a["terminal_growth"])
    ev = pv + tv / (1 + a["wacc"]) ** (years - offset)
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
            if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
    rows = sorted({r for r, _ in grid})
    cols = sorted({c for _, c in grid})
    assert (len(rows), len(cols)) == (5, 5)
    centre = ws.cell(rows[2], cols[2]).coordinate
    assert dcf.value(centre) == pytest.approx(dcf.at("Implied value per share"), abs=1e-9)


def test_sensitivity_grid_moves_the_right_way(dcf):
    ws = dcf.ws
    grid = [(c.row, c.column) for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
    rows = sorted({r for r, _ in grid})
    cols = sorted({c for _, c in grid})
    across = [dcf.value(ws.cell(rows[2], c).coordinate) for c in cols]
    down = [dcf.value(ws.cell(r, cols[2]).coordinate) for r in rows]
    assert across == sorted(across), "value must rise with terminal growth"
    assert down == sorted(down, reverse=True), "value must fall as WACC rises"


def _exit_dcf(**over):
    a = {k: v for k, v in DCF_ASSUMPTIONS.items() if k != "terminal_growth"}
    a["exit_multiple"] = 9.0
    a.update(over)
    data, _ = modeling.build({
        "model_type": "dcf",
        "company": "Northern Grid Co",
        "periods": ["FY2023", "FY2024"],
        "forecast_periods": ["FY2025", "FY2026", "FY2027"],
        "sections": {"revenue": [{"label": "Turbine capacity payments",
                                  "values": [400.0, 460.0]}]},
        "assumptions": a,
    })
    return sheet(data)


def _grid(s):
    cells = [(c.row, c.column) for row in s.ws.iter_rows() for c in row
             if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
    return sorted({r for r, _ in cells}), sorted({c for _, c in cells})


def test_an_exit_multiple_dcf_gets_a_sensitivity_of_its_own():
    """It used to get none at all. That was defensible -- a WACC x growth grid would have
    contradicted a bridge built on an exit multiple -- but it left the reader a single point
    estimate for the assumption most open to argument in the room."""
    s = _exit_dcf()
    rows, cols = _grid(s)
    assert (len(rows), len(cols)) == (5, 5)
    label = s.ws.cell(rows[0] - 1, 1).value
    assert "exit multiple" in label and "WACC" in label


def test_the_exit_multiple_grid_centres_on_the_model():
    """The property that makes a grid trustworthy: perturbing by zero must reproduce the answer
    printed above it. It holds because the grid always perturbs whichever method DRIVES the
    bridge, never the cross-check sitting beside it."""
    s = _exit_dcf()
    rows, cols = _grid(s)
    centre = s.value(s.ws.cell(rows[2], cols[2]).coordinate)
    assert centre == pytest.approx(s.at("Implied value per share"), abs=1e-9)


def test_the_exit_multiple_grid_moves_the_right_way():
    s = _exit_dcf()
    rows, cols = _grid(s)
    across = [s.value(s.ws.cell(rows[2], c).coordinate) for c in cols]
    down = [s.value(s.ws.cell(r, cols[2]).coordinate) for r in rows]
    assert across == sorted(across), "value must rise with the exit multiple"
    assert down == sorted(down, reverse=True), "value must fall as WACC rises"


def test_gordon_still_drives_the_grid_when_both_methods_are_supplied():
    """Gordon drives the bridge in that case and the exit multiple is a cross-check, so growth
    has to be the axis -- a multiple axis would centre on a number the model never printed."""
    s = _exit_dcf(terminal_growth=0.02)
    rows, cols = _grid(s)
    assert "terminal growth" in s.ws.cell(rows[0] - 1, 1).value
    centre = s.value(s.ws.cell(rows[2], cols[2]).coordinate)
    assert centre == pytest.approx(s.at("Implied value per share"), abs=1e-9)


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


def test_three_statement_checks_hold_in_every_column_not_just_the_first():
    """The regression whose absence let a broken forecast column ship.

    A three-statement model with forecast periods used to write `assets - liabilities - equity`
    across the forecast column and read **-625** there: only cash and retained earnings project,
    so each subtotal summed its driven rows and took the undriven ones as zero. Equity moved,
    assets and liabilities did not, and the one relationship this model type exists to prove was
    visibly false on the face of the sheet.

    Three assertions missed it, all of them true. The tie-out test below evaluates column 2. The
    role-link test asserts a formula *string* in column 3 and never evaluates it. And the
    no-fabrication audit's own three-statement spec carries no `forecast_periods` at all, so it
    never builds a forecast column.

    Hence this: walk EVERY column, and wherever a check was written, require it to be zero. A
    check is now written only where it can be honest -- so this also pins that the engine
    withholds one rather than printing a false one.
    """
    spec = {
        "model_type": "three_statement",
        "periods": ["FY2024", "FY2025"],
        "forecast_periods": ["FY2026", "FY2027"],
        "sections": {
            "revenue": [{"label": "Intermodal haulage", "values": [900.0, 1000.0]}],
            "cost_of_revenue": [{"label": "Crew and fuel", "values": [360.0, 400.0]}],
            "operating": [{"label": "Cash from customers", "values": [80.0, 90.0]}],
            # Cash ties to the cash flow by construction: opening 25 + 80 = 105, then + 90 = 195.
            # Equity is then whatever makes each column balance, so a non-zero check below is the
            # engine's fault and not the fixture's.
            "assets": [{"label": "Treasury float", "values": [105.0, 195.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [200.0, 200.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [185.0, 200.0]}],
            "equity": [{"label": "Accumulated surplus", "values": [120.0, 195.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.10, "cost_growth": 0.05,
                        "opening_cash": 25.0},
    }
    data, summary = modeling.build(spec)
    bs = sheet(data, "Balance Sheet")
    checks = ("Check: assets - liabilities - equity (must be 0)",
              "Check: balance-sheet cash - cash-flow ending cash (must be 0)")

    written = 0
    for label in checks:
        row = bs.row_for(label)
        for c in range(2, 2 + len(spec["periods"]) + len(spec["forecast_periods"])):
            if bs.ws.cell(row, c).value is None:
                continue
            written += 1
            assert bs.at(label, col=c) == 0, f"{label} is non-zero in column {c}"
    # Both checks across both historical columns. If this drops the engine has stopped
    # proving the thing, and every assertion above would still pass vacuously.
    assert written == 4, f"expected 4 evaluated checks, got {written}"

    # And the withheld forecast columns are reported, not silently absent.
    blocks = [o["block"] for o in summary["omitted"]]
    assert "forecast columns on the balance sheet" in blocks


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


# --- the evaluator itself ----------------------------------------------------------------
#
# The harness is the thing every other formula test trusts, so its own arithmetic is pinned
# here. Each case below was a real defect: ranges used to substitute to their own sum, which
# made a second argument invisible, and the aggregates were matched by a regex anchored to the
# start of the formula. A debt schedule -- `MIN(available cash, outstanding balance)` -- would
# have been checked against silently wrong numbers.

def scratch(cells):
    wb = openpyxl.Workbook()
    ws = wb.active
    for coord, val in cells.items():
        ws[coord] = val
    return Evaluator(wb, ws)


INPUTS = {"B1": 500.0, "B2": 120.0, "B5": 10.0, "B6": 20.0, "B7": 30.0, "C3": 5.0}


@pytest.mark.parametrize("formula,expected", [
    ("=MIN(B1,B2)", 120.0),          # both arguments, not just the first
    ("=MIN(B1,0)", 0.0),             # a scalar second argument
    ("=MAX(B5,B6,B7)", 30.0),
    ("=SUM(B5:B7,C3)", 65.0),        # a range AND a cell in one call
    ("=B1/MEDIAN(B5:B7)", 25.0),     # an aggregate that is not the leading token
    ("=SUM(B5:B7)", 60.0),
    ("=AVERAGE(B5:B7)", 20.0),
    ("=SUMPRODUCT(B5:B7,B5:B7)", 1400.0),
])
def test_evaluator_arithmetic(formula, expected):
    ev = scratch({**INPUTS, "Z1": formula})
    assert ev.value("Z1") == pytest.approx(expected)


def test_aggregates_skip_text_and_blanks_like_excel():
    """comps writes "n/m" into ranges the peer statistics run over."""
    ev = scratch({"B1": 10.0, "B2": "n/m", "B3": None, "B4": 20.0, "Z1": "=MEDIAN(B1:B4)"})
    assert ev.value("Z1") == pytest.approx(15.0)


def test_an_aggregate_over_nothing_numeric_is_an_error_not_a_zero():
    ev = scratch({"B1": "n/m", "B2": "n/m", "Z1": "=MEDIAN(B1:B2)"})
    with pytest.raises(AssertionError, match="no numeric cells"):
        ev.value("Z1")


def test_a_circular_reference_fails_loudly():
    """A model needing Excel's iterative solve cannot be checked here at all -- so say so."""
    ev = scratch({"B1": "=B2+1", "B2": "=B1+1"})
    with pytest.raises(AssertionError, match="circular reference"):
        ev.value("B1")


def test_a_diamond_is_not_a_cycle():
    """Two rows referencing one assumption is ordinary, and must not trip the cycle guard."""
    ev = scratch({"B1": 5.0, "B2": "=B1*2", "B3": "=B1*3", "B4": "=B2+B3"})
    assert ev.value("B4") == pytest.approx(25.0)


# --- IF: only the taken arm is evaluated -------------------------------------------------

def test_if_short_circuits_a_divide_guard():
    """The reason IF cannot be an ordinary Python function: both arms would be evaluated, and
    the untaken one here divides by zero."""
    ev = scratch({"B5": 10.0, "B7": 0.0, "Z1": "=IF(B7=0,0,B5/B7)"})
    assert ev.value("Z1") == 0


def test_if_takes_the_other_arm_when_the_condition_is_false():
    ev = scratch({"B5": 10.0, "B7": 4.0, "Z1": "=IF(B7=0,0,B5/B7)"})
    assert ev.value("Z1") == pytest.approx(2.5)


def test_if_handles_excel_inequality_and_nesting():
    ev = scratch({"B1": 5.0, "Z1": "=IF(B1<>0,IF(B1>3,100,200),300)"})
    assert ev.value("Z1") == 100


def test_if_composes_inside_a_larger_expression():
    ev = scratch({"B1": 5.0, "B2": 2.0, "Z1": "=B2*IF(B1>3,10,1)+1"})
    assert ev.value("Z1") == pytest.approx(21.0)


# --- financial functions the later models emit -------------------------------------------

def test_npv_discounts_the_first_value_at_one_period():
    ev = scratch({"B1": 100.0, "B2": 100.0, "Z1": "=NPV(0.1,B1:B2)"})
    assert ev.value("Z1") == pytest.approx(100 / 1.1 + 100 / 1.21)


def test_irr_recovers_a_known_rate():
    # -1000 now, then 500/500/500: an IRR whose NPV is zero by construction.
    ev = scratch({"B1": -1000.0, "B2": 500.0, "B3": 500.0, "B4": 500.0, "Z1": "=IRR(B1:B4)"})
    r = ev.value("Z1")
    assert sum(v / (1 + r) ** i
               for i, v in enumerate([-1000.0, 500.0, 500.0, 500.0])) == pytest.approx(0, abs=1e-6)


def test_irr_without_a_sign_change_is_an_error():
    ev = scratch({"B1": 100.0, "B2": 100.0, "Z1": "=IRR(B1:B2)"})
    with pytest.raises(AssertionError, match="no sign change"):
        ev.value("Z1")


def test_xirr_uses_the_dates_and_a_365_basis():
    from datetime import datetime
    ev = scratch({"B1": -1000.0, "B2": 1200.0,
                  "C1": datetime(2025, 1, 1), "C2": datetime(2026, 1, 1),
                  "Z1": "=XIRR(B1:B2,C1:C2)"})
    # One year apart on a 365 basis, so the rate is simply 20% less a leap-day-free rounding.
    assert ev.value("Z1") == pytest.approx(0.2, abs=1e-3)


def test_straight_line_and_declining_balance_depreciation():
    ev = scratch({"Z1": "=SLN(1000,100,9)", "Z2": "=DDB(1000,100,5,1)"})
    assert ev.value("Z1") == pytest.approx(100.0)
    assert ev.value("Z2") == pytest.approx(400.0)          # 1000 * 2/5


def test_loan_payment_splits_into_interest_and_principal():
    ev = scratch({"Z1": "=PMT(0.05,10,1000)", "Z2": "=IPMT(0.05,1,10,1000)",
                  "Z3": "=PPMT(0.05,1,10,1000)"})
    pmt, ipmt, ppmt = ev.value("Z1"), ev.value("Z2"), ev.value("Z3")
    assert pmt < 0                                          # Excel's sign convention
    assert ipmt == pytest.approx(-50.0)                     # first period: 1000 * 5%
    assert ppmt == pytest.approx(pmt - ipmt)


def test_choose_selects_a_scenario():
    ev = scratch({"B1": 2.0, "Z1": "=CHOOSE(B1,10,20,30)"})
    assert ev.value("Z1") == 20


# --- the perpetuity has to be defined -------------------------------------------------------

def _dcf_spec(**over):
    a = {"revenue_growth": 0.05, "ebit_margin": 0.2, "tax_rate": 0.25, "da_pct_revenue": 0.05,
         "capex_pct_revenue": 0.05, "nwc_pct_revenue": 0.01, "net_debt": 200.0,
         "shares_outstanding": 100.0, "wacc": 0.09, "terminal_growth": 0.025}
    a.update(over)
    return {"model_type": "dcf", "company": "X", "units": "USD m", "periods": ["FY2024"],
            "forecast_periods": ["FY2025", "FY2026", "FY2027"],
            "sections": {"revenue": [{"label": "R", "values": [1000.0]}]}, "assumptions": a}


def test_terminal_growth_above_the_discount_rate_is_refused():
    """Gordon growth needs g < WACC. Above it the perpetuity is undefined, and this used to build
    happily and return -34.75 per share -- a nonsense valuation with no warning attached."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(_dcf_spec(wacc=0.08, terminal_growth=0.12))
    assert any("below the discount rate" in p for p in exc.value.problems)


def test_terminal_growth_equal_to_the_discount_rate_is_refused():
    with pytest.raises(modeling.SpecIncomplete):
        modeling.build(_dcf_spec(wacc=0.08, terminal_growth=0.08))


def test_an_exit_multiple_needs_no_growth_check():
    """The exit-multiple route has no perpetuity, so a high growth rate is only a forecast input."""
    spec = _dcf_spec(wacc=0.08, exit_multiple=9.0)
    del spec["assumptions"]["terminal_growth"]
    modeling.build(spec)


def test_the_sensitivity_grid_degrades_to_nm_where_growth_crosses_the_discount_rate():
    """The grid steps WACC down and growth up, so a low-WACC model crosses g >= w in the corner.
    Unguarded it printed -2.3e17 in one cell and #DIV/0! in another, on the page a client looks
    at longest."""
    s = sheet(modeling.build(_dcf_spec(wacc=0.065, terminal_growth=0.05))[0])
    cells = [(c.row, c.column) for row in s.ws.iter_rows() for c in row
             if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
    values = [s.value(s.ws.cell(r, c).coordinate) for r, c in cells]
    assert "n/m" in values, "the crossing cells must read n/m"
    numeric = [v for v in values if not isinstance(v, str)]
    assert numeric, "the rest of the grid must still compute"
    assert all(v > 0 for v in numeric), f"no negative value per share: {numeric}"


def test_the_sheet_carries_its_own_growth_check_for_the_derived_wacc_path():
    """WACC can be derived from CAPM components, where validation cannot see it -- so the sheet
    states the constraint itself."""
    s = sheet(modeling.build(_dcf_spec())[0])
    assert s.at("Check: WACC less terminal growth (must be above 0)") == pytest.approx(0.065)


# --- disclosures a valuation reviewer asks for ------------------------------------------------

def test_the_terminal_value_share_of_enterprise_value_is_on_the_page():
    """A DCF where the terminal value is 84% of EV is a terminal-multiple bet with five years of
    decoration in front of it, and the reader is entitled to know which they are looking at."""
    s = sheet(modeling.build(_dcf_spec())[0])
    share = s.at("Terminal value as % of enterprise value")
    assert share == pytest.approx(s.at("PV of terminal value") / s.at("Enterprise value"))
    assert 0.5 < share < 1.0


def test_each_terminal_method_is_expressed_in_the_others_units():
    """The first question about a Gordon TV is 'what exit multiple is that?', and about an exit
    multiple 'what growth is baked in?'. Both cells already sat adjacent and were never divided."""
    s = sheet(modeling.build(_dcf_spec(exit_multiple=9.0))[0])
    implied_mult = s.at("Cross-check: exit multiple implied by the Gordon terminal value")
    implied_g = s.at("Cross-check: perpetuity growth implied by the exit multiple")
    assert 1.0 < implied_mult < 40.0
    assert -0.05 < implied_g < s.at("Check: WACC less terminal growth (must be above 0)") + 0.09


# --- valuation conventions ----------------------------------------------------------------
#
# Not arithmetic: these are the conventions a practitioner applies without being asked, and a
# client running the same model in their own sheet notices immediately when they are missing.

import math


def _last_fcf(s):
    """The final forecast column's unlevered free cash flow -- what the terminal value is built
    from before normalisation."""
    row = next(c.row for c in s.ws["A"] if c.value == "Unlevered free cash flow")
    cols = [c.column for c in s.ws[row]
            if isinstance(c.value, str) and c.value.startswith("=")]
    return s.value(s.ws.cell(row, max(cols)).coordinate)


def test_mid_year_discounting_is_the_default():
    s = sheet(modeling.build(_dcf_spec())[0])
    ws = s.ws
    row = next(c.row for c in ws["A"] if c.value == "Discounting convention")
    assert ws.cell(row, 2).value == "mid-year"


def test_mid_year_lifts_enterprise_value_by_exactly_the_half_year_factor():
    """Cash flows arrive THROUGH the year. Discounting them all at a full year understated the
    valuation by (1+WACC)^0.5 - 1 -- 4.4% at a 9% WACC -- in the same direction every time.

    An EXACT ratio is the assertion worth making: it proves every explicit cash flow AND the
    terminal value moved by the same factor, which is what 'applied consistently' means."""
    mid = sheet(modeling.build(_dcf_spec())[0]).at("Enterprise value")
    year_end = sheet(modeling.build(
        _dcf_spec(mid_year_convention=False))[0]).at("Enterprise value")
    assert mid / year_end == pytest.approx(math.sqrt(1 + 0.09), abs=1e-9)


def test_the_year_end_convention_is_available_and_labelled():
    """For a caller whose cash flows genuinely do arrive at the period end."""
    s = sheet(modeling.build(_dcf_spec(mid_year_convention=False))[0])
    row = next(c.row for c in s.ws["A"] if c.value == "Discounting convention")
    assert s.ws.cell(row, 2).value == "year-end"


def test_the_sensitivity_grid_uses_the_same_convention_as_the_model():
    """The grid recomputes discounting inline rather than reading the discount-factor row, so a
    convention change has to reach it too -- or its centre cell stops equalling the model above
    it, which is the one property that makes the grid trustworthy."""
    for mid in (True, False):
        s = sheet(modeling.build(_dcf_spec(mid_year_convention=mid))[0])
        cells = [(c.row, c.column) for row in s.ws.iter_rows() for c in row
                 if isinstance(c.value, str) and "SUMPRODUCT(" in c.value]
        rows = sorted({r for r, _ in cells})
        cols = sorted({c for _, c in cells})
        centre = s.value(s.ws.cell(rows[2], cols[2]).coordinate)
        assert centre == pytest.approx(s.at("Implied value per share"), abs=1e-9)


def test_the_terminal_year_is_normalised_before_being_capitalised():
    """Year N's working-capital investment is sized to the FORECAST growth rate. Feeding that
    cash flow into a perpetuity growing at a different rate carries the forecast's drag forever."""
    s = sheet(modeling.build(_dcf_spec(revenue_growth=0.08, terminal_growth=0.02))[0])
    normalised = s.at("Normalised terminal FCF (working capital at the perpetuity growth rate)")
    # Growing slower in perpetuity means LESS working capital to fund, so the normalised figure
    # must exceed the raw year-N cash flow it was built from.
    assert normalised > _last_fcf(s)


def test_normalisation_has_no_effect_when_the_two_growth_rates_agree():
    """The cleanest proof the adjustment is the right shape rather than an arbitrary nudge."""
    g = 0.04
    s = sheet(modeling.build(_dcf_spec(revenue_growth=g, terminal_growth=g))[0])
    normalised = s.at("Normalised terminal FCF (working capital at the perpetuity growth rate)")
    assert normalised == pytest.approx(_last_fcf(s), rel=1e-9)


def test_terminal_capex_against_da_is_disclosed():
    """In a steady state a business reinvests to hold its asset base, so capex converges on D&A.
    Capex well above D&A in perpetuity is internally impossible, and it was invisible."""
    s = sheet(modeling.build(_dcf_spec(capex_pct_revenue=0.05, da_pct_revenue=0.04))[0])
    assert s.at("Check: terminal capex / D&A (steady state is near 1.0x)") == pytest.approx(1.25)
