import hashlib
import json
import logging
from datetime import datetime, timezone

import requests

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc")

_session = requests.Session()


class FERCRateLimitError(Exception):
    pass


def api_key() -> str:
    import os
    return os.environ.get("FERC_API_KEY", "").strip()


def available() -> bool:
    return bool(config.FERC_ENABLED and api_key())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(path: str):
    url = f"{config.FERC_API_BASE.rstrip('/')}/{path.lstrip('/')}"
    try:
        resp = _session.get(
            url,
            headers={"X-Api-Key": api_key(), "Accept": "application/json"},
            timeout=config.FERC_TIMEOUT_SEC,
        )
    except Exception as exc:
        log.warning("FERC request failed for %s (%s)", path, type(exc).__name__)
        return None

    remaining = resp.headers.get("X-RateLimit-Remaining")
    if remaining is not None:
        try:
            if int(remaining) < 50:
                log.warning("FERC rate limit budget low: %s remaining", remaining)
        except ValueError:
            pass

    if resp.status_code == 429:
        raise FERCRateLimitError(path)
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        if resp.status_code in (401, 403):
            log.error("FERC returned %s for %s -- is FERC_API_KEY set and activated?",
                      resp.status_code, path)
        else:
            log.warning("FERC %s for %s", resp.status_code, path)
        return None
    try:
        return resp.json()
    except ValueError:
        log.warning("FERC returned non-JSON for %s", path)
        return None


_KEYS_DATASET_LIST = ("data-sets", "datasets", "dataSets", "data_sets", "children", "items")
_KEYS_ID = ("id", "dataset_id", "datasetId", "datasetID")
_KEYS_NAME = ("title", "name", "dataset_name", "datasetName", "label")
_KEYS_ASSET_NAME = ("title", "name", "data_asset", "dataAsset", "label")
_KEYS_INDUSTRY = ("industry", "industries", "sector")


def _first(obj: dict, keys: tuple) -> str | None:
    for k in keys:
        v = obj.get(k)
        if v not in (None, "", []):
            return str(v) if not isinstance(v, list) else ", ".join(str(x) for x in v)
    return None


def _extract_datasets(payload) -> list[dict]:
    """Flatten /data-assets/ into [{name, dataset_id, data_asset, industry}]."""
    if payload is None:
        return []
    if isinstance(payload, dict):
        for k in ("data-assets", "results", "data", "dataAssets", "data_assets", "items"):
            if isinstance(payload.get(k), list):
                payload = payload[k]
                break
        else:
            payload = [payload]
    if not isinstance(payload, list):
        return []

    out = []
    for asset in payload:
        if not isinstance(asset, dict):
            continue
        asset_name = _first(asset, _KEYS_ASSET_NAME)
        asset_industry = _first(asset, _KEYS_INDUSTRY)

        nested = None
        for k in _KEYS_DATASET_LIST:
            if isinstance(asset.get(k), list):
                nested = asset[k]
                break
        if nested is None:
            nested = [asset] if _first(asset, _KEYS_ID) else []

        for ds in nested:
            if not isinstance(ds, dict):
                continue
            name = _first(ds, _KEYS_NAME)
            ds_id = _first(ds, _KEYS_ID)
            if not name or not ds_id:
                continue
            out.append({
                "name": name,
                "dataset_id": ds_id,
                "data_asset": asset_name,
                "industry": _first(ds, _KEYS_INDUSTRY) or asset_industry,
            })
    return out


def fetch_catalog() -> list[dict]:
    """GET /data-assets/ and flatten it. [] on failure."""
    payload = _get("/data-assets/")
    rows = _extract_datasets(payload)
    if not rows:
        log.error("FERC catalog empty or unparseable -- no datasets can be synced")
    else:
        log.info("FERC catalog: %d datasets across the asset list", len(rows))
    return rows


def sync_catalog(db_path=None) -> dict:
    """Refresh the `datasets` table from /data-assets/ and return {name: dataset_id}."""
    rows = fetch_catalog()
    resolved = {}
    with ferc_store.get_ferc_db(db_path) as conn:
        for r in rows:
            prev = conn.execute(
                "SELECT dataset_id FROM datasets WHERE name = ?", (r["name"],)
            ).fetchone()
            if prev and prev["dataset_id"] and prev["dataset_id"] != r["dataset_id"]:
                log.warning("FERC dataset id moved for %r: %s -> %s (resolving by name, "
                            "as documented)", r["name"], prev["dataset_id"], r["dataset_id"])
            conn.execute(
                """INSERT INTO datasets (name, data_asset, dataset_id, industry, enabled)
                   VALUES (?, ?, ?, ?, COALESCE((SELECT enabled FROM datasets WHERE name = ?), 0))
                   ON CONFLICT(name) DO UPDATE SET
                       data_asset = excluded.data_asset,
                       dataset_id = excluded.dataset_id,
                       industry   = excluded.industry""",
                (r["name"], r["data_asset"], r["dataset_id"], r["industry"], r["name"]),
            )
            resolved[r["name"]] = r["dataset_id"]
    return resolved


_KEYS_ROW_COUNT = ("row_count", "rowCount", "records", "record_count", "recordCount",
                   "total", "count")
_KEYS_LAST_UPDATED = ("last-updated", "last_updated", "lastUpdated", "updated", "modified",
                      "last_update_date")


