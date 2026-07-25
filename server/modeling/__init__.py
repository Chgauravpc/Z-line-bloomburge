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


def _summary(model, spec: dict) -> dict:
    """Exactly which inputs and assumptions went in, so the reply can list them and the user
    can check that nothing was invented."""
    if model.key == "comps":
        return {
            "modelType": "comps", "title": model.title,
            "company": spec.get("company") or "",
            "target": (spec.get("target") or {}).get("ticker"),
            "peers": [p.get("ticker") for p in spec.get("peers") or []]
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
    }


def filename_for(spec: dict, model_key: str) -> str:
    company = "".join(c for c in str(spec.get("company") or "model")
                      if c.isalnum() or c in " -_").strip().replace(" ", "-")
    return f"{(company or 'model').lower()}-{model_key.replace('_', '-')}.xlsx"
