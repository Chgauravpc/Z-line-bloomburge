"""Tests for server/modeling/.

The load-bearing assertions are the two guarantees the feature is built on:

  * Derived cells are FORMULAS, never literals. If a number ever appears where a formula
    belongs, something computed it in Python and the audit trail is gone.
  * Line items are the CALLER'S. These tests feed deliberately unusual labels and check
    those exact strings come back with the relationships computed over them -- a template
    that quietly reached for a standard chart of accounts would fail here.
"""

import io

import openpyxl
import pytest

from server import modeling
from server.modeling import schema

# Nothing here is a standard line item. That is the point: if any of these labels fails to
# appear, or a canonical one appears instead, the engine is imposing a chart of accounts.
ODD_REVENUE = [
    {"label": "Turbine capacity payments", "values": [400.0, 460.0]},
    {"label": "Renewable energy credits", "values": [55.0, 61.0]},
]
ODD_COSTS = [
    {"label": "Coal and fuel oil purchased", "values": [180.0, 195.0]},
    {"label": "Wheeling and transmission fees", "values": [22.0, 24.0]},
]


def load(data: bytes):
    return openpyxl.load_workbook(io.BytesIO(data))


def cells(ws):
    return {c.coordinate: c.value for row in ws.iter_rows() for c in row
            if c.value not in (None, "")}


def labels(ws):
    return [c.value for c in ws["A"] if isinstance(c.value, str)]


def row_of(ws, label):
    for c in ws["A"]:
        if c.value == label:
            return c.row
    raise AssertionError(f"no row labelled {label!r}; have {labels(ws)}")