def fetch_details(dataset_id: str) -> dict:
    """GET /dataset/{id}/details/ -- row count, industry, and freshness. {} on failure."""
    payload = _get(f"/dataset/{dataset_id}/details/")
    if not isinstance(payload, dict):
        return {}

    merged = dict(payload)
    for k in ("metadata", "results", "data", "details"):
        inner = payload.get(k)
        if isinstance(inner, dict):
            merged = {**inner, **merged}
            break
        if isinstance(inner, list) and inner and isinstance(inner[0], dict):
            merged = {**inner[0], **merged}
            break

    raw_count = _first(merged, _KEYS_ROW_COUNT)
    try:
        row_count = int(float(raw_count)) if raw_count is not None else None
    except (TypeError, ValueError):
        row_count = None
    return {
        "row_count": row_count,
        "last_updated": _first(merged, _KEYS_LAST_UPDATED),
        "industry": _first(merged, _KEYS_INDUSTRY),
    }


def _rows_of(payload) -> list[dict]:
    """Pull the row list out of a /data/ or /dictionary/ payload."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for k in ("row_data", "results", "data", "rows", "records", "items"):
            if isinstance(payload.get(k), list):
                return [r for r in payload[k] if isinstance(r, dict)]
    return []


def fetch_dictionary(dataset_id: str) -> list[dict]:
    """GET /dataset/{id}/dictionary/ -- column names, descriptions, types."""
    return _rows_of(_get(f"/dataset/{dataset_id}/dictionary/"))


def fetch_data(dataset_id: str) -> list[dict]:
    """GET /dataset/{id}/data/ -- the FULL dataset. There is no way to ask for less."""
    payload = _get(f"/dataset/{dataset_id}/data/")
    if isinstance(payload, dict) and payload.get("has_more"):
        log.error("FERC dataset %s returned has_more=true -- the pull is TRUNCATED and "
                  "projections from it are incomplete", dataset_id)
    return _rows_of(payload)


def row_hash(row: dict) -> str:
    """Stable content hash of one source row."""
    canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_DICT_KEYS_COLUMN = ("column", "column_name", "columnName", "name", "field")
_DICT_KEYS_DESC = ("description", "definition", "desc", "comment")
_DICT_KEYS_TYPE = ("data_type", "dataType", "type", "datatype")


def store_dictionary(dataset_name: str, entries: list[dict], db_path=None) -> int:
    """Upsert a dataset's data dictionary into schema_docs. Returns rows written."""
    if not entries:
        return 0
    now = _now()
    written = 0
    with ferc_store.get_ferc_db(db_path) as conn:
        for e in entries:
            col = _first(e, _DICT_KEYS_COLUMN)
            if not col:
                continue
            conn.execute(
                """INSERT INTO schema_docs
                       (table_name, column_name, data_type, description, source, updated_at)
                   VALUES (?, ?, ?, ?, 'ferc_dictionary', ?)
                   ON CONFLICT(table_name, column_name) DO UPDATE SET
                       data_type   = excluded.data_type,
                       description = excluded.description,
                       updated_at  = excluded.updated_at""",
                (dataset_name, col, _first(e, _DICT_KEYS_TYPE),
                 _first(e, _DICT_KEYS_DESC) or "(no description provided by FERC)", now),
            )
            written += 1
    return written


def store_rows(dataset_name: str, rows: list[dict], db_path=None) -> dict:
    """Upsert raw rows into dataset_rows. Returns {"new": n, "seen": n}."""
    now = _now()
    with ferc_store.get_ferc_db(db_path) as conn:
        before = conn.execute(
            "SELECT COUNT(*) c FROM dataset_rows WHERE dataset_name = ?",
            (dataset_name,),
        ).fetchone()["c"]

        for row in rows:
            conn.execute(
                """INSERT INTO dataset_rows
                       (dataset_name, row_hash, payload, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(dataset_name, row_hash) DO UPDATE SET
                       last_seen_at = excluded.last_seen_at""",
                (dataset_name, row_hash(row),
                 json.dumps(row, sort_keys=True, separators=(",", ":"), default=str),
                 now, now),
            )

        after = conn.execute(
            "SELECT COUNT(*) c FROM dataset_rows WHERE dataset_name = ?",
            (dataset_name,),
        ).fetchone()["c"]
    return {"new": after - before, "seen": len(rows)}


def sync_dataset(name: str, dataset_id: str, db_path=None) -> dict:
    """Full pull for one dataset: details -> size guard -> dictionary -> data -> store."""
    status = {"name": name, "state": "ok", "rows": 0, "new": 0}

    details = fetch_details(dataset_id)
    row_count = details.get("row_count")

    if row_count is not None and row_count > config.FERC_MAX_DATASET_ROWS:
        msg = (f"skipped: {row_count} rows exceeds FERC_MAX_DATASET_ROWS="
               f"{config.FERC_MAX_DATASET_ROWS} and the API cannot page")
        log.warning("FERC dataset %r %s", name, msg)
        _record(name, dataset_id, details, msg, db_path)
        status.update(state="skipped", rows=row_count, error=msg)
        return status

    store_dictionary(name, fetch_dictionary(dataset_id), db_path)

    rows = fetch_data(dataset_id)
    if not rows:
        msg = "no rows returned"
        _record(name, dataset_id, details, msg, db_path)
        status.update(state="empty", error=msg)
        return status

    counts = store_rows(name, rows, db_path)
    _record(name, dataset_id, details, None, db_path, pulled_rows=len(rows))
    status.update(rows=len(rows), new=counts["new"])
    log.info("FERC %r: %d rows (%d new)", name, len(rows), counts["new"])
    return status


def _record(name, dataset_id, details, error, db_path, pulled_rows=None):
    with ferc_store.get_ferc_db(db_path) as conn:
        conn.execute(
            """UPDATE datasets
                  SET dataset_id     = ?,
                      row_count      = COALESCE(?, row_count),
                      last_updated   = COALESCE(?, last_updated),
                      last_pulled_at = ?,
                      last_error     = ?
                WHERE name = ?""",
            (dataset_id,
             pulled_rows if pulled_rows is not None else details.get("row_count"),
             details.get("last_updated"), _now(), error, name),
        )
