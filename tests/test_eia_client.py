import pytest

from server import eia_client, eia_store


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.requested = []

    def get(self, url, params=None, timeout=None):
        self.requested.append((url, params))
        for fragment, response in self.routes.items():
            if fragment in url:
                return response
        return FakeResponse(None, status_code=404)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "eia.db"
    eia_store.init_eia_db(path)
    return path


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "x" * 32)


def _install(monkeypatch, routes):
    fake = FakeSession(routes)
    monkeypatch.setattr(eia_client, "_session", fake)
    return fake


METADATA_PAYLOAD = {
    "response": {
        "facets": [{"id": "stateid", "description": "State"},
                   {"id": "sectorid", "description": "Sector"}],
        "frequency": [{"id": "annual"}, {"id": "monthly"}],
        "data": {"customers": {"units": "count"}, "price": {"units": "cents/kWh"}},
    }
}

DATA_PAYLOAD = {
    "response": {
        "data": [
            {"period": "2024", "stateid": "CA", "sectorid": "RES",
             "customers": "100", "price": "20.5"},
            {"period": "2024", "stateid": "TX", "sectorid": "RES",
             "customers": "200", "price": "12.1"},
        ]
    }
}


def test_fetch_route_metadata_parses_facets_and_columns(monkeypatch):
    _install(monkeypatch, {"electricity/retail-sales": FakeResponse(METADATA_PAYLOAD)})
    meta = eia_client.fetch_route_metadata("electricity/retail-sales")
    assert set(meta["facets"]) == {"stateid", "sectorid"}
    assert set(meta["data_columns"]) == {"customers", "price"}
    assert "annual" in meta["frequencies"]


def test_fetch_route_metadata_empty_on_404(monkeypatch):
    _install(monkeypatch, {})
    meta = eia_client.fetch_route_metadata("electricity/unknown-route")
    assert meta == {"facets": [], "data_columns": [], "frequencies": []}


def test_fetch_route_data_unwraps_response_envelope(monkeypatch):
    _install(monkeypatch, {"electricity/retail-sales/data": FakeResponse(DATA_PAYLOAD)})
    rows = eia_client.fetch_route_data("electricity/retail-sales", ["customers", "price"])
    assert len(rows) == 2
    assert rows[0]["stateid"] == "CA"


def test_rate_limit_raises(monkeypatch):
    _install(monkeypatch, {"electricity/retail-sales": FakeResponse(None, status_code=429)})
    with pytest.raises(eia_client.EIARateLimitError):
        eia_client.fetch_route_metadata("electricity/retail-sales")


def test_store_rows_is_idempotent(db):
    rows = DATA_PAYLOAD["response"]["data"]
    first = eia_client.store_rows("electricity/retail-sales", rows, db)
    second = eia_client.store_rows("electricity/retail-sales", rows, db)
    assert first["new"] == 2
    assert second["new"] == 0


def test_project_rows_writes_facts_keyed_by_facet(db):
    rows = DATA_PAYLOAD["response"]["data"]
    eia_client.project_rows("electricity/retail-sales", rows,
                            ["customers", "price"], ["stateid", "sectorid"], db)
    with eia_store.get_eia_db_readonly(db) as conn:
        facts = conn.execute(
            "SELECT facet_key, metric, value FROM eia_facts ORDER BY facet_key, metric"
        ).fetchall()
    assert len(facts) == 4
    ca = [f for f in facts if "stateid=CA" in f["facet_key"]]
    assert any(f["metric"] == "customers" and f["value"] == 100.0 for f in ca)


def test_sync_route_full_pipeline(monkeypatch, db):
    _install(monkeypatch, {
        "electricity/retail-sales/data": FakeResponse(DATA_PAYLOAD),
        "electricity/retail-sales": FakeResponse(METADATA_PAYLOAD),
    })
    status = eia_client.sync_route(
        {"path": "electricity/retail-sales",
         "candidate_data_columns": ["customers", "price"],
         "preferred_frequency": "annual"},
        db,
    )
    assert status["state"] == "ok"
    assert status["rows"] == 2
    with eia_store.get_eia_db_readonly(db) as conn:
        route = conn.execute(
            "SELECT frequency, last_error FROM eia_routes WHERE path = ?",
            ("electricity/retail-sales",),
        ).fetchone()
    assert route["last_error"] is None


def test_sync_route_skips_on_empty_metadata(monkeypatch, db):
    _install(monkeypatch, {})
    status = eia_client.sync_route({"path": "electricity/does-not-exist"}, db)
    assert status["state"] == "skipped"
