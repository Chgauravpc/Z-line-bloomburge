"""Text embeddings for the copilot's RAG layer, isolated here the way server/llm.py isolates
chat-completions -- callers never touch the embeddings HTTP API directly.

Why a separate module from llm.py rather than a second function inside it: llm._post is
hardcoded to OpenRouter's chat-completions URL and parses a `choices[0].message` response
shape. Embeddings go to a DIFFERENT provider (OpenAI -- OpenRouter has no first-class
embeddings endpoint) and return a `data[i].embedding` shape. Bending _post to do both would
give one function two URLs, two response parsers and two error contracts. This module instead
copies the *house pattern* llm.py established -- a module-level requests.Session, the key read
at CALL time (never at import), and every failure swallowed to None so a missing key degrades
retrieval to keyword search instead of 500-ing a question.

Defensive contract, matching llm.py: embed_texts / embed_query return None on any failure
(no key, network error, non-200, malformed body). rag_index treats None as "embeddings
unavailable" and falls back to docs_index. Nothing here raises.
"""

from __future__ import annotations

import logging
import math
import os
import time

import requests

from server import config

log = logging.getLogger("zlcg.embeddings")

_session = requests.Session()


class EmbeddingsRateLimitError(Exception):
    """Raised on HTTP 429. Voyage's free tier without a payment method is throttled to 3
    RPM / 10K TPM, so a full corpus build trips this routinely. embed_texts retries it with
    backoff ONLY on the indexing path (retry_429=True); the live query path fails fast to the
    keyword fallback rather than making a user wait out a 25s sleep."""


def key() -> str:
    """Read at call time, EMBEDDINGS_API_KEY first, then OPENAI_API_KEY. Mirrors
    llm.api_key(): reading here rather than at import keeps a future per-user key a
    one-function change and keeps import-time free of environment coupling."""
    return (os.environ.get("EMBEDDINGS_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or "").strip()


def available() -> bool:
    """True when embeddings can actually run. rag_index checks this to decide between
    semantic search and the keyword fallback."""
    return bool(config.EMBEDDINGS_ENABLED and key())


def _headers() -> dict:
    return {"Authorization": f"Bearer {key()}", "Content-Type": "application/json"}


def _embed_batch(texts: list[str], input_type: str | None = None) -> list[list[float]] | None:
    """One POST for up to EMBEDDINGS_BATCH inputs. None on any failure.

    The API returns objects carrying their own `index`; we sort by it rather than trusting
    response order, because a caller matching vectors back to inputs positionally would
    corrupt the whole corpus if the provider ever reordered.

    input_type ("query" | "document") is Voyage's asymmetric-retrieval hint and is sent only
    when config.EMBEDDINGS_INPUT_TYPE is on -- an OpenAI-style endpoint 400s on the unknown
    field, so it stays off for those providers.
    """
    payload = {"model": config.EMBEDDINGS_MODEL, "input": texts}
    if input_type and config.EMBEDDINGS_INPUT_TYPE:
        payload["input_type"] = input_type
    try:
        resp = _session.post(config.EMBEDDINGS_API_URL, headers=_headers(), json=payload,
                             timeout=config.LLM_TIMEOUT_SEC)
    except Exception as exc:
        log.warning("embeddings request failed (%s)", type(exc).__name__)
        return None
    if resp.status_code == 429:
        # Distinct from other failures: recoverable by waiting. embed_texts decides whether to
        # wait (indexing) or give up to the keyword fallback (a live query).
        raise EmbeddingsRateLimitError(resp.text[:200])
    if resp.status_code != 200:
        if resp.status_code == 401:
            log.error("embeddings API rejected the key (401) -- is EMBEDDINGS_API_KEY valid?")
        else:
            log.warning("embeddings %s: %s", resp.status_code, resp.text[:300])
        return None
    try:
        data = resp.json()["data"]
    except (ValueError, KeyError, TypeError):
        log.warning("embeddings returned an unexpected body")
        return None
    try:
        ordered = sorted(data, key=lambda d: d["index"])
        return [d["embedding"] for d in ordered]
    except (KeyError, TypeError):
        log.warning("embeddings body missing index/embedding fields")
        return None


def embed_texts(texts: list[str], *, input_type: str | None = None,
                retry_429: bool = False) -> list[list[float]] | None:
    """Embed a list of texts, batched. Returns one vector per input in input order, or None
    if any batch fails -- a partial corpus is worse than a clean fallback, because a caller
    cannot tell which rows are missing.

    input_type is "document" when indexing the corpus and "query" when embedding a search
    (see embed_query). It only reaches the wire on a provider that supports it.

    retry_429: on the indexing path, wait out a 429 (free-tier throttle) and retry, up to
    config.EMBEDDINGS_RATELIMIT_MAX_RETRIES times. Off by default so a live query drops to the
    keyword fallback immediately rather than blocking the user on a sleep."""
    if not texts:
        return []
    if not available():
        return None
    out: list[list[float]] = []
    for i in range(0, len(texts), config.EMBEDDINGS_BATCH):
        chunk = texts[i:i + config.EMBEDDINGS_BATCH]
        for attempt in range(config.EMBEDDINGS_RATELIMIT_MAX_RETRIES + 1):
            try:
                batch = _embed_batch(chunk, input_type=input_type)
                break
            except EmbeddingsRateLimitError:
                if not retry_429 or attempt == config.EMBEDDINGS_RATELIMIT_MAX_RETRIES:
                    log.warning("embeddings rate-limited (429) -- giving up this call")
                    return None
                log.info("embeddings 429 -- waiting %ds then retrying (attempt %d)",
                         config.EMBEDDINGS_RATELIMIT_SLEEP_SEC, attempt + 1)
                time.sleep(config.EMBEDDINGS_RATELIMIT_SLEEP_SEC)
        if batch is None:
            return None
        out.extend(batch)
    return out


def embed_query(text: str) -> list[float] | None:
    """Embed a single query string. None on failure. Tagged input_type='query' so an
    asymmetric model (Voyage) embeds it in the space it uses for questions, not documents."""
    result = embed_texts([text], input_type="query")
    if not result:
        return None
    return result[0]


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity in pure Python -- no numpy, keeping requirements.txt at 8 entries.
    A 1536-float dot product over a few hundred cached vectors is sub-millisecond, so a
    linear-algebra dependency would buy nothing here.

    Returns 0.0 for a zero-magnitude vector rather than dividing by zero; an all-zero
    embedding never ranks, which is the correct behaviour for a degenerate row."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
