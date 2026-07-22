"""The RAG retrieval layer: build embeddings for the doc corpus and SEC filing text, cache
them in rag.db, and answer a query by cosine similarity.

This is an OVERLAY on server/docs_index.py, not a replacement. docs_index stays as the
keyword fallback: when embeddings are unavailable (no key, or the API is down) or the cache
is empty, search() delegates to it so the copilot's search_docs tool degrades to keyword
matching rather than returning nothing. Same in-band-degrade contract as the rest of the app.

Two corpora, two build strategies:
  * Docs are tiny (~79 sections) and change only on a deploy, so build_docs() embeds the
    whole corpus up front at startup and reconciles on every run (idempotent by content_hash).
  * SEC filings are large and there are 524 tickers, so search_filings() caches a company's
    filing text RAW on first mention (no embedding cost), then at query time keyword-pre-filters
    to a handful of candidate chunks and embeds ONLY those. Embedding a 10-K whole exceeds a free
    embeddings tier's per-request token budget; embedding ~8 query-relevant chunks does not.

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


# Sentinel embedding for a chunk that is cached RAW -- fetched and stored, not yet embedded.
# Filing chunks start life this way; search_filings embeds a handful of them per query on demand.
_UNEMBEDDED = ""


def _cache_raw_filings(ticker: str, db_path=None) -> int:
    """Fetch, chunk, and cache a company's recent 10-K/10-Q text into rag.db as RAW rows (no
    embedding), if not already cached. Returns the number of raw chunks now stored for the ticker.

    This is the expensive-once step, and it costs no embedding tokens: the network fetch and
    HTML->text happen a single time per filing, keyed by accession so a new filing adds chunks
    without duplicating prior ones. Embedding is deferred to search_filings. Returns 0 (and logs)
    on any fetch failure, which leaves search_filings with nothing to rank rather than raising.
    """
    if not config.SEC_ENABLED:
        return 0
    t = ticker.upper()

    try:
        docs = sec_client.rag_filing_docs(t, config.SEC_RAG_FORMS)
    except Exception as exc:
        log.warning("rag: could not list filings for %s: %s", t, exc)
        docs = []

    with rag_store.get_rag_db(db_path) as conn:
        have = {r["accession"] for r in conn.execute(
            "SELECT DISTINCT accession FROM chunk WHERE kind='sec' AND ticker=?", (t,))}

    for doc in [d for d in docs if d["accession"] not in have]:
        try:
            text = sec_client.rag_filing_text(doc)
        except Exception as exc:
            log.warning("rag: could not fetch %s %s: %s", t, doc["accession"], exc)
            continue
        if not text:
            continue
        pieces = _paragraph_chunks(
            text, config.RAG_CHUNK_CHARS)[:config.SEC_RAG_MAX_CHUNKS_PER_TICKER]
        if not pieces:
            continue
        rows = []
        for i, body in enumerate(pieces):
            source = f"{t} {doc['form']} {doc['filed']} (part {i + 1})"
            rows.append((source, t, doc["accession"], _hash("sec", source, body), body,
                         _UNEMBEDDED, config.EMBEDDINGS_MODEL, _now()))
        with rag_store.get_rag_db(db_path) as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO chunk (kind, source, ticker, accession, content_hash, "
                "body, embedding, model, updated_at) VALUES ('sec', ?, ?, ?, ?, ?, ?, ?, ?)",
                rows)
        log.info("rag: cached %d raw chunk(s) of %s %s %s",
                 len(rows), t, doc["form"], doc["filed"])

    with rag_store.get_rag_db(db_path) as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM chunk WHERE kind='sec' AND ticker=?", (t,)).fetchone()["c"]


def _keyword_rank(query: str, rows: list, k: int) -> list:
    """The cheap pre-filter: rank cached chunks by keyword overlap with the query and return the
    top k, so only a handful ever get embedded. Reuses docs_index's tokenizer (stem + stopword
    drop) so filing text is scored the same way the keyword doc search scores docs. Length-
    normalised so a long chunk cannot win on raw term count alone. Falls back to the first k rows
    when the query shares no term with any chunk -- the semantic rank may still separate them."""
    q = set(docs_index._tokenize(query))
    if not q:
        return rows[:k]
    scored = []
    for r in rows:
        toks = docs_index._tokenize(r["body"])
        if not toks:
            continue
        overlap = sum(1 for tok in toks if tok in q)
        if overlap:
            scored.append((overlap / (len(toks) ** 0.5), r))
    if not scored:
        return rows[:k]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _s, r in scored[:k]]


def _valid_vector(row) -> list | None:
    """The row's embedding as a float list if it was embedded at the CURRENT model, else None.
    A raw sentinel and a vector from a superseded model both read as None, so both are re-embedded
    on demand -- the raw body never depends on the model, but a cosine comparison does."""
    if row["model"] != config.EMBEDDINGS_MODEL:
        return None
    try:
        vec = json.loads(row["embedding"])
    except (ValueError, TypeError):
        return None
    return vec if vec else None


def _sec_results(rows: list, top_k: int) -> list[dict]:
    out = []
    for r in rows[:top_k]:
        body = r["body"]
        if len(body) > config.DOCS_TOOL_MAX_CHARS:
            body = body[:config.DOCS_TOOL_MAX_CHARS].rstrip() + "\n... (section truncated)"
        out.append({"source": r["source"], "content": body})
    return out


def search_filings(ticker: str, query: str, top_k: int | None = None, db_path=None) -> list[dict]:
    """Answer a filing-text question for one company, embedding only the chunks the query needs.

    Pipeline: cache the ticker's filing text raw -> keyword pre-filter to RAG_SEC_PREFILTER_K
    candidates -> embed just those (and the query) -> cosine rank -> top_k. Newly embedded vectors
    are written back, so a later overlapping question reuses them and spends nothing. Degrades to
    the keyword ranking itself when embeddings are unavailable or the query cannot be embedded --
    the candidates are already narrowed to the one filing, so that is still a useful answer.
    Returns [{source, content}] with the filing citation, or [] when no filing text could be
    cached for the ticker.
    """
    top_k = top_k or config.RAG_TOP_K
    if not query.strip():
        return []

    _cache_raw_filings(ticker, db_path)
    t = ticker.upper()
    try:
        with rag_store.get_rag_db_readonly(db_path) as conn:
            rows = conn.execute(
                "SELECT content_hash, source, body, embedding, model FROM chunk "
                "WHERE kind='sec' AND ticker=?", (t,)).fetchall()
    except Exception:
        return []
    if not rows:
        return []

    candidates = _keyword_rank(query, rows, config.RAG_SEC_PREFILTER_K)
    if not embeddings.available():
        return _sec_results(candidates, top_k)

    # Embed only the candidates that lack a current-model vector, then persist them so the next
    # overlapping question reuses them for free.
    to_embed = [r for r in candidates if _valid_vector(r) is None]
    embedded: dict = {}
    if to_embed:
        vectors = embeddings.embed_texts([r["body"] for r in to_embed], input_type="document",
                                         retry_429=True)
        if vectors is None:
            return _sec_results(candidates, top_k)   # embed failed -> keyword ranking stands
        now = _now()
        with rag_store.get_rag_db(db_path) as conn:
            conn.executemany(
                "UPDATE chunk SET embedding=?, model=?, updated_at=? WHERE content_hash=?",
                [(json.dumps(v), config.EMBEDDINGS_MODEL, now, r["content_hash"])
                 for r, v in zip(to_embed, vectors)])
        embedded = {r["content_hash"]: v for r, v in zip(to_embed, vectors)}

    qv = embeddings.embed_query(query)
    if qv is None:
        return _sec_results(candidates, top_k)

    scored = []
    for r in candidates:
        vec = embedded.get(r["content_hash"]) or _valid_vector(r)
        if vec is None:
            continue
        score = embeddings.cosine(qv, vec)
        if score >= config.RAG_MIN_SCORE:
            scored.append((score, r))
    if not scored:
        # Nothing cleared the doc-tuned floor. The keyword pre-filter already isolated the most
        # on-topic passages of this one filing, so return those rather than nothing.
        return _sec_results(candidates, top_k)
    scored.sort(key=lambda x: x[0], reverse=True)
    return _sec_results([r for _s, r in scored], top_k)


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