def formulas(ws):
    return [c.value for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=")]


def income_spec(**over):
    spec = {
        "model_type": "income_statement",
        "company": "Northern Grid Co",
        "units": "USD millions",
        "periods": ["FY2024", "FY2025"],
        "sections": {"revenue": ODD_REVENUE, "cost_of_revenue": ODD_COSTS},
        "assumptions": {"tax_rate": 0.24},
    }
    spec.update(over)
    return spec


def test_caller_line_items_drive_the_layout():
    data, summary = modeling.build(income_spec())
    ws = load(data).active
    got = labels(ws)
    for item in ODD_REVENUE + ODD_COSTS:
        assert item["label"] in got
    # No canonical chart of accounts leaked in alongside them.
    for canned in ("Cost of goods sold", "SG&A", "Research and development",
                   "Selling, general and administrative", "Depreciation and amortization"):
        assert canned not in got
    assert summary["lineItems"]["revenue"] == [i["label"] for i in ODD_REVENUE]


def test_subtotal_sums_exactly_the_rows_supplied():
    data, _ = modeling.build(income_spec())
    ws = load(data).active
    first = row_of(ws, ODD_REVENUE[0]["label"])
    last = row_of(ws, ODD_REVENUE[-1]["label"])
    total = row_of(ws, "Total revenue")
    assert ws.cell(total, 2).value == f"=SUM(B{first}:B{last})"
    assert last - first == len(ODD_REVENUE) - 1


def test_subtotal_range_grows_with_an_extra_row():
    """The relationship is a SUM over whatever arrived, not a fixed span."""
    extended = ODD_REVENUE + [{"label": "Ancillary services", "values": [9.0, 11.0]}]
    data, _ = modeling.build(income_spec(sections={"revenue": extended,
                                                   "cost_of_revenue": ODD_COSTS}))
    ws = load(data).active
    first = row_of(ws, extended[0]["label"])
    last = row_of(ws, "Ancillary services")
    assert ws.cell(row_of(ws, "Total revenue"), 2).value == f"=SUM(B{first}:B{last})"


def test_actuals_are_the_only_literals():
    data, _ = modeling.build(income_spec())
    ws = load(data).active
    supplied = {v for item in ODD_REVENUE + ODD_COSTS for v in item["values"]}
    numeric = [(c.coordinate, c.value) for row in ws.iter_rows() for c in row
               if isinstance(c.value, (int, float))]
    for coord, val in numeric:
        assert val in supplied or val == 0.24, f"unexplained literal {val} at {coord}"


def test_every_derived_row_is_a_formula():
    data, _ = modeling.build(income_spec())
    ws = load(data).active
    for label in ("Total revenue", "Total cost of revenue", "Gross profit",
                  "Operating income (EBIT)", "Pre-tax income", "Income tax expense",
                  "Net income"):
        r = row_of(ws, label)
        for c in (2, 3):
            val = ws.cell(r, c).value
            assert isinstance(val, str) and val.startswith("="), f"{label} col {c} = {val!r}"


def test_gross_profit_is_skipped_without_a_cost_section():
    """No cost rows means no gross profit -- rather than a gross profit equal to revenue."""
    data, _ = modeling.build(income_spec(sections={"revenue": ODD_REVENUE}))
    ws = load(data).active
    assert "Gross profit" not in labels(ws)
    ebit = ws.cell(row_of(ws, "Operating income (EBIT)"), 2).value
    assert ebit == f"=B{row_of(ws, 'Total revenue')}"


def test_tax_line_multiplies_the_assumption_cell():
    data, _ = modeling.build(income_spec())
    ws = load(data).active
    tax = ws.cell(row_of(ws, "Income tax expense"), 2).value
    assert tax.startswith("=B") and tax.endswith("*$B$" + str(row_of(ws, "Effective tax rate")))


def test_forecast_columns_reference_the_assumption_not_a_computed_value():
    spec = income_spec(forecast_periods=["FY2026", "FY2027"],
                       assumptions={"tax_rate": 0.24, "revenue_growth": 0.06,
                                    "cost_growth": 0.04})
    data, _ = modeling.build(spec)
    ws = load(data).active
    r = row_of(ws, ODD_REVENUE[0]["label"])
    growth = row_of(ws, "Revenue growth (forecast)")
    assert ws.cell(r, 4).value == f"=C{r}*(1+$B${growth})"
    assert ws.cell(r, 5).value == f"=D{r}*(1+$B${growth})"


# --- balance sheet ----------------------------------------------------------------------

def balance_spec(**over):
    spec = {
        "model_type": "balance_sheet",
        "company": "Northern Grid Co",
        "periods": ["FY2025"],
        "sections": {
            "assets": [{"label": "Regulatory assets", "values": [300.0]},
                       {"label": "Cash on hand", "values": [40.0], "role": "cash"}],
            "liabilities": [{"label": "First mortgage bonds", "values": [180.0]}],
            "equity": [{"label": "Common shareholders' capital", "values": [160.0]}],
        },
    }
    spec.update(over)
    return spec


def test_balance_check_is_a_formula_over_the_three_subtotals():
    data, _ = modeling.build(balance_spec())
    ws = load(data).active
    check = ws.cell(row_of(ws, "Check: assets - liabilities - equity (must be 0)"), 2).value
    a, li, e = (row_of(ws, x) for x in ("Total assets", "Total liabilities", "Total equity"))
    assert check == f"=B{a}-B{li}-B{e}"


# --- cash flow --------------------------------------------------------------------------

def test_cash_roll_forward_links_periods():
    spec = {
        "model_type": "cash_flow",
        "periods": ["FY2024", "FY2025"],
        "sections": {
            "operating": [{"label": "Cash from customers net of suppliers",
                           "values": [90.0, 105.0]}],
            "investing": [{"label": "Turbine overhaul spend", "values": [-40.0, -52.0]}],
        },
        "assumptions": {"opening_cash": 25.0},
    }
    data, _ = modeling.build(spec)
    ws = load(data).active
    begin, end = row_of(ws, "Beginning cash"), row_of(ws, "Ending cash")
    assert ws.cell(begin, 2).value == f"=$B${row_of(ws, 'Opening cash (first period)')}"
    assert ws.cell(begin, 3).value == f"=B{end}"
    change = row_of(ws, "Net change in cash")
    assert ws.cell(end, 2).value == f"=B{begin}+B{change}"


# --- DCF --------------------------------------------------------------------------------

def dcf_spec(**over):
    spec = {
        "model_type": "dcf",
        "company": "Northern Grid Co",
        "periods": ["FY2024", "FY2025"],
        "forecast_periods": ["FY2026", "FY2027", "FY2028"],
        "sections": {"revenue": ODD_REVENUE},
        "assumptions": {"revenue_growth": 0.06, "ebit_margin": 0.19, "tax_rate": 0.24,
                        "da_pct_revenue": 0.08, "capex_pct_revenue": 0.09,
                        "nwc_pct_revenue": 0.01, "wacc": 0.075, "terminal_growth": 0.02,
                        "net_debt": 900.0, "shares_outstanding": 120.0},
    }
    spec.update(over)
    return spec


def test_dcf_discounting_and_valuation_are_formulas():
    data, _ = modeling.build(dcf_spec())
    ws = load(data).active
    for label in ("Unlevered free cash flow", "Discount factor", "PV of free cash flow",
                  "Sum of PV of forecast FCF", "Terminal value (Gordon growth)",
                  "PV of terminal value", "Enterprise value",
                  "Less: net debt -> equity value", "Implied value per share"):
        r = row_of(ws, label)
        row_vals = [ws.cell(r, c).value for c in range(2, 8)]
        written = [v for v in row_vals if v not in (None, "")]
        assert written, f"{label} has no cells"
        assert all(isinstance(v, str) and v.startswith("=") for v in written), label
    wacc = row_of(ws, "WACC (discount rate)")
    assert ws.cell(row_of(ws, "Discount factor"), 4).value.startswith(f"=1/(1+$B${wacc})^")


def test_dcf_revenue_section_uses_caller_labels_and_is_not_double_projected():
    data, _ = modeling.build(dcf_spec())
    ws = load(data).active
    r = row_of(ws, ODD_REVENUE[0]["label"])
    # Historical columns only: the FCF bridge owns the projection.
    assert ws.cell(r, 2).value == 400.0
    assert ws.cell(r, 4).value in (None, "")


def test_dcf_sensitivity_grid_recomputes_rather_than_restating():
    data, _ = modeling.build(dcf_spec())
    ws = load(data).active
    grid = [v for v in formulas(ws) if "SUMPRODUCT(" in v]
    assert len(grid) == 25
    assert all("^-" in v and "/$B$" in v for v in grid)


def test_dcf_requires_a_terminal_method():
    spec = dcf_spec()
    spec["assumptions"].pop("terminal_growth")
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec)
    assert any("terminal" in p for p in exc.value.problems)


