"""Tests for server/ferc_client.py.

Two of these pin failure modes that produce WRONG data rather than an error, which is why
they are worth more than the rest of the file put together:

  * test_dataset_id_change_is_detected -- FERC documents that dataset ids move. Resolving
    by id would silently load a different dataset; nothing in the response would look off.
  * test_size_guard_prevents_data_fetch -- the API cannot page or filter, so an oversized
    dataset has to be refused before /data/ is called, not while streaming it.

All offline: ferc_client keeps a module-level `_session`, which is the monkeypatch seam.
"""

import json

import pytest

from server import config, ferc_client, ferc_store


class FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """Routes GETs by URL substring. Records every path requested."""

    def __init__(self, routes):
        self.routes = routes
        self.requested = []

    def get(self, url, headers=None, timeout=None):
        self.requested.append(url)
        for fragment, response in self.routes.items():
            if fragment in url:
                return response
        return FakeResponse(None, status_code=404)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "ferc.db"
    ferc_store.init_ferc_db(path)
    return path


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("FERC_API_KEY", "x" * 40)


def _install(monkeypatch, routes):
    fake = FakeSession(routes)
    monkeypatch.setattr(ferc_client, "_session", fake)
    return fake


# --- catalog shape tolerance ---------------------------------------------------------

CATALOG_NESTED = [{
    "name": "Company Registration",
    "industry": "Electric",
    "datasets": [
        {"id": "12", "name": "FERC Company Identifier Listing"},
        {"id": "13", "name": "Something Else"},
    ],
}]


def test_extract_datasets_nested():
    rows = ferc_client._extract_datasets(CATALOG_NESTED)
    assert len(rows) == 2
    cid = next(r for r in rows if r["name"] == "FERC Company Identifier Listing")
    assert cid["dataset_id"] == "12"
    assert cid["data_asset"] == "Company Registration"


def test_extract_datasets_tolerates_envelope_and_alt_keys():
    """The live payload's key names are undocumented, so the extractor accepts several
    plausible spellings. This is scaffolding until a real response is captured."""
    payload = {"results": [{
        "title": "Market-Based Rate Database",
        "dataSets": [{"datasetId": "40", "title": "MBR Authorizations"}],
    }]}
    rows = ferc_client._extract_datasets(payload)
    assert rows == [{"name": "MBR Authorizations", "dataset_id": "40",
                     "data_asset": "Market-Based Rate Database", "industry": None}]


def test_extract_datasets_skips_incomplete_entries():
    """An entry without both a name and an id is skipped, never guessed at."""
    payload = [{"name": "Asset", "datasets": [
        {"id": "1"},                      # no name
        {"name": "No id here"},           # no id
        {"id": "2", "name": "Good One"},
    ]}]
    rows = ferc_client._extract_datasets(payload)
    assert [r["name"] for r in rows] == ["Good One"]


def test_extract_datasets_handles_garbage():
    for junk in (None, "", 42, [], {}, [None, "x"], {"results": "notalist"}):
        assert ferc_client._extract_datasets(junk) == []


# --- the id-drift defence ------------------------------------------------------------

def test_sync_catalog_resolves_by_name(monkeypatch, db):
    _install(monkeypatch, {"/data-assets/": FakeResponse(CATALOG_NESTED)})
    resolved = ferc_client.sync_catalog(db)
    assert resolved["FERC Company Identifier Listing"] == "12"

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute(
            "SELECT * FROM datasets WHERE name = 'FERC Company Identifier Listing'"
        ).fetchone()
    assert row["dataset_id"] == "12"
    assert row["data_asset"] == "Company Registration"


def test_dataset_id_change_is_detected_and_followed(monkeypatch, db, caplog):
    """FERC states ids change over time. The name is the stable key; a moved id must be
    followed AND logged, because silently loading a different dataset under the same name
    is the worst outcome available here -- wrong data with no error."""
    _install(monkeypatch, {"/data-assets/": FakeResponse(CATALOG_NESTED)})
    ferc_client.sync_catalog(db)

    moved = [{
        "name": "Company Registration",
        "datasets": [{"id": "99", "name": "FERC Company Identifier Listing"}],
    }]
    _install(monkeypatch, {"/data-assets/": FakeResponse(moved)})
    with caplog.at_level("WARNING"):
        resolved = ferc_client.sync_catalog(db)

    assert resolved["FERC Company Identifier Listing"] == "99", "must follow the new id"
    assert any("id moved" in r.message for r in caplog.records), "must be logged loudly"

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute(
            "SELECT dataset_id FROM datasets WHERE name = 'FERC Company Identifier Listing'"
        ).fetchone()
    assert row["dataset_id"] == "99"


def test_sync_catalog_preserves_enabled_flag(monkeypatch, db):
    """A catalog refresh must not silently re-enable or disable datasets an operator chose."""
    _install(monkeypatch, {"/data-assets/": FakeResponse(CATALOG_NESTED)})
    ferc_client.sync_catalog(db)
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("UPDATE datasets SET enabled = 1 WHERE name = 'Something Else'")

    ferc_client.sync_catalog(db)
    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute(
            "SELECT enabled FROM datasets WHERE name = 'Something Else'").fetchone()
    assert row["enabled"] == 1


# --- size guard ----------------------------------------------------------------------

