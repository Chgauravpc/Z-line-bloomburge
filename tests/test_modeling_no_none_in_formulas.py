"""No built workbook may contain the string `None` inside a formula.

This guards a failure mode that is invisible on the page, which is the only kind rule 3.2 of
CLAUDE.md really cares about. Every builder assembles formulas by interpolating row numbers:

    _put(sheet, r_draw, c, f"=MIN({cl}{r_short},{a('revolver_capacity')}-{prev_bal})")

Those row variables are initialised to None and assigned conditionally. If an invariant ever
breaks and one is still None when it reaches an f-string, Python does NOT raise -- it formats
the word "None" into the text and openpyxl stores a broken formula. Excel then shows #NAME? at
best, and at worst the cell is simply wrong while the surrounding sheet looks finished.

Nothing else in the suite catches that. `test_modeling_no_fabrication` walks numeric cells, so a
formula string slips past it; `test_modeling_formulas` evaluates the formulas it is given rather
than asserting they are well-formed. Hence a check of its own.

Written BEFORE the mypy Class C fixes to `templates.py`, deliberately: mypy flags seven of these
row variables as possibly-None in the 13-week sweep, and the question that decides whether those
warnings are real is exactly the one this test answers. It passing today means the invariants
hold for every spec the audit covers, so any later change to those call sites has a baseline to
break.
"""

import io
import re

import pytest
from openpyxl import load_workbook

from server import modeling
from tests.model_specs import SPECS

# `None` as a whole word. A cell reference like NONE1 is not a thing, but bounding the match
# keeps the failure message honest about what was found.
_NONE = re.compile(r"\bNone\b")


@pytest.mark.parametrize("key", sorted(SPECS))
def test_no_model_type_interpolates_none_into_a_formula(key):
    spec = dict(SPECS[key])
    spec["model_type"] = key
    spec.setdefault("company", "Audit Co")
    data, _ = modeling.build(spec)

    broken = []
    for ws in load_workbook(io.BytesIO(data)):
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                # Formulas only. A label is allowed to say "None" -- "Collateral: None" is a
                # legitimate thing for a sheet to state, and flagging it would make this test
                # noisy enough to be switched off.
                if isinstance(v, str) and v.startswith("=") and _NONE.search(v):
                    broken.append(f"{ws.title}!{cell.coordinate}: {v}")

    assert not broken, (
        f"{key}: {len(broken)} formula(s) contain the literal word None, which means a row "
        f"variable was still None when it reached an f-string. Excel will not evaluate these:\n  "
        + "\n  ".join(broken[:10]))