def test_exit_multiple_alone_is_enough():
    spec = dcf_spec()
    spec["assumptions"].pop("terminal_growth")
    spec["assumptions"]["exit_multiple"] = 9.5
    data, _ = modeling.build(spec)
    ws = load(data).active
    tv = ws.cell(row_of(ws, "Terminal value (exit multiple x terminal EBITDA)"), 2).value
    assert tv.startswith("=(") and tv.endswith(f"*$B${row_of(ws, 'Exit EV/EBITDA multiple')}")


# --- three statement --------------------------------------------------------------------

def test_three_statement_links_by_role_not_by_label():
    spec = {
        "model_type": "three_statement",
        "company": "Northern Grid Co",
        "periods": ["FY2025"],
        "forecast_periods": ["FY2026"],
        "sections": {
            "revenue": [{"label": "Turbine capacity payments", "values": [460.0]}],
            "cost_of_revenue": [{"label": "Coal and fuel oil purchased", "values": [195.0]}],
            "operating": [{"label": "Cash from customers net of suppliers", "values": [90.0]}],
            "assets": [{"label": "Treasury float", "values": [40.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [300.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [180.0]}],
            "equity": [{"label": "Accumulated surplus", "values": [160.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.24, "revenue_growth": 0.05, "cost_growth": 0.03,
                        "opening_cash": 25.0},
    }
    data, _ = modeling.build(spec)
    wb = load(data)
    assert wb.sheetnames == ["Income Statement", "Cash Flow", "Balance Sheet"]
    bs = wb["Balance Sheet"]
    cash = ws_formula(bs, "Treasury float", 3)
    assert cash.startswith("='Cash Flow'!")
    surplus = ws_formula(bs, "Accumulated surplus", 3)
    assert "'Income Statement'!" in surplus and surplus.startswith("=B")
    tie = ws_formula(bs, "Check: balance-sheet cash - cash-flow ending cash (must be 0)", 2)
    assert tie.startswith("=B") and "'Cash Flow'!" in tie


def test_the_balance_sheet_names_the_rows_blocking_its_forecast():
    """A withheld block is only honest if the user is told which row to fix.

    'The balance sheet has no forecast columns' is not actionable; "'Regulatory assets' and
    'First mortgage bonds' have no driver" is. The rows are named with the CALLER's own labels,
    because that is what they will look for.
    """
    spec = {
        "model_type": "three_statement",
        "periods": ["FY2025"],
        "forecast_periods": ["FY2026"],
        "sections": {
            "revenue": [{"label": "Turbine capacity payments", "values": [460.0]}],
            "operating": [{"label": "Cash from customers", "values": [90.0]}],
            "assets": [{"label": "Treasury float", "values": [40.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [300.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [180.0]}],
            "equity": [{"label": "Accumulated surplus", "values": [160.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.24, "revenue_growth": 0.05, "cost_growth": 0.03,
                        "opening_cash": 25.0},
    }
    _data, summary = modeling.build(spec)
    block = next(o for o in summary["omitted"]
                 if o["block"] == "forecast columns on the balance sheet")
    assert "Regulatory assets" in block["needs"]
    assert "First mortgage bonds" in block["needs"]
    assert "Treasury float" not in block["needs"], "a driven row is not a blocker"


def test_a_fully_driven_balance_sheet_would_forecast():
    """The predicate sub-plan A extends, pinned on its own.

    No balance sheet can satisfy this today: `liabilities` is a required section and there is no
    liability role, so every real spec has at least one undriven row. That is exactly why it is
    tested directly -- when role='debt' is wired in and joins FORECAST_DRIVEN_BS_ROLES, this is
    the contract that says the forecast column comes back, and it should already be green rather
    than being written by whoever does that work.
    """
    driven = {
        "forecast_periods": ["FY2026"],
        "sections": {
            "assets": [{"label": "Treasury float", "values": [40.0], "role": "cash"}],
            "liabilities": [],
            "equity": [{"label": "Surplus", "values": [160.0], "role": "retained_earnings"}],
        },
    }
    assert schema.balance_sheet_forecastable(driven)
    assert schema.undriven_balance_sheet_rows(driven) == []

    undriven = dict(driven, sections=dict(
        driven["sections"], liabilities=[{"label": "Bonds", "values": [180.0]}]))
    assert not schema.balance_sheet_forecastable(undriven)
    assert schema.undriven_balance_sheet_rows(undriven) == ["Bonds"]

    # No forecast periods is not a driver problem, and must not be reported as one.
    assert not schema.balance_sheet_forecastable(dict(driven, forecast_periods=[]))


def ws_formula(ws, label, c):
    val = ws.cell(row_of(ws, label), c).value
    assert isinstance(val, str) and val.startswith("="), f"{label} col {c} = {val!r}"
    return val


# --- validation -------------------------------------------------------------------------

def test_missing_assumption_names_itself():
    spec = income_spec(assumptions={})
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec)
    assert any("tax_rate" in p for p in exc.value.problems)


def test_missing_required_section_names_itself():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(income_spec(sections={}))
    assert any("revenue" in p for p in exc.value.problems)


def test_value_count_must_match_period_count():
    bad = [{"label": "Turbine capacity payments", "values": [400.0]}]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(income_spec(sections={"revenue": bad}))
    assert any("one figure per period" in p for p in exc.value.problems)


def test_non_numeric_values_are_rejected():
    bad = [{"label": "Turbine capacity payments", "values": ["approx 400", 460.0]}]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(income_spec(sections={"revenue": bad}))
    assert any("must be a number" in p for p in exc.value.problems)


def test_unknown_model_type():
    # This used to use "lbo" as its example of an unknown type. The LBO now exists, so the test
    # was repointed rather than deleted -- an unknown model_type still has to be refused, and a
    # name nobody will ever implement keeps saying so.
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build({"model_type": "haruspicy", "periods": ["FY2025"]})
    assert any("unknown model_type" in p for p in exc.value.problems)


def test_unknown_role_is_rejected():
    spec = balance_spec()
    spec["sections"]["assets"][1]["role"] = "goodwill"
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec)
    assert any("role" in p for p in exc.value.problems)


# A figure that one model computes is, in another, sometimes a genuine input. credit_capacity is
# point-in-time: it has no statements to compute EBIT or EBITDA FROM, and both are terms the credit
# agreement DEFINES -- the user reads them off the contract, and a covenant's "EBITDA" routinely
# differs from the income statement's by add-backs the agreement names. Deriving them here would
# quietly substitute our arithmetic for the lender's. Anything added to this set needs the same
# argument: the model must have no way to derive the figure itself, which the per-model assertion
# below enforces unconditionally.
_INPUT_IN_ONE_MODEL_DERIVED_IN_ANOTHER = {("credit_capacity", "ebit"),
                                          ("credit_capacity", "ebitda")}


def test_spec_has_no_field_for_a_derived_figure():
    """The structural half of the no-fabrication guarantee: a caller cannot name a subtotal
    or a valuation output anywhere in a spec, so there is no field to smuggle one through."""
    derived_keys = set()
    for model in schema.MODEL_TYPES.values():
        derived_keys |= {d.key for d in model.derived}
    assert derived_keys
    for key, model in schema.MODEL_TYPES.items():
        section_keys = {s.key for s in model.sections}
        assumption_keys = {a.key for a in model.assumptions}
        own_derived = {d.key for d in model.derived}

        # No exceptions: a model may never accept as input something it computes itself.
        assert not (section_keys & own_derived)
        assert not (assumption_keys & own_derived)

        allowed = {k for m, k in _INPUT_IN_ONE_MODEL_DERIVED_IN_ANOTHER if m == key}
        assert not (section_keys & derived_keys)
        assert not (assumption_keys & derived_keys) - allowed


def test_every_cross_model_input_exception_is_still_needed():
    """Stops the exception set outliving its reason -- if a key stops colliding, or the model
    stops taking it, the entry has to go rather than quietly widening the guarantee."""
    derived_keys = set()
    for model in schema.MODEL_TYPES.values():
        derived_keys |= {d.key for d in model.derived}
    for model_key, field in _INPUT_IN_ONE_MODEL_DERIVED_IN_ANOTHER:
        model = schema.MODEL_TYPES[model_key]
        assert field in {a.key for a in model.assumptions} | {s.key for s in model.sections}
        assert field in derived_keys


def test_a_declared_section_is_one_the_validator_actually_reads():
    """Model types whose rows arrive as a top-level list must declare no sections. A phantom
    section is dead -- validate() dispatches to their bespoke validator before the generic section
    path runs -- and it actively misleads: it reads as an instruction to send sections.<key>, which
    validation then rejects with a message about a different field entirely."""
    for key in ("comps", "precedents", "merger", "sotp", "variance", "credit_capacity"):
        assert not schema.MODEL_TYPES[key].sections, (
            f"{key} takes its rows top-level, so a declared section can never be validated")


def test_filename_is_derived_from_the_company():
    assert modeling.filename_for({"company": "Northern Grid Co"}, "dcf") == \
        "northern-grid-co-dcf.xlsx"
    assert modeling.filename_for({}, "income_statement") == "model-income-statement.xlsx"


def test_workbook_recalculates_on_open():
    data, _ = modeling.build(income_spec())
    assert load(data).calculation.fullCalcOnLoad


def test_required_sections_still_required_when_forecasting():
    """supports_forecast governs projection, not whether a section may be omitted -- a
    balance sheet with forecast periods and no rows must still be refused."""
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(balance_spec(sections={"assets": balance_spec()["sections"]["assets"]},
                                    forecast_periods=["FY2026"]))
    assert any("liabilities" in p for p in exc.value.problems)


def test_three_statement_requires_all_three_statements_when_forecasting():
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build({
            "model_type": "three_statement",
            "periods": ["FY2025"],
            "forecast_periods": ["FY2026"],
            "sections": {"revenue": [{"label": "Intermodal haulage", "values": [1000.0]}]},
            "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.1, "cost_growth": 0.05,
                            "opening_cash": 25.0},
        })
    missing = " ".join(exc.value.problems)
    for section in ("operating", "assets", "liabilities", "equity"):
        assert section in missing


@pytest.mark.parametrize("field,value", [
    ("forecast_periods", 5),
    ("periods", "FY2025"),
    ("sections", [{"label": "Turbine capacity payments", "values": [1.0, 2.0]}]),
    ("assumptions", 0.09),
])
def test_wrong_typed_fields_produce_a_correction_not_a_crash(field, value):
    """A model writing the spec sends these wrong; 'forecast_periods: 5' for "project 5
    years" showed up on the first live run. It must come back as something to fix."""
    spec = income_spec(**{field: value})
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(spec)
    assert any(field in p for p in exc.value.problems)


# --- sign conventions and padding (both found by a live run) -----------------------------

NEG_COSTS = [{"label": "Crew wages and fuel", "values": [-310.0, -345.0]}]
POS_COSTS = [{"label": "Crew wages and fuel", "values": [310.0, 345.0]}]


def test_costs_supplied_as_positives_are_subtracted():
    data, _ = modeling.build(income_spec(sections={"revenue": ODD_REVENUE,
                                                   "cost_of_revenue": POS_COSTS}))
    ws = load(data).active
    rev, cost = row_of(ws, "Total revenue"), row_of(ws, "Total cost of revenue")
    assert ws.cell(row_of(ws, "Gross profit"), 2).value == f"=B{rev}-B{cost}"


def test_costs_supplied_as_negatives_are_added_not_subtracted():
    """An exported statement carries costs negative. Subtracting them would compute
    revenue + costs -- a wrong gross profit in a file whose whole point is being right."""
    data, summary = modeling.build(income_spec(sections={"revenue": ODD_REVENUE,
                                                         "cost_of_revenue": NEG_COSTS}))
    ws = load(data).active
    rev, cost = row_of(ws, "Total revenue"), row_of(ws, "Total cost of revenue")
    assert ws.cell(row_of(ws, "Gross profit"), 2).value == f"=B{rev}+B{cost}"
    assert summary["sectionsSuppliedAsNegatives"] == ["cost_of_revenue"]


def test_detected_sign_convention_is_stated_on_the_sheet():
    data, _ = modeling.build(income_spec(sections={"revenue": ODD_REVENUE,
                                                   "cost_of_revenue": NEG_COSTS}))
    assert "Cost of revenue (supplied as negative figures)" in labels(load(data).active)


def test_mixed_signs_in_a_cost_section_are_refused_rather_than_guessed():
    mixed = [{"label": "Crew wages and fuel", "values": [-310.0, 345.0]}]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(income_spec(sections={"revenue": ODD_REVENUE,
                                             "cost_of_revenue": mixed}))
    assert any("consistent sign convention" in p for p in exc.value.problems)


def test_a_section_padded_with_zeros_is_refused():
    """A live run invented an 'Other income/expense' row of zeros to fill a section it had
    no data for. Harmless arithmetically, but it is a line item nobody supplied."""
    padded = [{"label": "Other income/expense", "values": [0.0, 0.0]}]
    with pytest.raises(modeling.SpecIncomplete) as exc:
        modeling.build(income_spec(sections={"revenue": ODD_REVENUE,
                                             "other_income_expense": padded}))
    assert any("omit the section entirely" in p for p in exc.value.problems)
    assert any("Never invent a line item" in p for p in exc.value.problems)


def test_a_genuine_zero_in_a_required_section_is_allowed():
    """A company with no debt has a zero liabilities line. Refusing that would reject a
    true balance sheet, so the anti-padding rule applies only to optional sections."""
    spec = balance_spec(sections={
        "assets": [{"label": "Cash on hand", "values": [40.0], "role": "cash"}],
        "liabilities": [{"label": "First mortgage bonds", "values": [0.0]}],
        "equity": [{"label": "Common shareholders' capital", "values": [40.0]}],
    })
    data, _ = modeling.build(spec)
    assert "First mortgage bonds" in labels(load(data).active)


# --- the font convention -----------------------------------------------------------------
#
# Blue input / black formula / green cross-sheet link is the standard banking convention, and it
# is the layer that lets a reviewer tell an assumption from a calculation without clicking into
# cells. Applied centrally in builder._mark_provenance, so these assertions also guard every
# template written later.

def _rgb(cell):
    return cell.font.color.rgb if cell.font.color else None


def test_supplied_figures_are_blue_and_formulas_are_black():
    ws = load(modeling.build(income_spec())[0]).active
    inputs, formulas = [], []
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("="):
                formulas.append(c)
            elif isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                inputs.append(c)
    assert inputs and formulas
    assert all(_rgb(c) == "000000FF" for c in inputs), "a supplied figure must read as an input"
    assert all(_rgb(c) == "00000000" for c in formulas), "a calculation must read as a formula"


def test_a_cross_sheet_link_is_green_and_a_local_formula_is_not():
    data, _ = modeling.build({
        "model_type": "three_statement", "company": "Harbour", "periods": ["FY2024"],
        "forecast_periods": ["FY2025"],
        "sections": {
            "revenue": [{"label": "Freight haulage", "values": [500.0]}],
            "cost_of_revenue": [{"label": "Coal and fuel oil purchased", "values": [400.0]}],
            "operating": [{"label": "Cash from customers", "values": [90.0]}],
            "assets": [{"label": "Treasury float", "values": [115.0], "role": "cash"},
                       {"label": "Regulatory assets", "values": [200.0]}],
            "liabilities": [{"label": "First mortgage bonds", "values": [200.0]}],
            "equity": [{"label": "Accumulated surplus", "values": [115.0],
                        "role": "retained_earnings"}],
        },
        "assumptions": {"tax_rate": 0.25, "revenue_growth": 0.10, "cost_growth": 0.05,
                        "opening_cash": 25.0},
    })
    ws = load(data)["Balance Sheet"]
    linked = [c for row in ws.iter_rows() for c in row
              if isinstance(c.value, str) and "'!" in c.value]
    local = [c for row in ws.iter_rows() for c in row
             if isinstance(c.value, str) and c.value.startswith("=") and "'!" not in c.value]
    assert linked, "the balance sheet should take forecast cash from the cash flow statement"
    assert all(_rgb(c) == "00008000" for c in linked), "a link must read as coming from elsewhere"
    assert all(_rgb(c) == "00000000" for c in local)


def test_labels_are_not_recoloured_as_inputs():
    """Colouring a row title blue would claim the label itself was typed in as a figure."""
    ws = load(modeling.build(income_spec())[0]).active
    label = ws.cell(row_of(ws, "Turbine capacity payments"), 1)
    assert _rgb(label) != "000000FF"
