from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone

import requests

from server import config, eia_store

log = logging.getLogger("zlcg.eia")

_session = requests.Session()


class EIARateLimitError(Exception):
    pass


def api_key() -> str:
    return os.environ.get("EIA_API_KEY", "").strip()


def available() -> bool:
    return bool(config.EIA_ENABLED and api_key())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(path: str, params: list[tuple] | None = None):
    url = f"{config.EIA_API_BASE.rstrip('/')}/{path.lstrip('/')}"
    query = list(params or [])
    query.append(("api_key", api_key()))
    try:
        resp = _session.get(url, params=query, timeout=config.EIA_TIMEOUT_SEC)
    except Exception as exc:
        log.warning("EIA request failed for %s (%s)", path, type(exc).__name__)
        return None

    if resp.status_code == 429:
        raise EIARateLimitError(path)
    if resp.status_code != 200:
        if resp.status_code in (401, 403):
            log.error("EIA returned %s for %s -- is EIA_API_KEY set?", resp.status_code, path)
        else:
            log.warning("EIA %s for %s", resp.status_code, path)
        return None
    try:
        body = resp.json()
    except ValueError:
        log.warning("EIA returned non-JSON for %s", path)
        return None

    if isinstance(body, dict) and isinstance(body.get("response"), dict):
        return body["response"]
    return body


def fetch_route_metadata(route_path: str) -> dict:
    resp = _get(route_path)
    if not isinstance(resp, dict):
        return {"facets": [], "data_columns": [], "frequencies": []}

    facets = [f.get("id") for f in resp.get("facets", [])
              if isinstance(f, dict) and f.get("id")]
    data = resp.get("data")
    data_columns = list(data.keys()) if isinstance(data, dict) else []
    frequencies = [f.get("id") for f in resp.get("frequency", [])
                   if isinstance(f, dict) and f.get("id")]
    return {"facets": facets, "data_columns": data_columns, "frequencies": frequencies}


def _resolve_frequency(available_freqs: list, preferred: str | None) -> str | None:
    if preferred and preferred in available_freqs:
        return preferred
    return available_freqs[0] if available_freqs else None


def fetch_route_data(route_path: str, data_columns: list[str], frequency: str | None = None,
                      offset: int = 0, length: int | None = None) -> list[dict]:
    length = length or config.EIA_PAGE_LENGTH
    params = [(f"data[{i}]", col) for i, col in enumerate(data_columns)]
    if frequency:
        params.append(("frequency", frequency))
    params.append(("sort[0][column]", "period"))
    params.append(("sort[0][direction]", "desc"))
    params.append(("offset", str(offset)))
    params.append(("length", str(length)))

    resp = _get(f"{route_path}/data", params)
    if not isinstance(resp, dict):
        return []
    rows = resp.get("data")
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def row_hash(row: dict) -> str:
    canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _facet_key(row: dict, facet_names: list[str]) -> str:
    pairs = [f"{name}={row[name]}" for name in facet_names
             if row.get(name) not in (None, "")]
    return "|".join(sorted(pairs)) if pairs else "_none"


def store_rows(route_path: str, rows: list[dict], db_path=None) -> dict:
    now = _now()
    with eia_store.get_eia_db(db_path) as conn:
        before = conn.execute(
            "SELECT COUNT(*) c FROM eia_raw_rows WHERE route_path = ?", (route_path,),
        ).fetchone()["c"]

        for row in rows:
            conn.execute(
                """INSERT INTO eia_raw_rows
                       (route_path, row_hash, period, payload, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(route_path, row_hash) DO UPDATE SET
                       last_seen_at = excluded.last_seen_at""",
                (route_path, row_hash(row), row.get("period"),
                 json.dumps(row, sort_keys=True, separators=(",", ":"), default=str),
                 now, now),
            )

        after = conn.execute(
            "SELECT COUNT(*) c FROM eia_raw_rows WHERE route_path = ?", (route_path,),
        ).fetchone()["c"]
    return {"new": after - before, "seen": len(rows)}


_ENTITY_ID_KEYS = ("entityid", "entityId")
_ENTITY_NAME_KEYS = ("entityName", "entity-name", "respondent")
_STATE_KEYS = ("stateid", "state")


