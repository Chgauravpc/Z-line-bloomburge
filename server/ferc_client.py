"""All api.data.ferc.gov calls, isolated here so callers (the refresh loop and the /api/ferc
router) never touch the FERC API directly -- mirrors server/sec_client.py.

Every function is defensive: partial/total failures return empty rather than raising, since
these run unattended. The one deliberate exception is HTTP 429 (rate limit), which
propagates as FERCRateLimitError so the loop can back off instead of recording a miss --
the same contract yf_client and sec_client keep.

FERC access rules baked in here (docs/ferc-api-reference.txt):
  * An API key is MANDATORY, passed as the X-Api-Key header. The query-parameter form
    (?api_key=) also works but puts the key in URLs and server logs, so it is not used.
  * Rate limit is 1,000 requests/hour, rolling, reported back in X-RateLimit-Limit and
    X-RateLimit-Remaining. The daily sweep uses ~3 requests per dataset, so the limit is
    not a binding constraint -- but remaining is logged so a change is noticeable.
  * FERC output is a US Government Work in the public domain, freely redistributable.

--- Three API properties that shape everything below ---------------------------------
1. THERE IS NO FILTERING. The docs are explicit: "There is currently no ability to return
   a filtered subset of this data." No date range, no per-company filter, no pagination.
   Every pull is the entire dataset, so change detection is a row-hash diff rather than a
   cursor or a watermark.
2. DATASET IDS CHANGE OVER TIME. The docs say so directly. Every id is therefore resolved
   by dataset NAME from /data-assets/ on each run. A hardcoded id is not a stale-data bug,
   it is a WRONG-data bug: id 7 may quietly become a different dataset, and nothing about
   the response would look wrong.
3. THIS IS NOT AN eLIBRARY API. Four endpoints over ~41 curated datasets. There is no
   docket search, no document retrieval, and no Form 1 (that comes from PUDL). Anything
   document-shaped is out of scope for this module by construction.

--- Response-shape caveat -------------------------------------------------------------
The /data-assets/ payload is documented only in prose: a top-level array of data assets,
each carrying a nested array of datasets with their ids. The exact key names are NOT
documented and have not been observed against the live API yet. _extract_datasets() below
is therefore written to tolerate several plausible spellings, and is the SINGLE place that
needs editing once a real response is in hand. Everything downstream consumes the
normalized DatasetRef, not FERC's wire shape.
"""

import hashlib
import json
import logging
from datetime import datetime, timezone

import requests

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc")

_session = requests.Session()


class FERCRateLimitError(Exception):
    """Raised on HTTP 429. Callers back off and retry rather than recording a failure."""


def api_key() -> str:
    """Read at call time, not import -- see the same note in server/llm.py."""
    import os
    return os.environ.get("FERC_API_KEY", "").strip()


def available() -> bool:
    return bool(config.FERC_ENABLED and api_key())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(path: str):
    """One GET against the FERC API with the mandatory key header.

    429 -> FERCRateLimitError; every other HTTP/network error is swallowed to None so one
    bad dataset never takes down a sweep. Returns the parsed JSON body.
    """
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

    # Surfaced so a shrinking budget is visible in the logs before it becomes a 429.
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
        # Expected for /dictionary/ -- the docs note data dictionaries do not exist for
        # every dataset. Not an error worth logging loudly.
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


# --- catalog resolution --------------------------------------------------------------

# Key spellings for the fields we need out of /data-assets/.
#
# VERIFIED against the live API 2026-07-19. The real payload is:
#   {"data-assets": [ {"title", "description", "program_office", "url",
#                      "point_of_contact_email", "point_of_contact_name", "source",
#                      "data-sets": [ {"id", "title", "url", "description"} ]} ]}
# Note the HYPHENS in "data-assets"/"data-sets" -- the original guesses used underscores
# and camelCase and matched nothing, silently yielding zero datasets. Verified spellings
# are listed FIRST; the remaining candidates are kept only as drift tolerance.
#
# There is no industry field at catalog level -- it comes from /details/ instead.
_KEYS_DATASET_LIST = ("data-sets", "datasets", "dataSets", "data_sets", "children", "items")
_KEYS_ID = ("id", "dataset_id", "datasetId", "datasetID")
_KEYS_NAME = ("title", "name", "dataset_name", "datasetName", "label")
_KEYS_ASSET_NAME = ("title", "name", "data_asset", "dataAsset", "label")
_KEYS_INDUSTRY = ("industry", "industries", "sector")


def _first(obj: dict, keys: tuple) -> str | None:
    """First present, non-empty value among `keys`. Coerced to str."""
    for k in keys:
        v = obj.get(k)
        if v not in (None, "", []):
            return str(v) if not isinstance(v, list) else ", ".join(str(x) for x in v)
    return None


def _extract_datasets(payload) -> list[dict]:
    """Flatten /data-assets/ into [{name, dataset_id, data_asset, industry}].

    THE ONE PLACE that knows FERC's catalog wire shape. Tolerant by design: the payload may
    be a bare list or wrapped in an envelope, and the nested dataset array's key name is
    undocumented. Anything lacking both a name and an id is skipped rather than guessed at.
    """
    if payload is None:
        return []
    # Envelope tolerance: {"results": [...]} / {"data": [...]} / bare list.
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
        # Some catalogs are flat -- a dataset entry with an id at the top level and no
        # nested array. Treat the asset itself as the dataset in that case.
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
    """Refresh the `datasets` table from /data-assets/ and return {name: dataset_id}.

    Resolution is BY NAME. When a name's id differs from the one last seen, that is logged
    at WARNING -- it is the documented-but-invisible failure mode this whole function
    exists to defend against, and a silent swap would poison every downstream table.
    """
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


