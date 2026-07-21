"""The RAG retrieval layer: build embeddings for the doc corpus and SEC filing text, cache
them in rag.db, and answer a query by cosine similarity.

This is an OVERLAY on server/docs_index.py, not a replacement. docs_index stays as the
keyword fallback: when embeddings are unavailable (no key, or the API is down) or the cache
is empty, search() delegates to it so the copilot's search_docs tool degrades to keyword
matching rather than returning nothing. Same in-band-degrade contract as the rest of the app.

Two corpora, two build strategies:
  * Docs are tiny (~79 sections) and change only on a deploy, so build_docs() embeds the
    whole corpus up front at startup and reconciles on every run (idempotent by content_hash).
  * SEC filings are large and there are 524 tickers, so ensure_ticker_filings() embeds a
    company's filings LAZILY -- the first time a filing question names it -- and caches them.

Retrieval preserves the citation contract docs_index established: every result carries a
`source` a reader can check the answer against. See docs_index.py's module docstring.
"""

import hashlib
import json
import logging
from datetime import datetime, timezone

from server import config, docs_index, embeddings, rag_store, sec_client

log = logging.getLogger("zlcg.rag")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(kind: str, source: str, body: str) -> str:
    """Content identity. Excludes the model deliberately: the same text is the same chunk
    regardless of which model embedded it, so a model change is handled separately (by the
    `model` column) rather than by minting a new hash and orphaning the old row."""
    return hashlib.sha256(f"{kind}|{source}|{body}".encode("utf-8")).hexdigest()


# --- Doc corpus -----------------------------------------------------------------------------

def _txt_chunks() -> list[dict]:
    """Flat docs/*.txt (the FERC API reference) windowed into chunks. docs_index skips these
    because they have no ## headings; here they are chunked like a filing so semantic search
    can reach them, which is the whole point of widening the corpus past the .md docs."""
    out = []
    if not docs_index.DOCS_DIR.is_dir():
        return out
    for path in sorted(docs_index.DOCS_DIR.glob("*.txt")):
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            log.warning("could not read %s", path.name, exc_info=True)
            continue
        pieces = _paragraph_chunks(text, config.RAG_CHUNK_CHARS)
        for i, body in enumerate(pieces):
            source = f"{path.name}#part {i + 1}"
            out.append({"source": source, "body": body,
                        "content_hash": _hash("doc", source, body)})
    return out


def _doc_chunks() -> list[dict]:
    """The current doc corpus as {source, body, content_hash}: docs_index's .md sections
    (reusing its parser so the keyword and semantic paths agree on what a section is), plus
    the flat .txt references windowed by _txt_chunks."""
    out = []
    for s in docs_index._load():
        source = f"{s['file']}#{s['heading']}"
        body = s["body"]
        out.append({"source": source, "body": body,
                    "content_hash": _hash("doc", source, body)})
    out.extend(_txt_chunks())
    return out


def build_docs(db_path=None) -> int:
    """Embed the doc corpus into rag.db, embedding only sections not already cached at the
    current model. Reconciles: sections that were edited or removed, and rows from a previous
    embedding model, are deleted so a search never scores against a stale or wrong-space
    vector. Returns the number of sections newly embedded (0 if embeddings are unavailable,
    which simply leaves search() on the keyword fallback).

    Idempotent: a restart with an unchanged corpus and model embeds nothing.
    """
    if not embeddings.available():
        return 0

    desired = _doc_chunks()
    desired_hashes = {c["content_hash"] for c in desired}
    model = config.EMBEDDINGS_MODEL

    # Read what is already cached and valid (current model), then embed only the gap. Reading
    # before the network call keeps the write transaction short.
    with rag_store.get_rag_db(db_path) as conn:
        cached = {r["content_hash"] for r in conn.execute(
            "SELECT content_hash FROM chunk WHERE kind='doc' AND model=?", (model,))}

    missing = [c for c in desired if c["content_hash"] not in cached]
    vectors = None
    if missing:
        vectors = embeddings.embed_texts([c["body"] for c in missing], input_type="document",
                                         retry_429=True)
        if vectors is None:
            # Embedding failed -- leave the existing cache untouched (do not delete), so a
            # transient outage degrades to whatever was already indexed rather than wiping it.
            log.warning("doc embedding failed -- keeping the existing cache")
            return 0

    with rag_store.get_rag_db(db_path) as conn:
        # Drop stale-model rows and sections no longer present (edited or removed). A
        # stale-model row shares its hash with the desired chunk, so this also clears the way
        # for the re-embedded row to insert without colliding on the UNIQUE(content_hash).
        placeholders = ",".join("?" * len(desired_hashes)) or "NULL"
        conn.execute(
            f"DELETE FROM chunk WHERE kind='doc' AND (model != ? OR content_hash NOT IN "
            f"({placeholders}))",
            (model, *desired_hashes))
        if missing:
            conn.executemany(
                "INSERT OR IGNORE INTO chunk (kind, source, ticker, accession, content_hash, "
                "body, embedding, model, updated_at) VALUES ('doc', ?, NULL, NULL, ?, ?, ?, "
                "?, ?)",
                [(c["source"], c["content_hash"], c["body"], json.dumps(v), model, _now())
                 for c, v in zip(missing, vectors)])

    if missing:
        log.info("rag: embedded %d new doc section(s)", len(missing))
    return len(missing)


# --- SEC filing corpus (lazy, per ticker) ---------------------------------------------------

