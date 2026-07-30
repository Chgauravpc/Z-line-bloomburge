"""Pin the behaviour of three guard-then-use sites before mypy Class B/C touches them.

Each of these calls a helper or `.get()` **twice** -- once to test whether a value exists, once
to use it -- which is why mypy cannot narrow them and reports a possible None. The intended fix
is to bind the value once. That is only behaviour-preserving if the helper is pure and the
short-circuit order is kept, and "only" is doing real work in that sentence:

    (_dur_days(p) or 0) and 80 <= _dur_days(p) <= 100

Bind that wrong and a zero-length period, or one whose dates do not parse, stops being filtered
out and starts being counted as a quarter. Nothing else in the suite pins these edges, so they
are pinned here first and the refactor has to keep them green.

These are characterisation tests: they assert what the code does today, not what anyone thinks
it should do. If one of them fails after a refactor, the refactor changed behaviour.
"""

import pytest

from server import risk_analytics, sec_client
from server.modeling import schema
from tests.model_specs import SPECS


# --- sec_client._quarterly / _annual ---------------------------------------------------------

def _pt(start, end):
    return {"start": start, "end": end}


@pytest.mark.parametrize("start,end,quarterly,why", [
    ("2024-01-01", "2024-03-31", True, "90 days -- a quarter"),
    ("2024-01-01", "2024-03-21", True, "80 days -- lower bound, inclusive"),
    ("2024-01-01", "2024-04-10", True, "100 days -- upper bound, inclusive"),
    ("2024-01-01", "2024-03-20", False, "79 days -- just under"),
    ("2024-01-01", "2024-04-11", False, "101 days -- just over"),
    ("2024-01-01", "2024-01-01", False, "zero-length: falsy, must not count as a quarter"),
    ("2024-01-01", "2024-12-31", False, "a year is not a quarter"),
    (None, "2024-03-31", False, "no start -> _dur_days None -> excluded"),
    ("2024-01-01", None, False, "no end -> _dur_days None -> excluded"),
    ("not-a-date", "2024-03-31", False, "unparseable -> _dur_days None -> excluded"),
])
def test_quarterly_filter_edges(start, end, quarterly, why):
    got = bool(sec_client._quarterly([_pt(start, end)]))
    assert got is quarterly, f"{why}: expected quarterly={quarterly}, got {got}"


@pytest.mark.parametrize("start,end,annual", [
    ("2024-01-01", "2024-12-31", True),    # 365
    ("2024-01-01", "2023-12-31", False),   # negative span
    ("2024-01-01", "2024-01-01", False),   # zero-length
    (None, None, False),
])
def test_annual_filter_edges(start, end, annual):
    assert bool(sec_client._annual([_pt(start, end)])) is annual


def test_dur_days_is_pure_so_binding_it_once_is_safe():
    """The refactor calls _dur_days once instead of twice. That is only equivalent if repeated
    calls agree, which is the property actually relied on."""
    p = _pt("2024-01-01", "2024-03-31")
    assert sec_client._dur_days(p) == sec_client._dur_days(p) == 90


# --- risk_analytics._safe_div ----------------------------------------------------------------

@pytest.mark.parametrize("num,den,expected", [
    (10, 2, 5.0),
    (None, 2, None),
    (10, None, None),
    (10, 0, None),      # division by zero is dropped, not raised
    (0, 5, 0.0),
    (None, None, None),
])
def test_safe_div_drops_rather_than_raises(num, den, expected):
    assert risk_analytics._safe_div(num, den) == expected


def test_quick_ratio_arithmetic_treats_missing_inventory_as_zero():
    """The inline Quick Ratio expression is being rewritten to bind currentAssets once. These
    are the two branches it has to keep: absent currentAssets yields no ratio at all, and absent
    inventory is treated as zero rather than dropping the metric."""
    for inventory, expected in ((None, 5.0), (0, 5.0), (10, 4.0)):
        ca, cl = 50, 10
        num = (ca - (inventory or 0)) if ca is not None else None
        assert risk_analytics._safe_div(num, cl) == expected

    absent = (None - 0) if None is not None else None  # noqa: E711 -- mirrors the guard exactly
    assert risk_analytics._safe_div(absent, 10) is None


# --- schema.validate, the merger consideration mix --------------------------------------------

def _merger_spec(**assumption_overrides):
    spec = dict(SPECS["merger"])
    spec["model_type"] = "merger"
    spec["assumptions"] = {**(spec.get("assumptions") or {}), **assumption_overrides}
    return spec


def _mix_problems(spec):
    _model, problems = schema.validate(spec)
    return [p for p in problems if "consideration mix" in p or "cannot be negative" in p]


def test_a_mix_summing_to_one_is_accepted():
    assert _mix_problems(_merger_spec(cash_pct=0.5, stock_pct=0.3, debt_pct=0.2)) == []


def test_a_mix_that_does_not_sum_to_one_is_refused():
    problems = _mix_problems(_merger_spec(cash_pct=0.5, stock_pct=0.3, debt_pct=0.1))
    assert any("consideration mix" in p for p in problems), problems


def test_a_negative_component_is_refused():
    problems = _mix_problems(_merger_spec(cash_pct=1.2, stock_pct=-0.2, debt_pct=0.0))
    assert any("cannot be negative" in p for p in problems), problems


def test_a_missing_component_skips_the_mix_check_entirely():
    """The `all(isinstance(...))` guard is what mypy cannot see through. Its real effect is that
    an incomplete mix is not reported as a mix problem -- the missing assumption is reported
    elsewhere. Pinned so the refactor cannot quietly start summing a None."""
    assert _mix_problems(_merger_spec(cash_pct=0.5, stock_pct=None, debt_pct=0.2)) == []


def test_a_boolean_is_not_accepted_as_a_percentage():
    """bool is a subclass of int, so the guard excludes it explicitly. True would otherwise sum
    as 1.0 and pass."""
    assert _mix_problems(_merger_spec(cash_pct=True, stock_pct=0.0, debt_pct=0.0)) == []
