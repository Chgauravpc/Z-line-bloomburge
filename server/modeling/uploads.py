"""Parse a dragged .xlsx or .csv into labelled rows of numbers, in memory only.

Nothing here touches the filesystem. The bytes arrive in a request, are parsed into a
dict, and the bytes are dropped -- an uploaded workbook is never written next to zlcg.db,
never indexed, and never persisted anywhere.

The expected shape is the one every analyst already has: a label column, then one column
per period. The first row is the header. Anything that does not parse as a number is left
out rather than coerced, and the caller is told what was skipped, because silently reading
a footnote marker as a figure is how a wrong number gets into a model.
"""

import csv
import io
import logging
import re

from server import config

log = logging.getLogger("zlcg.modeling")

_NUM = re.compile(r"^\(?-?[$€£]?\s*[\d,]*\.?\d+\s*%?\)?$")


class UploadRejected(Exception):
    """Bad extension, oversize, or unparseable. Surfaced to the user, not logged as a bug."""


def _to_number(raw) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or not _NUM.match(s):
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    try:
        val = float(s)
    except ValueError:
        return None
    if pct:
        val /= 100
    return -val if negative else val


def _grid_from_csv(data: bytes) -> list[list]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    return [row for _, row in zip(range(config.MODELING_UPLOAD_MAX_ROWS), reader)]


def _grid_from_xlsx(data: bytes) -> list[list]:
    from openpyxl import load_workbook
    # data_only: read the cached VALUES of any formulas in the caller's own workbook. We
    # want their numbers, not their formulas -- ours are written fresh.
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    grid = []
    for row in ws.iter_rows(max_row=config.MODELING_UPLOAD_MAX_ROWS,
                            max_col=config.MODELING_UPLOAD_MAX_COLS, values_only=True):
        grid.append(list(row))
    wb.close()
    return grid


def parse(filename: str, data: bytes) -> dict:
    """Returns {periods, rows:[{label, values}], skipped, filename}. Raises UploadRejected."""
    name = (filename or "").strip()
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in config.MODELING_UPLOAD_EXTS:
        raise UploadRejected(
            f"{ext or 'that file type'} is not accepted -- upload "
            f"{' or '.join(sorted(config.MODELING_UPLOAD_EXTS))}")
    if len(data) > config.MODELING_UPLOAD_MAX_BYTES:
        raise UploadRejected(
            f"file is {len(data) // 1024}KB, over the "
            f"{config.MODELING_UPLOAD_MAX_BYTES // 1024}KB limit")
    if not data:
        raise UploadRejected("file is empty")

    try:
        grid = _grid_from_csv(data) if ext == ".csv" else _grid_from_xlsx(data)
    except UploadRejected:
        raise
    except Exception as exc:
        log.warning("upload parse failed for %s: %s", name[:80], exc)
        raise UploadRejected("could not read that file -- is it a valid .xlsx or .csv?")

    grid = [r for r in grid if any(c is not None and str(c).strip() for c in r)]
    if not grid:
        raise UploadRejected("no rows found in that file")

    header = grid[0]
    periods = [str(c).strip() for c in header[1:] if c is not None and str(c).strip()]
    periods = periods[:config.MODELING_MAX_PERIODS]
    if not periods:
        raise UploadRejected(
            "the first row must be a header: a label column, then one column per period "
            "(e.g. Line item | FY2023 | FY2024)")

    rows, skipped = [], []
    for raw in grid[1:]:
        label = str(raw[0]).strip() if raw and raw[0] is not None else ""
        if not label:
            continue
        values = [_to_number(v) for v in raw[1:1 + len(periods)]]
        values += [None] * (len(periods) - len(values))
        if all(v is None for v in values):
            skipped.append(label)
            continue
        rows.append({"label": label, "values": values})

    if not rows:
        raise UploadRejected("no numeric rows found -- every row after the header parsed as "
                             "text only")
    return {"filename": name, "periods": periods, "rows": rows, "skipped": skipped}


def summarize(parsed: dict) -> str:
    """One-line receipt for the user. Says what got dropped as well as what was read."""
    bits = [f"{len(parsed['rows'])} line items across {len(parsed['periods'])} periods "
            f"({', '.join(parsed['periods'])})"]
    if parsed["skipped"]:
        shown = ", ".join(parsed["skipped"][:5])
        more = f" and {len(parsed['skipped']) - 5} more" if len(parsed["skipped"]) > 5 else ""
        bits.append(f"skipped {len(parsed['skipped'])} non-numeric rows ({shown}{more})")
    return "; ".join(bits)
