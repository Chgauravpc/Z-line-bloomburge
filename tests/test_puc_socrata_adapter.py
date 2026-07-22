import pytest

from server.puc.socrata_adapter import SocrataPUCAdapter, SocrataRateLimitError


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.requests.append((url, params, headers))
        return self.response


ROWS = [
    {"docket_number": "24-00123", "description": "Rate case", "case_type": "rate",
     "filed_date": "2024-03-01", "docket_status": "open"},
]


def _adapter(monkeypatch, response, **kwargs):
    import server.puc.socrata_adapter as mod
    fake = FakeSession(response)
    monkeypatch.setattr(mod, "_session", fake)
    adapter = SocrataPUCAdapter(
        domain="data.example.gov",
        dockets_dataset_id="abcd-1234",
        field_map={"docket_id": "docket_number", "case_description": "description",
                   "date_filed": "filed_date", "status": "docket_status"},
        **kwargs,
    )
    return adapter, fake


def test_search_dockets_normalizes_field_map(monkeypatch):
    adapter, fake = _adapter(monkeypatch, FakeResponse(ROWS))
    dockets = adapter.search_dockets(limit=10)
    assert dockets[0]["docket_id"] == "24-00123"
    assert dockets[0]["case_description"] == "Rate case"
    assert dockets[0]["date_filed"] == "2024-03-01"


def test_search_dockets_sends_app_token(monkeypatch):
    monkeypatch.setenv("MY_STATE_TOKEN", "secret-token")
    adapter, fake = _adapter(monkeypatch, FakeResponse(ROWS), app_token_env="MY_STATE_TOKEN")
    adapter.search_dockets()
    _, _, headers = fake.requests[0]
    assert headers["X-App-Token"] == "secret-token"


def test_search_dockets_rejects_malformed_date(monkeypatch):
    adapter, fake = _adapter(monkeypatch, FakeResponse(ROWS))
    adapter.search_dockets(date_from="not-a-date; DROP TABLE dockets")
    _, params, _ = fake.requests[0]
    assert "$where" not in params


def test_search_dockets_accepts_valid_date_range(monkeypatch):
    adapter, fake = _adapter(monkeypatch, FakeResponse(ROWS))
    adapter.search_dockets(date_from="2024-01-01", date_to="2024-12-31")
    _, params, _ = fake.requests[0]
    assert "2024-01-01" in params["$where"]
    assert "2024-12-31" in params["$where"]


def test_rate_limit_raises(monkeypatch):
    adapter, fake = _adapter(monkeypatch, FakeResponse(None, status_code=429))
    with pytest.raises(SocrataRateLimitError):
        adapter.search_dockets()


def test_fetch_docket_returns_empty_when_not_found(monkeypatch):
    adapter, fake = _adapter(monkeypatch, FakeResponse([]))
    assert adapter.fetch_docket("does-not-exist") == {}
