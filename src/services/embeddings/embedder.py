"""Sentence-transformer embedding service with optional Redis caching.

Uses a singleton model instance to avoid reloading weights on every call.
Model is configurable via the EMBEDDING_MODEL environment variable.

Default: paraphrase-multilingual-MiniLM-L12-v2
  - 384 dimensions (same as English-only model — no Milvus schema change needed)
  - Supports 50+ languages including Arabic and English
  - Good balance of speed and quality for multilingual content

Caching
-------
When ``EMBED_CACHE_ENABLED=true`` (default), each text's embedding is keyed in
Redis under ``emb:<sha256(model_name + ":" + text)>``. On re-ingestion of an
unchanged corpus the embedding step becomes a Redis MGET — typical batch
latency drops from ~50–200 ms per chunk on CPU to ~1 ms.

The model name is part of the key, so changing ``EMBEDDING_MODEL`` does NOT
serve stale vectors — old keys remain in Redis until TTL expiry but never
collide. TTL defaults to 30 days (configurable via ``EMBED_CACHE_TTL_SEC``);
set to 0 for no expiry.
"""

import hashlib
import json
import logging
import os
from typing import List, Optional

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")
EMBEDDING_DIM = 384

CACHE_ENABLED = os.getenv("EMBED_CACHE_ENABLED", "true").lower() == "true"
CACHE_TTL_SEC = int(os.getenv("EMBED_CACHE_TTL_SEC", str(30 * 24 * 3600)))  # 30 days
REDIS_URL     = os.getenv("REDIS_URL", "redis://redis:6379/0")

_model = None
_redis = None
_redis_probed = False


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer  # lazy — not available in dev image
        logger.info("Loading embedding model '%s'...", EMBEDDING_MODEL)
        _model = SentenceTransformer(EMBEDDING_MODEL)
        logger.info("Embedding model loaded.")
    return _model


def _get_redis():
    """Lazy Redis connection. Returns None if cache is disabled or Redis is down,
    so callers transparently fall through to model.encode()."""
    global _redis, _redis_probed
    if not CACHE_ENABLED:
        return None
    if _redis is not None or _redis_probed:
        return _redis
    _redis_probed = True
    try:
        import redis
        client = redis.Redis.from_url(REDIS_URL, socket_timeout=2, socket_connect_timeout=2)
        client.ping()
        _redis = client
        logger.info("Embedding cache connected (TTL=%ss).", CACHE_TTL_SEC)
        return _redis
    except Exception as exc:
        logger.warning("Embedding cache unreachable (%s) — proceeding without cache.", exc)
        return None


def _cache_key(text: str) -> str:
    payload = f"{EMBEDDING_MODEL}:{text}".encode("utf-8")
    return f"emb:{hashlib.sha256(payload).hexdigest()}"


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Return embedding vectors for the given texts, using Redis cache when available."""
    if not texts:
        return []

    redis_client = _get_redis()
    if redis_client is None:
        return get_model().encode(texts, show_progress_bar=False, batch_size=32).tolist()

    # Imported here so that consumers mocking embed_texts in tests don't need
    # the prometheus dependency loaded.
    from src.observability.metrics import EMBEDDING_CACHE

    keys = [_cache_key(t) for t in texts]
    try:
        cached_raw = redis_client.mget(keys)
    except Exception as exc:
        logger.warning("Embedding cache MGET failed (%s) — bypassing cache for this batch.", exc)
        EMBEDDING_CACHE.labels(result="error").inc(len(texts))
        return get_model().encode(texts, show_progress_bar=False, batch_size=32).tolist()

    out: List[Optional[List[float]]] = [None] * len(texts)
    misses_idx: List[int] = []
    misses_text: List[str] = []
    for i, raw in enumerate(cached_raw):
        if raw is not None:
            try:
                out[i] = json.loads(raw)
                EMBEDDING_CACHE.labels(result="hit").inc()
                continue
            except (ValueError, TypeError):
                pass  # corrupt entry → recompute
        misses_idx.append(i)
        misses_text.append(texts[i])

    if misses_text:
        EMBEDDING_CACHE.labels(result="miss").inc(len(misses_text))
        new_vectors = get_model().encode(misses_text, show_progress_bar=False, batch_size=32).tolist()
        for slot, vec in zip(misses_idx, new_vectors):
            out[slot] = vec
        # Best-effort write-back. If Redis goes down between MGET and SET,
        # the embeddings still flow through to the caller.
        try:
            pipe = redis_client.pipeline()
            for slot, vec in zip(misses_idx, new_vectors):
                if CACHE_TTL_SEC > 0:
                    pipe.setex(keys[slot], CACHE_TTL_SEC, json.dumps(vec))
                else:
                    pipe.set(keys[slot], json.dumps(vec))
            pipe.execute()
        except Exception as exc:
            logger.warning("Embedding cache write-back failed (%s).", exc)
            EMBEDDING_CACHE.labels(result="error").inc(len(misses_text))

    return out  # type: ignore[return-value]
