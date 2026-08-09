"""Tests for server/rag_index.py -- the RAG build + retrieval layer.

Offline: embeddings are monkeypatched to a deterministic marker-counting stub, so cosine
ranking is fully predictable without a network call. rag.db is a temp file per test.
"""

import pytest

from server import config, docs_index, embeddings, rag_index, rag_store

# A query/text embeds to counts of these marker words, so similarity is controllable: a doc
# sharing a query's marker cosine-matches it, a doc with a different marker is orthogonal.
_MARKERS = ["alpha", "beta", "gamma", "delta"]


def _vec(text: str):
    return [float(text.lower().count(m)) for m in _MARKERS]


@pytest.fixture
def db_path(tmp_path):
    p = tmp_path / "rag.db"
    rag_store.init_rag_db(p)
    return p


@pytest.fixture
def fake_embeddings(monkeypatch):
    monkeypatch.setattr(embeddings, "available", lambda: True)
    # **kw absorbs input_type, which rag_index passes as "document" when indexing.
    monkeypatch.setattr(embeddings, "embed_texts", lambda texts, **kw: [_vec(t) for t in texts])
    monkeypatch.setattr(embeddings, "embed_query", lambda t: _vec(t))


@pytest.fixture
def fake_corpus(monkeypatch):
    # Two clearly-separated doc sections, no .txt, via a controlled _load. _txt_chunks is
    # neutralised so the real docs/ferc-api-reference.txt does not leak into the count.
    monkeypatch.setattr(docs_index, "_load", lambda: [
        {"file": "A.md", "heading": "Alpha section", "body": "this is about alpha alpha"},
        {"file": "B.md", "heading": "Beta section", "body": "this is about beta"},
    ])
    monkeypatch.setattr(rag_index, "_txt_chunks", list)


# --- chunking -------------------------------------------------------------------------------

def test_doc_chunks_includes_md_and_windowed_txt(monkeypatch, tmp_path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "a.md").write_text("## First\nbody one\n\n## Second\nbody two", encoding="utf-8")
    (docs_dir / "ref.txt").write_text("flat reference text with no headings", encoding="utf-8")
    monkeypatch.setattr(docs_index, "DOCS_DIR", docs_dir)
    docs_index.reset()

    chunks = rag_index._doc_chunks()
    sources = [c["source"] for c in chunks]
    assert "a.md#First" in sources
    assert "a.md#Second" in sources
    # The .txt is windowed with a #part N citation, not dropped.
    assert any(s.startswith("ref.txt#part ") for s in sources)


