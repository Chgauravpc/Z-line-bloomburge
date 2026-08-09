import hashlib
import json
import logging
from datetime import datetime, timezone

from server import config, docs_index, embeddings, rag_store, sec_client

log = logging.getLogger("zlcg.rag")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(kind: str, source: str, body: str) -> str:
    return hashlib.sha256(f"{kind}|{source}|{body}".encode("utf-8")).hexdigest()


# --- Doc corpus -----------------------------------------------------------------------------

def _txt_chunks() -> list[dict]:
    out: list[dict] = []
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
    out = []
    for s in docs_index._load():
        source = f"{s['file']}#{s['heading']}"
        body = s["body"]
        out.append({"source": source, "body": body,
                    "content_hash": _hash("doc", source, body)})
    out.extend(_txt_chunks())
    return out


def build_docs(db_path=None) -> int:
    if not embeddings.available():
        return 0

    desired = _doc_chunks()
    desired_hashes = {c["content_hash"] for c in desired}
    model = config.EMBEDDINGS_MODEL

    with rag_store.get_rag_db(db_path) as conn:
        cached = {r["content_hash"] for r in conn.execute(
            "SELECT content_hash FROM chunk WHERE kind='doc' AND model=?", (model,))}

    missing = [c for c in desired if c["content_hash"] not in cached]
    vectors = None
    if missing:
        vectors = embeddings.embed_texts([c["body"] for c in missing], input_type="document",
                                         retry_429=True)
        if vectors is None:
            log.warning("doc embedding failed -- keeping the existing cache")
            return 0

    with rag_store.get_rag_db(db_path) as conn:
        placeholders = ",".join("?" * len(desired_hashes)) or "NULL"
        conn.execute(
            f"DELETE FROM chunk WHERE kind='doc' AND (model != ? OR content_hash NOT IN "
            f"({placeholders}))",
            (model, *desired_hashes))
        if missing:
            # vectors is only left None when missing is empty; the embed failure path above
            # returns rather than falling through. So reaching here with work to do means the
            # vectors exist, and zip() will not silently truncate to nothing.
            assert vectors is not None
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
    chunks: list[str] = []
    buf = ""
    for para in (p.strip() for p in text.split("\n\n") if p.strip()):
        while len(para) > target:
            head, para = para[:target], para[target:]
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(head)
        if not buf:
            buf = para
        elif len(buf) + 2 + len(para) <= target:
            buf += "\n\n" + para
        else:
            chunks.append(buf)
            buf = para
    if buf:
        chunks.append(buf)
    return chunks


_UNEMBEDDED = ""


def _cache_raw_filings(ticker: str, db_path=None) -> int:
    if not sec_client.available():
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

    to_embed = [r for r in candidates if _valid_vector(r) is None]
    embedded: dict = {}
    if to_embed:
        vectors = embeddings.embed_texts([r["body"] for r in to_embed], input_type="document",
                                         retry_429=True)
        if vectors is None:
            return _sec_results(candidates, top_k)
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
        return _sec_results(candidates, top_k)
    scored.sort(key=lambda x: x[0], reverse=True)
    return _sec_results([r for _s, r in scored], top_k)


# --- Retrieval ------------------------------------------------------------------------------

def _keyword_fallback(query: str, kind: str, top_k: int) -> list[dict]:
    if kind == "doc":
        return docs_index.search(query, limit=top_k, max_chars=config.DOCS_TOOL_MAX_CHARS)
    return []


def search(query: str, kind: str = "doc", ticker: str | None = None,
           top_k: int | None = None, db_path=None) -> list[dict]:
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
