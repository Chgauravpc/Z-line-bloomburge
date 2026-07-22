import pytest

from server import puc_client, puc_store


class FakeAdapter:
    def __init__(self, dockets):
        self.dockets = dockets
        self.calls = []

    def search_dockets(self, query=None, date_from=None, date_to=None, limit=100):
        self.calls.append((query, date_from, date_to, limit))
        return self.dockets

    def fetch_docket(self, docket_id):
        for d in self.dockets:
            if d["docket_id"] == docket_id:
                return d
        return {}


class BrokenAdapter:
    def search_dockets(self, **kwargs):
        raise RuntimeError("boom")

    def fetch_docket(self, docket_id):
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def _clean_registry():
    puc_client.unregister_all()
    yield
    puc_client.unregister_all()


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "puc.db"
    puc_store.init_puc_db(path)
    return path


DOCKETS = [{"docket_id": "24-1", "case_description": "Rate case", "case_type": "rate",
            "date_filed": "2024-01-01", "status": "open"}]


def test_available_is_false_with_no_adapters():
    assert puc_client.available_states() == []
    assert not puc_client.available()


def test_register_and_dispatch():
    puc_client.register_adapter("ca", FakeAdapter(DOCKETS))
    assert puc_client.available_states() == ["CA"]
    assert puc_client.available()
    assert puc_client.search_dockets("ca") == DOCKETS
    assert puc_client.fetch_docket("CA", "24-1") == DOCKETS[0]


def test_dispatch_to_unknown_state_returns_empty():
    assert puc_client.search_dockets("ZZ") == []
    assert puc_client.fetch_docket("ZZ", "x") == {}


def test_adapter_exception_degrades_to_empty():
    puc_client.register_adapter("ca", BrokenAdapter())
    assert puc_client.search_dockets("ca") == []
    assert puc_client.fetch_docket("ca", "x") == {}


def test_sync_state_writes_through_to_store(db):
    puc_client.register_adapter("ca", FakeAdapter(DOCKETS))
    status = puc_client.sync_state("ca", db)
    assert status["status"] == "ok"
    assert status["rows"] == 1

    overview = puc_store.docket_overview("CA", "24-1", db_path=db)
    assert overview["docket"]["case_type"] == "rate"


def test_sync_state_skips_unregistered_state(db):
    status = puc_client.sync_state("zz", db)
    assert status["status"] == "skipped"


def test_sync_state_records_empty_result(db):
    puc_client.register_adapter("ca", FakeAdapter([]))
    status = puc_client.sync_state("ca", db)
    assert status["status"] == "empty"
    with puc_store.get_puc_db_readonly(db) as conn:
        row = conn.execute(
            "SELECT last_error FROM puc_ingest_state WHERE state='CA'"
        ).fetchone()
    assert row["last_error"] == "no dockets returned"