def test_size_guard_prevents_data_fetch(monkeypatch, db):
    """Oversized datasets must be refused BEFORE /data/ is requested. The API has no
    pagination, so there is no partial-fetch fallback -- the request would simply pull
    everything and blow memory or the read timeout."""
    monkeypatch.setattr(config, "FERC_MAX_DATASET_ROWS", 100)
    fake = _install(monkeypatch, {
        "/details/": FakeResponse({"row_count": 5000}),
        "/data/": FakeResponse([{"should": "never be fetched"}]),
    })
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name, dataset_id) VALUES ('Big', '7')")

    status = ferc_client.sync_dataset("Big", "7", db)

    assert status["state"] == "skipped"
    assert not any("/data/" in u for u in fake.requested), "must not fetch the payload"
    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT last_error FROM datasets WHERE name='Big'").fetchone()
    assert "exceeds" in row["last_error"]


# --- row hashing and diff ------------------------------------------------------------

def test_row_hash_is_key_order_independent():
    """The API does not guarantee key order. Without sort_keys, a re-serialized identical
    row would hash differently and every pull would look like a complete rewrite."""
    assert ferc_client.row_hash({"a": 1, "b": 2}) == ferc_client.row_hash({"b": 2, "a": 1})
    assert ferc_client.row_hash({"a": 1}) != ferc_client.row_hash({"a": 2})


def test_repeated_sync_does_not_duplicate_rows(monkeypatch, db):
    """The bulk-diff contract: pulling the same dataset twice yields one row per source
    row, with first_seen_at preserved and last_seen_at advanced."""
    rows = [{"cid": "C1", "name": "Duke"}, {"cid": "C2", "name": "Southern"}]
    _install(monkeypatch, {
        "/details/": FakeResponse({"row_count": 2}),
        "/dictionary/": FakeResponse([]),
        "/data/": FakeResponse(rows),
    })
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name, dataset_id) VALUES ('CID', '12')")

    first = ferc_client.sync_dataset("CID", "12", db)
    assert first["rows"] == 2 and first["new"] == 2

    second = ferc_client.sync_dataset("CID", "12", db)
    assert second["rows"] == 2 and second["new"] == 0, "re-seeing rows must not re-insert"

    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM dataset_rows WHERE dataset_name='CID'"
        ).fetchone()["c"] == 2


def test_rows_absent_from_a_pull_are_retained(monkeypatch, db):
    """A partial or failed pull must not destroy history, so rows missing from a later
    pull are soft-retained rather than deleted. last_seen_at records their absence."""
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name, dataset_id) VALUES ('CID', '12')")

    _install(monkeypatch, {
        "/details/": FakeResponse({"row_count": 2}), "/dictionary/": FakeResponse([]),
        "/data/": FakeResponse([{"cid": "C1"}, {"cid": "C2"}]),
    })
    ferc_client.sync_dataset("CID", "12", db)

    _install(monkeypatch, {
        "/details/": FakeResponse({"row_count": 1}), "/dictionary/": FakeResponse([]),
        "/data/": FakeResponse([{"cid": "C1"}]),
    })
    ferc_client.sync_dataset("CID", "12", db)

    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM dataset_rows WHERE dataset_name='CID'"
        ).fetchone()["c"] == 2, "the vanished row must still be on disk"


# --- dictionary / schema_docs --------------------------------------------------------

def test_dictionary_populates_schema_docs(monkeypatch, db):
    """FERC's dictionary endpoint is free authoritative documentation, and it is what makes
    the database self-describing for a future text-to-SQL agent."""
    entries = [{"column_name": "cid", "description": "Company Identifier", "data_type": "text"}]
    assert ferc_client.store_dictionary("CID", entries, db) == 1
    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute(
            "SELECT * FROM schema_docs WHERE table_name='CID' AND column_name='cid'"
        ).fetchone()
    assert row["description"] == "Company Identifier"
    assert row["source"] == "ferc_dictionary"


def test_missing_dictionary_is_not_fatal(monkeypatch, db):
    """The docs state dictionaries do not exist for every dataset -- a 404 is normal."""
    _install(monkeypatch, {
        "/details/": FakeResponse({"row_count": 1}),
        "/data/": FakeResponse([{"cid": "C1"}]),
        # no /dictionary/ route -> FakeSession returns 404
    })
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT INTO datasets (name, dataset_id) VALUES ('CID', '12')")

    status = ferc_client.sync_dataset("CID", "12", db)
    assert status["state"] == "ok" and status["rows"] == 1


# --- error contracts -----------------------------------------------------------------

def test_rate_limit_raises(monkeypatch, db):
    """429 propagates so the loop backs off, mirroring SECRateLimitError."""
    _install(monkeypatch, {"/data-assets/": FakeResponse({}, status_code=429)})
    with pytest.raises(ferc_client.FERCRateLimitError):
        ferc_client.fetch_catalog()


def test_auth_failure_returns_empty_not_raise(monkeypatch, db, caplog):
    """A bad key must degrade, not crash the refresh loop."""
    _install(monkeypatch, {"/data-assets/": FakeResponse({}, status_code=403)})
    with caplog.at_level("ERROR"):
        assert ferc_client.fetch_catalog() == []
    assert any("FERC_API_KEY" in r.message for r in caplog.records)


def test_api_key_is_sent_as_header(monkeypatch, db):
    """Header form, not ?api_key= -- the query form leaks the key into URLs and logs."""
    captured = {}

    class HeaderSpy(FakeSession):
        def get(self, url, headers=None, timeout=None):
            captured.update(headers or {})
            return super().get(url, headers=headers, timeout=timeout)

    monkeypatch.setattr(ferc_client, "_session",
                        HeaderSpy({"/data-assets/": FakeResponse(CATALOG_NESTED)}))
    ferc_client.fetch_catalog()
    assert captured.get("X-Api-Key") == "x" * 40
