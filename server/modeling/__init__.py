"""Deterministic financial-model engine.

The LLM never writes a number into a workbook. It gathers the caller's raw figures and
assumptions, and calls build() -- which lays those figures out and expresses every derived
cell as an Excel formula over them. See schema.py for what is fixed (accounting
relationships) and what is not (line items, which are always the caller's).
"""

import io

from server.modeling import schema, templates


class SpecIncomplete(Exception):
    """The spec is short of something. `problems` are phrased as things to ask the user for."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def build(spec: dict) -> tuple[bytes, dict]:
    """Validate a spec and return (xlsx bytes, summary). Raises SpecIncomplete."""
    model, problems = schema.validate(spec)
    if problems:
        raise SpecIncomplete(problems)

    wb = templates.BUILDERS[model.key](model, spec)
    buf = io.BytesIO()
    wb.save(buf)

    return buf.getvalue(), _summary(model, spec)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def omitted_blocks(model, spec: dict) -> list[dict]:
    """Optional parts of a model that were NOT built, and what each needed.

    Validation covers what a model cannot be built without. This covers the other half: blocks
    that are legitimately optional, so a spec missing their drivers builds happily and quietly
    lacks them. Measured against the live agent that is the dominant failure -- asked for a
    merger with write-ups and a combined balance sheet, it produced a workbook without either
    on four runs in five, and nothing in the file or the reply said so.

    A workbook that is silently less than what was asked for is the same failure as a wrong
    figure: the reader cannot tell. So the omission is reported, the copilot is told to pass it
    on, and the user can supply the driver or knowingly do without.
    """
    out: list[dict] = []
    assumptions = spec.get("assumptions") or {}

    def miss(block: str, needs: str, why: str) -> None:
        out.append({"block": block, "needs": needs, "consequence": why})

    if model.key == "merger":
        target = spec.get("target") or {}
        acquirer = spec.get("acquirer") or {}
        has_ppa = _num(target.get("book_equity"))
        if not has_ppa:
            miss("purchase price allocation", "target.book_equity",
                 "no goodwill, and the accretion is stated BEFORE purchase accounting")
        elif not (_num(assumptions.get("intangibles"))
                  and _num(assumptions.get("intangible_life"))):
            miss("amortisation of acquired intangibles",
                 "assumptions.intangibles and assumptions.intangible_life",
                 "the accretion is OVERSTATED, because a real charge is missing")
        if not (has_ppa and all(_num(p.get(k)) for p in (acquirer, target)
                                for k in ("assets", "liabilities"))):
            miss("pro-forma combined balance sheet",
                 "target.book_equity plus assets and liabilities on BOTH parties",
                 "no combined balance sheet, so nothing proves the funding and the "
                 "allocation describe the same transaction")

    if model.key == "three_statement" and (spec.get("forecast_periods") or []):
        if not schema.balance_sheet_forecastable(spec):
            undriven = schema.undriven_balance_sheet_rows(spec)
            shown = ", ".join(f"'{r}'" for r in undriven[:4])
            more = f" and {len(undriven) - 4} more" if len(undriven) > 4 else ""
            miss("forecast columns on the balance sheet",
                 f"a driver for every balance-sheet row -- {shown}{more} "
                 f"{'have' if len(undriven) != 1 else 'has'} none. Only role='cash' and "
                 f"role='retained_earnings' project today",
                 "the balance sheet is presented for the historical periods only. A partial "
                 "projection would total the driven rows and zero the rest, so the "
                 "assets = liabilities + equity check would read a large non-zero")

    if model.key in ("income_statement", "three_statement"):
        rows = (spec.get("sections") or {}).get("operating_expenses") or []
        rows += (spec.get("sections") or {}).get("cost_of_revenue") or []
        if not any((r or {}).get("role") == "da" for r in rows):
            miss("EBITDA reconciliation", "role='da' on the depreciation and amortisation line",
                 "no EBITDA row, because an EBITDA that silently equalled EBIT would be wrong")

    return out


def _summary(model, spec: dict) -> dict:
    """Exactly which inputs and assumptions went in, so the reply can list them and the user
    can check that nothing was invented."""
    if model.key == "comps":
        return {
            "modelType": "comps", "title": model.title,
            "company": spec.get("company") or "",
            "target": (spec.get("target") or {}).get("ticker"),
            "peers": [p.get("ticker") for p in spec.get("peers") or []],
            # Always present, even where nothing is optional, so a consumer can read the field
            # unconditionally rather than remembering which model types carry it.
            "omitted": omitted_blocks(model, spec),
        }
    sections = spec.get("sections") or {}
    negative = [k for k, v in schema.orientations(model, spec).items()
                if v < 0 and sections.get(k)]
    return {
        "modelType": model.key,
        # Disclosed so the copilot can repeat it back: a section read as already-negative
        # is added rather than subtracted, and the user should know that was inferred.
        "sectionsSuppliedAsNegatives": negative,
        "title": model.title,
        "company": spec.get("company") or "",
        "units": spec.get("units") or "",
        "periods": list(spec.get("periods") or []),
        "forecastPeriods": list(spec.get("forecast_periods") or []),
        "lineItems": {
            key: [r.get("label") for r in rows]
            for key, rows in sections.items() if rows
        },
        "assumptions": dict(spec.get("assumptions") or {}),
        # Cases go back too, so the reply can name them. A workbook whose selector says
        # "3=Downside" and a reply that never mentions a downside describe different files.
        "scenarios": {k: dict(v) for k, v in (spec.get("scenarios") or {}).items()
                      if isinstance(v, dict)},
        "omitted": omitted_blocks(model, spec),
    }


def filename_for(spec: dict, model_key: str) -> str:
    company = "".join(c for c in str(spec.get("company") or "model")
                      if c.isalnum() or c in " -_").strip().replace(" ", "-")
    return f"{(company or 'model').lower()}-{model_key.replace('_', '-')}.xlsx"
