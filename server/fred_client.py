import csv
import io
import logging
from datetime import date, datetime, timedelta
from typing import Optional

import requests

log = logging.getLogger("zlcg.fred")

FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"


def _fetch_series(series_id: str) -> list[tuple[date, float]]:
    url = FRED_CSV_URL.format(series_id=series_id)
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    reader = csv.reader(io.StringIO(resp.text))
    # Consume the header row. The return value is unused but the call is not optional -- it
    # advances the reader, and without it the header parses as the first data row.
    next(reader, None)
    out: list[tuple[date, float]] = []
    for row in reader:
        if len(row) < 2:
            continue
        d_str, v_str = row[0], row[1]
        if v_str.strip() in ("", "."):
            continue
        try:
            d = datetime.strptime(d_str, "%Y-%m-%d").date()
            out.append((d, float(v_str)))
        except ValueError:
            continue
    return out


def fetch_latest(series_id: str) -> Optional[float]:
    try:
        series = _fetch_series(series_id)
    except Exception:
        log.warning("FRED fetch failed for %s", series_id, exc_info=True)
        return None
    if not series:
        return None
    return series[-1][1]


def fetch_latest_yoy_pct(series_id: str) -> Optional[float]:
    try:
        series = _fetch_series(series_id)
    except Exception:
        log.warning("FRED fetch failed for %s", series_id, exc_info=True)
        return None
    if len(series) < 2:
        return None
    latest_date, latest_val = series[-1]
    target = latest_date - timedelta(days=365)
    prior_val = None
    for d, v in reversed(series):
        if d <= target:
            prior_val = v
            break
    if prior_val is None or prior_val == 0:
        return None
    return (latest_val / prior_val - 1) * 100