def project_rows(route_path: str, rows: list[dict], data_columns: list[str],
                  facet_names: list[str], db_path=None) -> None:
    now = _now()
    with eia_store.get_eia_db(db_path) as conn:
        for row in rows:
            period = row.get("period")
            if period is None:
                continue
            fkey = _facet_key(row, facet_names)

            for col in data_columns:
                val = row.get(col)
                if val in (None, ""):
                    continue
                try:
                    fval = float(val)
                except (TypeError, ValueError):
                    continue
                conn.execute(
                    """INSERT INTO eia_facts
                           (route_path, period, facet_key, metric, value, units, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(route_path, period, facet_key, metric) DO UPDATE SET
                           value = excluded.value,
                           units = excluded.units,
                           updated_at = excluded.updated_at""",
                    (route_path, period, fkey, col, fval,
                     row.get(f"{col}-units") or row.get("units"), now),
                )

            entity_id = next((row[k] for k in _ENTITY_ID_KEYS if row.get(k)), None)
            if entity_id:
                name = next((row[k] for k in _ENTITY_NAME_KEYS if row.get(k)), None)
                state = next((row[k] for k in _STATE_KEYS if row.get(k)), None)
                conn.execute(
                    """INSERT INTO eia_entities (entity_id, name, state, first_seen_at, last_seen_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(entity_id) DO UPDATE SET
                           name = COALESCE(excluded.name, eia_entities.name),
                           state = COALESCE(excluded.state, eia_entities.state),
                           last_seen_at = excluded.last_seen_at""",
                    (str(entity_id), name, state, now, now),
                )


def _record(path: str, meta: dict, error: str | None, db_path, row_count: int | None = None) -> None:
    now = _now()
    with eia_store.get_eia_db(db_path) as conn:
        conn.execute(
            """INSERT INTO eia_routes
                   (path, frequency, data_columns, facet_names, row_count, last_synced_at, last_error)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(path) DO UPDATE SET
                   frequency = excluded.frequency,
                   data_columns = excluded.data_columns,
                   facet_names = excluded.facet_names,
                   row_count = COALESCE(excluded.row_count, eia_routes.row_count),
                   last_synced_at = excluded.last_synced_at,
                   last_error = excluded.last_error""",
            (path, json.dumps(meta.get("frequencies", [])), json.dumps(meta.get("data_columns", [])),
             json.dumps(meta.get("facets", [])), row_count, now, error),
        )


def sync_route(route_cfg: dict, db_path=None) -> dict:
    path = route_cfg["path"]
    status = {"path": path, "state": "ok", "rows": 0, "new": 0}

    meta = fetch_route_metadata(path)
    if not meta["data_columns"] and not meta["facets"]:
        msg = "metadata empty -- route path may be wrong or renamed"
        log.warning("EIA route %r %s", path, msg)
        _record(path, meta, msg, db_path)
        status.update(state="skipped", error=msg)
        return status

    data_columns = [c for c in route_cfg.get("candidate_data_columns", [])
                    if c in meta["data_columns"]]
    if not data_columns:
        data_columns = meta["data_columns"][:5]
    frequency = _resolve_frequency(meta["frequencies"], route_cfg.get("preferred_frequency"))
    facet_names = meta["facets"]

    all_rows: list[dict] = []
    offset = 0
    while len(all_rows) < config.EIA_MAX_ROWS_PER_ROUTE:
        try:
            batch = fetch_route_data(path, data_columns, frequency, offset, config.EIA_PAGE_LENGTH)
        except EIARateLimitError:
            log.warning("EIA rate limited on %r -- stopping this cycle", path)
            break
        if not batch:
            break
        all_rows.extend(batch)
        if len(batch) < config.EIA_PAGE_LENGTH:
            break
        offset += config.EIA_PAGE_LENGTH

    if not all_rows:
        msg = "no rows returned"
        _record(path, meta, msg, db_path)
        status.update(state="empty", error=msg)
        return status

    counts = store_rows(path, all_rows, db_path)
    project_rows(path, all_rows, data_columns, facet_names, db_path)
    _record(path, meta, None, db_path, row_count=len(all_rows))
    status.update(rows=len(all_rows), new=counts["new"])
    log.info("EIA %r: %d rows (%d new)", path, len(all_rows), counts["new"])
    return status


def sync_all(db_path=None) -> list[dict]:
    results = []
    for route_cfg in config.EIA_ROUTES:
        try:
            results.append(sync_route(route_cfg, db_path))
        except EIARateLimitError:
            log.warning("EIA rate limited -- stopping remaining routes this cycle")
            break
        except Exception:
            log.exception("EIA sync failed for %r", route_cfg.get("path"))
    return results
