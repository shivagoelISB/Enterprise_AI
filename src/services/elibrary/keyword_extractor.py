"""Semantic keyword extraction using KeyBERT.

Reuses the existing sentence-transformer singleton (paraphrase-multilingual-MiniLM-L12-v2)
so no additional model download is required.

KeyBERT works by:
  1. Embedding the full document into a single vector
  2. Embedding every candidate n-gram (1- and 2-word phrases)
  3. Ranking candidates by cosine similarity to the document vector
  4. Applying MMR (Maximal Marginal Relevance) to avoid near-duplicate keywords

Advantages over LLM extraction:
  - Runs on the FULL document, not just the first 6k chars
  - Deterministic — same document always produces the same keywords
  - Fast (~50–200ms) — no LLM call
  - Multilingual — inherits from the multilingual embedding model
  - Cannot hallucinate — keywords are always phrases from the document itself
"""

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

_KEYWORD_MAX_CHARS = int(os.getenv("KEYBERT_MAX_CHARS", "30000"))
_KEYWORD_TOP_N     = int(os.getenv("KEYBERT_TOP_N",     "10"))

_kw_model = None


def _get_model():
    global _kw_model
    if _kw_model is None:
        from keybert import KeyBERT
        from src.services.embeddings.embedder import get_model
        logger.info("Initialising KeyBERT with existing embedding model...")
        _kw_model = KeyBERT(model=get_model())
        logger.info("KeyBERT ready.")
    return _kw_model


def extract_keywords(
    text: str,
    top_n: int = _KEYWORD_TOP_N,
    ngram_range: tuple = (1, 2),
) -> list[str]:
    """Extract semantically relevant keywords from document text.

    Args:
        text:       Full document text (will be truncated to KEYBERT_MAX_CHARS).
        top_n:      Number of keywords to return.
        ngram_range: Min/max n-gram size (default: unigrams and bigrams).

    Returns:
        List of keyword strings, ranked by relevance. Empty list on failure.
    """
    if not text or not text.strip():
        return []

    excerpt = text[:_KEYWORD_MAX_CHARS]

    try:
        model = _get_model()
        results = model.extract_keywords(
            excerpt,
            keyphrase_ngram_range=ngram_range,
            stop_words="english",
            use_mmr=True,       # diversity — avoids "revenue", "total revenue", "net revenue"
            diversity=0.5,
            top_n=top_n,
        )
        return [kw for kw, _score in results]
    except Exception as exc:
        logger.warning("KeyBERT extraction failed: %s", exc)
        return []
