"""Tests for server/sec_client.py archive-URL resolution.

Offline: _edgar_cik_by_ticker (the only network call these exercise) is monkeypatched, so no
request touches EDGAR. Covers the archive-CIK resolver that fixes the XOM 404 -- a ticker whose
company_tickers.json CIK is an alias entity that owns no /Archives folder.
"""

import pytest

from server import sec_client


@pytest.fixture(autouse=True)
def _clear_archive_cache():
    sec_client._ARCHIVE_CIK.clear()
    yield
    sec_client._ARCHIVE_CIK.clear()


def test_archive_cik_unchanged_when_entity_self_files(monkeypatch):
    # The entity's own CIK appears among its filings' accession prefixes, so its folder holds the
    # documents. It is returned as-is with no lookup -- the common case for every normal ticker.
    called = []
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: called.append(t) or "999")
    accns = ["0001045810-26-000021", "0001045810-26-000052"]
    assert sec_client._archive_cik("NVDA", "0001045810", accns) == "0001045810"
    assert called == [], "a self-filing entity must not trigger a network lookup"


def test_archive_cik_resolves_registrant_for_alias_entity(monkeypatch):
    # XOM shape: the ticker maps to alias 2115436, which self-files nothing; every document lives
    # under registrant 34088 (or an agent, 1193125). The registrant is resolved by 10-K lookup.
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: "0000034088")
    accns = ["0000034088-26-000085", "0001193125-26-291986", "0000034088-26-000078"]
    assert sec_client._archive_cik("XOM", "0002115436", accns) == "0000034088"


def test_archive_cik_falls_back_to_modal_prefix(monkeypatch):
    # If the 10-K lookup fails, use the most common accession prefix rather than the broken alias.
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: None)
    accns = ["0000034088-26-1", "0000034088-26-2", "0001193125-26-3"]
    assert sec_client._archive_cik("XOM", "0002115436", accns) == "34088"


def test_archive_cik_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker",
                        lambda t: calls.append(t) or "0000034088")
    accns = ["0000034088-26-1", "0001193125-26-2"]
    sec_client._archive_cik("XOM", "0002115436", accns)
    sec_client._archive_cik("XOM", "0002115436", accns)
    assert calls == ["XOM"], "the registrant must be resolved once, then served from cache"


def test_archive_cik_unchanged_when_no_accessions():
    # Nothing to judge by -> leave the mapped CIK untouched rather than guess.
    assert sec_client._archive_cik("XOM", "0002115436", []) == "0002115436"


# --- comps drivers: provenance + tag-fallback extraction (offline, synthetic facts) ---

def _facts(**concepts):
    return {"us-gaap": {tag: {"units": {"USD": pts}} for tag, pts in concepts.items()}}


def test_filing_index_url_uses_accession_prefix_as_cik():
    # The accession's first 10 digits are the archive CIK, so the URL is right even when the
    # ticker's mapped CIK differs (the XOM alias case).
    url = sec_client._filing_index_url("0000320193-25-000079")
    assert url == "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"
    assert sec_client._filing_index_url(None) is None
    assert sec_client._filing_index_url("not-an-accession") is None


def test_prov_carries_filing_metadata():
    p = {"val": 1, "end": "2024-12-31", "form": "10-K", "fy": 2024, "fp": "FY",
         "accn": "0000320193-25-000079"}
    prov = sec_client._prov(p, "OperatingIncomeLoss")
    assert prov["tag"] == "OperatingIncomeLoss"
    assert prov["form"] == "10-K" and prov["fy"] == 2024 and prov["fp"] == "FY"
    assert prov["url"].endswith("/000032019325000079/")
    assert sec_client._prov(None, "X") is None


def test_pick_flow_takes_latest_annual_with_provenance():
    facts = _facts(OperatingIncomeLoss=[
        {"start": "2023-01-01", "end": "2023-12-31", "val": 900, "form": "10-K",
         "fy": 2023, "fp": "FY", "accn": "0000320193-24-000001"},
        {"start": "2024-01-01", "end": "2024-12-31", "val": 1000, "form": "10-K",
         "fy": 2024, "fp": "FY", "accn": "0000320193-25-000079"},
    ])
    val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert val == 1000 and prov["fy"] == 2024


def test_pick_instant_takes_latest_balance_sheet_value():
    facts = _facts(CashAndCashEquivalentsAtCarryingValue=[
        {"end": "2023-12-31", "val": 400, "form": "10-K", "accn": "0000320193-24-000001"},
        {"end": "2024-12-31", "val": 500, "form": "10-K", "accn": "0000320193-25-000079"},
    ])
    val, prov = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True)
    assert val == 500 and prov["tag"] == "CashAndCashEquivalentsAtCarryingValue"


def test_pick_falls_back_to_next_tag_when_first_is_empty():
    facts = _facts(DepreciationAndAmortization=[
        {"start": "2024-01-01", "end": "2024-12-31", "val": 120, "form": "10-K",
         "fy": 2024, "fp": "FY", "accn": "0000320193-25-000079"},
    ])
    # The first two D&A tags have no data here; the third resolves.
    val, prov = sec_client._pick(facts, sec_client._DA_TAGS, instant=False)
    assert val == 120 and prov["tag"] == "DepreciationAndAmortization"


def test_pick_returns_none_when_no_tag_has_data():
    val, prov = sec_client._pick(_facts(), sec_client._OPINC_TAGS, instant=False)
    assert val is None and prov is None


# --- provenance completeness and the annual/quarterly basis -------------------------------
#
# A ratio layer divides one driver by another, so an untraceable denominator or a mismatched
# period is not cosmetic. These pin both.

def _pt(val, start=None, end="2025-12-31", fy=2025, fp="FY", accn="0000320193-25-000079"):
    p = {"val": val, "end": end, "fy": fy, "fp": fp, "accn": accn, "form": "10-K",
         "filed": end}
    if start:
        p["start"] = start
    return p


def test_a_flow_driver_says_it_is_annual():
    facts = _facts(OperatingIncomeLoss=[_pt(1000, start="2025-01-01")])
    _val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert prov["basis"] == "annual"


def test_a_flow_driver_that_falls_back_to_a_quarter_says_so():
    """The fallback is rare among large filers but silent, and pairing a quarterly operating
    income with an annual revenue understates a margin roughly fourfold."""
    facts = _facts(OperatingIncomeLoss=[
        _pt(250, start="2025-07-01", end="2025-09-30", fp="Q3")])
    val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert val == 250
    assert prov["basis"] == "quarterly", "a single quarter must not pass as a year"


def test_a_balance_sheet_driver_is_marked_instant():
    facts = _facts(CashAndCashEquivalentsAtCarryingValue=[_pt(500)])
    _val, prov = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True)
    assert prov["basis"] == "instant"


def test_pick_can_read_a_non_usd_unit():
    """Share counts are in `shares`, not USD -- provenance for them needs the unit passed."""
    facts = {"us-gaap": {"CommonStockSharesOutstanding": {"units": {"shares": [_pt(1_000)]}}}}
    val, prov = sec_client._pick(facts, sec_client._SHARE_TAGS, instant=True, unit="shares")
    assert val == 1_000 and prov["tag"] == "CommonStockSharesOutstanding"


def test_derived_provenance_names_its_inputs_instead_of_a_filing_line():
    prov = sec_client._derived_prov(("operatingIncome", "da"), "operating income + D&A")
    assert prov["derived"] == "operating income + D&A"
    assert prov["from"] == ["operatingIncome", "da"]
    assert "tag" not in prov, "a computed figure must not claim a filing line"