def _paragraph_chunks(text: str, target: int) -> list[str]:
    """Split filing text into ~target-char windows on paragraph boundaries. Paragraphs keep a
    disclosure item intact where possible; oversized paragraphs are hard-split so one runaway
    block cannot produce a chunk that dwarfs the context budget."""
    chunks: list[str] = []
    buf = ""
    for para in (p.strip() for p in text.split("\n\n") if p.strip()):
        while len(para) > target:
            head, para = para[:target], para[target:]
            if buf:
                chunks.append(buf); buf = ""
            chunks.append(head)
        if not buf:
            buf = para
        elif len(buf) + 2 + len(para) <= target:
            buf += "\n\n" + para
        else:
            chunks.append(buf); buf = para
    if buf:
        chunks.append(buf)
    return chunks


def ensure_ticker_filings(ticker: str, db_path=None) -> int:
    """Embed a company's recent 10-K/10-Q text into rag.db if not already cached, and return
    the number of chunks now available for it. Lazy by design: called the first time a filing
    question names a ticker, so cost tracks demand instead of pre-embedding 524 names.

    Keyed by accession number, so a new filing adds chunks without duplicating prior ones and
    older filings' chunks remain searchable. Returns 0 (and logs) on any fetch/embed failure,
    which leaves search(kind='sec') to return nothing rather than raise.
    """
    if not (embeddings.available() and config.SEC_ENABLED):
        return 0
    t = ticker.upper()
    model = config.EMBEDDINGS_MODEL

    try:
        accessions = sec_client.rag_filing_docs(t, config.SEC_RAG_FORMS)
    except Exception as exc:
        log.warning("rag: could not list filings for %s: %s", t, exc)
        accessions = []

    with rag_store.get_rag_db(db_path) as conn:
        have = {r["accession"] for r in conn.execute(
            "SELECT DISTINCT accession FROM chunk WHERE kind='sec' AND ticker=? AND model=?",
            (t, model))}

    new_docs = [d for d in accessions if d["accession"] not in have]
    for doc in new_docs:
        try:
            text = sec_client.rag_filing_text(doc)
        except Exception as exc:
            log.warning("rag: could not fetch %s %s: %s", t, doc["accession"], exc)
            continue
        if not text:
            continue
        pieces = _paragraph_chunks(text, config.RAG_CHUNK_CHARS)[:config.SEC_RAG_MAX_CHUNKS_PER_TICKER]
        if not pieces:
            continue
        rows = []
        for i, body in enumerate(pieces):
            source = f"{t} {doc['form']} {doc['filed']} (part {i + 1})"
            rows.append({"source": source, "body": body,
                         "content_hash": _hash("sec", source, body)})
        vectors = embeddings.embed_texts([r["body"] for r in rows], input_type="document",
                                         retry_429=True)
        if vectors is None:
            log.warning("rag: embedding failed for %s %s", t, doc["accession"])
            continue
        with rag_store.get_rag_db(db_path) as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO chunk (kind, source, ticker, accession, content_hash, "
                "body, embedding, model, updated_at) VALUES ('sec', ?, ?, ?, ?, ?, ?, ?, ?)",
                [(r["source"], t, doc["accession"], r["content_hash"], r["body"],
                  json.dumps(v), model, _now())
                 for r, v in zip(rows, vectors)])
        log.info("rag: embedded %d chunk(s) of %s %s %s",
                 len(rows), t, doc["form"], doc["filed"])

    with rag_store.get_rag_db(db_path) as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM chunk WHERE kind='sec' AND ticker=? AND model=?",
            (t, model)).fetchone()["c"]


# --- Retrieval ------------------------------------------------------------------------------

def _keyword_fallback(query: str, kind: str, top_k: int) -> list[dict]:
    # Only docs have a keyword index; a SEC query with no embeddings simply has nothing.
    if kind == "doc":
        return docs_index.search(query, limit=top_k, max_chars=config.DOCS_TOOL_MAX_CHARS)
    return []


def search(query: str, kind: str = "doc", ticker: str | None = None,
           top_k: int | None = None, db_path=None) -> list[dict]:
    """Return the best-matching chunks as [{source, content}], ranked by cosine similarity to
    the query embedding, filtered to those above config.RAG_MIN_SCORE. Falls back to
    docs_index keyword search when embeddings are unavailable or the query cannot be embedded.
    """
    top_k = top_k or config.RAG_TOP_K
    if not query.strip():
        return []
    if not embeddings.available():
        return _keyword_fallback(query, kind, top_k)

    qv = embeddings.embed_query(query)
    if qv is None:
        return _keyword_fallback(query, kind, top_k)

    model = config.EMBEDDINGS_MODEL
    sql = "SELECT source, body, embedding FROM chunk WHERE kind=? AND model=?"
    params: list = [kind, model]
    if ticker is not None:
        sql += " AND ticker=?"
        params.append(ticker.upper())

    try:
        with rag_store.get_rag_db_readonly(db_path) as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception:
        # rag.db not created yet (embeddings only just became available). For docs, keyword
        # search still answers; for sec, nothing.
        return _keyword_fallback(query, kind, top_k)

    if not rows:
        return _keyword_fallback(query, kind, top_k)

    scored = []
    for r in rows:
        try:
            vec = json.loads(r["embedding"])
        except (ValueError, TypeError):
            continue
        score = embeddings.cosine(qv, vec)
        if score >= config.RAG_MIN_SCORE:
            scored.append((score, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    results = []
    for _score, r in scored[:top_k]:
        body = r["body"]
        if len(body) > config.DOCS_TOOL_MAX_CHARS:
            body = body[:config.DOCS_TOOL_MAX_CHARS].rstrip() + "\n... (section truncated)"
        results.append({"source": r["source"], "content": body})
    return results