# --- per-dataset endpoints -----------------------------------------------------------

_KEYS_ROW_COUNT = ("row_count", "rowCount", "records", "record_count", "recordCount",
                   "total", "count")
# Hyphenated spellings are the live ones -- see fetch_details.
_KEYS_LAST_UPDATED = ("last-updated", "last_updated", "lastUpdated", "updated", "modified",
                      "last_update_date")


def fetch_details(dataset_id: str) -> dict:
    """GET /dataset/{id}/details/ -- row count, industry, and freshness. {} on failure.

    VERIFIED 2026-07-19. The real payload splits across two levels, which is why this
    merges rather than descending into the envelope:

        {"metadata": [ {"id", "title", "industry", "last-updated", "security-level",
                        "contains-dictionary", ...} ],
         "row_count": 6400}

    row_count sits at the TOP level while last-updated and industry sit inside metadata[0],
    so replacing the payload with the envelope (the original approach) would have found the
    timestamp but lost the row count -- and the row count is what feeds the size guard.
    """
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
            # Outer keys win: row_count is only ever at the top level.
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
    """Pull the row list out of a /data/ or /dictionary/ payload.

    VERIFIED 2026-07-19. The two endpoints differ in shape:
      /data/        -> {"row_data": [...], "has_more": false}
      /dictionary/  -> a bare list of column descriptors
    "row_data" was missing from the original guesses, so every /data/ pull yielded zero
    rows. Both real shapes are handled first; the rest is drift tolerance.
    """
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for k in ("row_data", "results", "data", "rows", "records", "items"):
            if isinstance(payload.get(k), list):
                return [r for r in payload[k] if isinstance(r, dict)]
    return []


def fetch_dictionary(dataset_id: str) -> list[dict]:
    """GET /dataset/{id}/dictionary/ -- column names, descriptions, types.

    A 404 is normal: the docs state dictionaries do not exist for every dataset. This is
    the free authoritative documentation that feeds schema_docs, which is what makes the
    database self-describing for a future text-to-SQL agent.
    """
    return _rows_of(_get(f"/dataset/{dataset_id}/dictionary/"))


def fetch_data(dataset_id: str) -> list[dict]:
    """GET /dataset/{id}/data/ -- the FULL dataset. There is no way to ask for less.

    The live payload carries a `has_more` flag that the documentation never mentions (it
    states outright that filtering and paging are unavailable). Observed false on every
    dataset tried, including a 21,287-row pull returned whole -- so there is no paging to
    implement yet, and no documented offset parameter to implement it with.

    It is logged rather than ignored because if it ever turns true we would be silently
    projecting a partial dataset, and rows absent from a pull are soft-retained -- meaning
    truncation would look exactly like a healthy sync.
    """
    payload = _get(f"/dataset/{dataset_id}/data/")
    if isinstance(payload, dict) and payload.get("has_more"):
        log.error("FERC dataset %s returned has_more=true -- the pull is TRUNCATED and "
                  "projections from it are incomplete", dataset_id)
    return _rows_of(payload)


# --- row hashing + persistence -------------------------------------------------------

def row_hash(row: dict) -> str:
    """Stable content hash of one source row.

    sort_keys makes it independent of key order, which the API does not guarantee; without
    it, a re-serialized identical row would hash differently and every pull would look like
    a full rewrite. This hash IS the change-detection mechanism, because the API offers no
    cursor, no modified-since filter, and no pagination.
    """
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
    """Upsert raw rows into dataset_rows. Returns {"new": n, "seen": n}.

    Rows absent from this pull are deliberately NOT deleted. A partial or failed pull would
    otherwise destroy history, and `last_seen_at` already records presence -- so absence is
    inferable without a destructive write.
    """
    now = _now()
    with ferc_store.get_ferc_db(db_path) as conn:
        # `new` is measured as a before/after row-count delta.
        #
        # Two more obvious approaches are both wrong: sqlite3's rowcount is 1 for BOTH
        # branches of an upsert, so it cannot tell an insert from a conflict-update; and
        # counting `first_seen_at = now` breaks whenever two syncs land in the same
        # timestamp tick (_now() is second-resolution), which makes the second sync report
        # the first sync's rows as new. A count delta is immune to both.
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
    """Full pull for one dataset: details -> size guard -> dictionary -> data -> store.

    Returns a small status dict. Never raises except FERCRateLimitError; every other
    failure is recorded in datasets.last_error and reported back as skipped/failed, so one
    bad dataset does not abort the cycle.
    """
    status = {"name": name, "state": "ok", "rows": 0, "new": 0}

    details = fetch_details(dataset_id)
    row_count = details.get("row_count")

    # Size guard BEFORE /data/. The API cannot page or filter, so an oversized dataset has
    # to be refused up front -- there is no way to stream a subset of it.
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