def test_txt_is_split_into_multiple_parts_when_long(monkeypatch, tmp_path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    para = "sentence. " * 60  # ~600 chars
    (docs_dir / "big.txt").write_text("\n\n".join([para, para, para]), encoding="utf-8")
    monkeypatch.setattr(docs_index, "DOCS_DIR", docs_dir)
    monkeypatch.setattr(config, "RAG_CHUNK_CHARS", 500)
    parts = rag_index._txt_chunks()
    assert len(parts) >= 2


# --- retrieval ------------------------------------------------------------------------------

def test_search_falls_back_to_keyword_when_unavailable(monkeypatch):
    monkeypatch.setattr(embeddings, "available", lambda: False)
    sentinel = [{"source": "X.md#y", "content": "kw"}]
    monkeypatch.setattr(docs_index, "search", lambda *a, **k: sentinel)
    assert rag_index.search("anything", kind="doc") is sentinel


def test_sec_search_returns_nothing_without_embeddings(monkeypatch):
    monkeypatch.setattr(embeddings, "available", lambda: False)
    assert rag_index.search("anything", kind="sec", ticker="NVDA") == []


def test_build_then_search_ranks_by_cosine(db_path, fake_embeddings, fake_corpus):
    embedded = rag_index.build_docs(db_path)
    assert embedded == 2
    results = rag_index.search("alpha", kind="doc", db_path=db_path)
    assert results, "the alpha query should retrieve the alpha section"
    assert results[0]["source"] == "A.md#Alpha section"
    # Citation preserved for the reader to check against.
    assert "content" in results[0]


def test_search_respects_min_score(db_path, fake_embeddings, fake_corpus, monkeypatch):
    rag_index.build_docs(db_path)
    # A query whose marker appears in no section is orthogonal to every vector (cosine 0),
    # which is below RAG_MIN_SCORE, so nothing is returned rather than the least-irrelevant.
    monkeypatch.setattr(config, "RAG_MIN_SCORE", 0.5)
    assert rag_index.search("gamma", kind="doc", db_path=db_path) == []


def test_build_docs_is_idempotent(db_path, fake_embeddings, fake_corpus):
    assert rag_index.build_docs(db_path) == 2
    # Nothing changed, so a second build embeds nothing.
    assert rag_index.build_docs(db_path) == 0


def test_build_docs_reconciles_removed_sections(db_path, fake_embeddings, monkeypatch):
    monkeypatch.setattr(docs_index, "_load", lambda: [
        {"file": "A.md", "heading": "One", "body": "alpha"},
        {"file": "A.md", "heading": "Two", "body": "beta"},
    ])
    monkeypatch.setattr(rag_index, "_txt_chunks", list)  # no .txt for this test
    rag_index.build_docs(db_path)
    # Now section Two is gone from the corpus.
    monkeypatch.setattr(docs_index, "_load", lambda: [
        {"file": "A.md", "heading": "One", "body": "alpha"},
    ])
    rag_index.build_docs(db_path)
    with rag_store.get_rag_db_readonly(db_path) as conn:
        sources = {r["source"] for r in conn.execute("SELECT source FROM chunk")}
    assert sources == {"A.md#One"}


def test_stale_model_rows_are_re_embedded(db_path, fake_embeddings, monkeypatch):
    monkeypatch.setattr(docs_index, "_load", lambda: [
        {"file": "A.md", "heading": "One", "body": "alpha"}])
    monkeypatch.setattr(rag_index, "_txt_chunks", list)
    monkeypatch.setattr(config, "EMBEDDINGS_MODEL", "old-model")
    rag_index.build_docs(db_path)
    # Switch the model: the cached row is now in a different vector space and must be redone.
    monkeypatch.setattr(config, "EMBEDDINGS_MODEL", "new-model")
    assert rag_index.build_docs(db_path) == 1
    with rag_store.get_rag_db_readonly(db_path) as conn:
        rows = conn.execute("SELECT model FROM chunk").fetchall()
    assert [r["model"] for r in rows] == ["new-model"]


def test_build_docs_noop_without_embeddings(db_path, monkeypatch):
    monkeypatch.setattr(embeddings, "available", lambda: False)
    assert rag_index.build_docs(db_path) == 0


# --- query-time SEC filing injection --------------------------------------------------------

def _fake_filing(monkeypatch, text, accession="0001-24-000001", form="10-K",
                 filed="2025-02-21"):
    """Point sec_client at one canned filing whose primary document is `text`."""
    from server import sec_client
    monkeypatch.setattr(config, "SEC_ENABLED", True)
    monkeypatch.setattr(sec_client, "available", lambda: True)
    monkeypatch.setattr(sec_client, "rag_filing_docs", lambda t, forms: [
        {"accession": accession, "form": form, "filed": filed, "cik": "320193", "doc": "x.htm"}])
    monkeypatch.setattr(sec_client, "rag_filing_text", lambda doc: text)


def test_search_filings_caches_raw_then_ranks(db_path, fake_embeddings, monkeypatch):
    _fake_filing(monkeypatch, "alpha alpha demand\n\nbeta risk factors")
    results = rag_index.search_filings("NVDA", "alpha", db_path=db_path)
    assert results
    assert results[0]["source"].startswith("NVDA 10-K 2025-02-21")
    assert "content" in results[0]


def test_search_filings_is_scoped_by_ticker(db_path, fake_embeddings, monkeypatch):
    from server import sec_client
    monkeypatch.setattr(config, "SEC_ENABLED", True)
    monkeypatch.setattr(sec_client, "available", lambda: True)
    monkeypatch.setattr(sec_client, "rag_filing_docs", lambda t, forms: [
        {"accession": f"{t}-1", "form": "10-K", "filed": "2025-01-01", "cik": "1",
         "doc": "x.htm"}])
    monkeypatch.setattr(sec_client, "rag_filing_text", lambda doc: "alpha content here")
    rag_index.search_filings("AAA", "alpha", db_path=db_path)
    results = rag_index.search_filings("BBB", "alpha", db_path=db_path)
    # A query about BBB must never surface AAA's chunks, and vice versa.
    assert results and all("BBB" in r["source"] for r in results)
    aaa = rag_index.search_filings("AAA", "alpha", db_path=db_path)
    assert aaa and all("AAA" in r["source"] for r in aaa)


def test_search_filings_embeds_only_prefiltered_candidates(db_path, fake_embeddings, monkeypatch):
    # Ten distinct paragraphs; only two mention the query term. However large the filing, the
    # pre-filter must cap how many chunks are embedded in a single query -- the cost guarantee.
    paras = [f"alpha topic {i}" if i < 2 else f"unrelated gamma matter {i}" for i in range(10)]
    _fake_filing(monkeypatch, "\n\n".join(paras))
    monkeypatch.setattr(config, "RAG_CHUNK_CHARS", 20)      # one paragraph per chunk
    monkeypatch.setattr(config, "RAG_SEC_PREFILTER_K", 3)

    embedded = []
    monkeypatch.setattr(embeddings, "embed_texts",
                        lambda texts, **kw: embedded.append(len(texts)) or [_vec(t) for t in texts])
    rag_index.search_filings("NVDA", "alpha", db_path=db_path)
    assert embedded and all(c <= 3 for c in embedded), embedded


def test_search_filings_reuses_persisted_vectors(db_path, fake_embeddings, monkeypatch):
    _fake_filing(monkeypatch, "alpha alpha demand\n\nbeta risk factors")
    calls = []
    monkeypatch.setattr(embeddings, "embed_texts",
                        lambda texts, **kw: calls.append(len(texts)) or [_vec(t) for t in texts])
    rag_index.search_filings("NVDA", "alpha", db_path=db_path)
    first = sum(calls)
    calls.clear()
    # The same query again: the candidate chunks already carry current-model vectors, so the
    # write-back means nothing is re-embedded -- overlapping questions spend nothing.
    rag_index.search_filings("NVDA", "alpha", db_path=db_path)
    assert first > 0 and sum(calls) == 0


def test_search_filings_degrades_to_keyword_without_embeddings(db_path, monkeypatch):
    monkeypatch.setattr(embeddings, "available", lambda: False)
    _fake_filing(monkeypatch, "alpha alpha demand\n\nbeta unrelated risk")
    results = rag_index.search_filings("NVDA", "alpha", db_path=db_path)
    # No embeddings key, but the filing text is still fetched, cached, and keyword-ranked.
    assert results and "alpha" in results[0]["content"]


def test_search_filings_empty_when_no_filing_text(db_path, fake_embeddings, monkeypatch):
    from server import sec_client
    monkeypatch.setattr(config, "SEC_ENABLED", True)
    monkeypatch.setattr(sec_client, "available", lambda: True)
    monkeypatch.setattr(sec_client, "rag_filing_docs", lambda t, forms: [])
    assert rag_index.search_filings("NVDA", "alpha", db_path=db_path) == []
