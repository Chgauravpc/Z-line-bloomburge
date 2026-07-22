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
