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
    pass


def key() -> str:
    return (os.environ.get("EMBEDDINGS_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or "").strip()


def available() -> bool:
    return bool(config.EMBEDDINGS_ENABLED and key())


def _headers() -> dict:
    return {"Authorization": f"Bearer {key()}", "Content-Type": "application/json"}


def _embed_batch(texts: list[str], input_type: str | None = None) -> list[list[float]] | None:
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
    result = embed_texts([text], input_type="query")
    if not result:
        return None
    return result[0]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
