"""The no-fabrication guarantee, checked across EVERY model type at once.

The per-model suites each audit their own workbook, which leaves a gap the moment a new type is
added: it is audited only if its author remembers to write the test. This walks all of
`schema.MODEL_TYPES` from one place, so a type that fabricates a figure fails here whether or not
anyone thought to check it.

The rule: every numeric cell in every sheet must be a figure the caller supplied. Not "close to",
not "derivable from" -- the same number, or its negation, since sign is presentation and a cost
given as 50 may be laid out as -50. Anything else is the engine inventing data.
"""

import io

import pytest
from openpyxl import load_workbook

from server import modeling
from server.modeling import schema

from tests.model_specs import SPECS

# The single documented exception, and it is not financial data: the first forecast year of the
# DCF's discount-period counter. Every later column is `=prior+1`, so this is the one seed. A
# discount period is an index like a column heading, not a driver -- but it is allowed by VALUE
# and by row label, so nothing else can hide behind the exemption.
_COUNTER_SEED = {("dcf", "Discount period (years)", 1.0)}


def _numbers(obj):
    """Every number anywhere in a spec, however deeply nested."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        yield float(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _numbers(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _numbers(v)


@pytest.mark.parametrize("key", sorted(SPECS))
def test_no_model_type_writes_a_number_the_caller_did_not_supply(key):
    spec = dict(SPECS[key])
    spec["model_type"] = key
    spec.setdefault("company", "Audit Co")
    data, _ = modeling.build(spec)

    supplied = set(_numbers(spec))
    supplied |= {-v for v in supplied}

    unexplained = []
    for ws in load_workbook(io.BytesIO(data)):
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    continue
                if float(v) in supplied:
                    continue
                label = ws.cell(cell.row, 1).value
                if (key, label, float(v)) in _COUNTER_SEED:
                    continue
                unexplained.append(f"{ws.title}!{cell.coordinate} = {v!r} on row {label!r}")
    assert not unexplained, (
        f"{key} wrote {len(unexplained)} number(s) nobody supplied: " + "; ".join(unexplained))


def test_the_audit_covers_every_model_type():
    """Otherwise the guarantee quietly stops applying to whatever was added last."""
    assert set(SPECS) == set(schema.MODEL_TYPES), (
        f"missing specs for {sorted(set(schema.MODEL_TYPES) - set(SPECS))}")


@pytest.mark.parametrize("key", sorted(SPECS))
def test_every_model_type_is_mostly_formula(key):
    """A workbook of literals would pass the audit above and still be useless -- it would be a
    printout, not a model. Every type must derive something."""
    spec = dict(SPECS[key])
    spec["model_type"] = key
    spec.setdefault("company", "Audit Co")
    data, _ = modeling.build(spec)
    formulas = sum(1 for ws in load_workbook(io.BytesIO(data))
                   for row in ws.iter_rows() for c in row
                   if isinstance(c.value, str) and c.value.startswith("="))
    assert formulas > 0, f"{key} produced no live formulas at all"
