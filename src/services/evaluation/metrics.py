"""Evaluation metrics — structural, retrieval, RAG, governance, operational.

All functions accept a list of Chunks (and optionally BenchmarkQueries)
and return a dict of metric_name → float.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from src.services.chunking.models import Chunk
from src.services.chunking.utils import count_tokens
from src.services.evaluation.models import BenchmarkQuery


# ═══════════════════════════════════════════════════════════════════════
# 1. Structural quality
# ═══════════════════════════════════════════════════════════════════════

def structural_quality(chunks: list[Chunk], max_tokens: int = 600, min_tokens: int = 30) -> dict[str, float]:
    if not chunks:
        return {}
    tokens = [c.token_count for c in chunks]
    n = len(chunks)
    return {
        "chunk_count_per_doc": float(n),
        "avg_tokens_per_chunk": sum(tokens) / n,
        "pct_small_chunks": sum(1 for t in tokens if t < min_tokens) / n,
        "pct_large_chunks": sum(1 for t in tokens if t > max_tokens) / n,
        "pct_sentence_breaks": sum(
            1 for c in chunks
            if c.text.rstrip().endswith((".", "!", "?", "\u06D4", "\u061F"))
        ) / n,
        "pct_clause_breaks": sum(
            1 for c in chunks if c.clause_id is not None
        ) / n,
        "pct_missing_metadata": sum(
            1 for c in chunks
            if c.section_title is None and c.clause_id is None
            and c.slide_no is None and c.speaker is None
            and c.sheet_name is None
        ) / n,
    }


# ═══════════════════════════════════════════════════════════════════════
# 2. Retrieval quality
# ═══════════════════════════════════════════════════════════════════════

def retrieval_quality(
    chunks: list[Chunk],
    queries: list[BenchmarkQuery],
    retrieved_fn: Any | None = None,
    k: int = 5,
) -> dict[str, float]:
    """Compute retrieval metrics.

    *retrieved_fn(query_text, chunks, k)* should return a ranked list of
    chunk_ids.  If None we use a naive text-overlap proxy.
    """
    if not queries:
        return {}

    if retrieved_fn is None:
        retrieved_fn = _naive_retrieval

    recalls, precisions, mrrs, ndcgs, hits = [], [], [], [], []

    for q in queries:
        relevant = set(q.expected_chunk_ids) or set(q.expected_doc_ids)
        if not relevant:
            continue

        ranked = retrieved_fn(q.text, chunks, k)
        # Map chunk_ids and doc_ids for matching
        ranked_ids = set(ranked[:k])
        chunk_doc_map = {c.chunk_id: c.doc_id for c in chunks}

        # Hits from both chunk_id and doc_id matches
        hit_set = ranked_ids & relevant
        if not hit_set:
            hit_set = {cid for cid in ranked[:k] if chunk_doc_map.get(cid) in relevant}

        recalls.append(len(hit_set) / len(relevant) if relevant else 0)
        precisions.append(len(hit_set) / k)
        hits.append(1.0 if hit_set else 0.0)

        # MRR
        rr = 0.0
        for rank, cid in enumerate(ranked[:k], 1):
            if cid in relevant or chunk_doc_map.get(cid) in relevant:
                rr = 1.0 / rank
                break
        mrrs.append(rr)

        # nDCG
        dcg = 0.0
        for rank, cid in enumerate(ranked[:k], 1):
            rel = 1.0 if (cid in relevant or chunk_doc_map.get(cid) in relevant) else 0.0
            dcg += rel / math.log2(rank + 1)
        ideal = sum(1.0 / math.log2(i + 2) for i in range(min(len(relevant), k)))
        ndcgs.append(dcg / ideal if ideal > 0 else 0)

    _avg = lambda xs: sum(xs) / len(xs) if xs else 0.0
    return {
        f"recall@{k}": _avg(recalls),
        f"precision@{k}": _avg(precisions),
        "mrr": _avg(mrrs),
        "ndcg": _avg(ndcgs),
        "hit_rate": _avg(hits),
    }


def _naive_retrieval(query_text: str, chunks: list[Chunk], k: int) -> list[str]:
    """Rank chunks by word-overlap with query (baseline proxy)."""
    query_words = set(query_text.lower().split())
    scored = []
    for c in chunks:
        chunk_words = set(c.text.lower().split())
        overlap = len(query_words & chunk_words)
        scored.append((overlap, c.chunk_id))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [cid for _, cid in scored[:k]]


# ═══════════════════════════════════════════════════════════════════════
# 3. RAG / citation usefulness (heuristic proxies)
# ═══════════════════════════════════════════════════════════════════════

def rag_usefulness(chunks: list[Chunk], queries: list[BenchmarkQuery] | None = None) -> dict[str, float]:
    if not chunks:
        return {}

    n = len(chunks)

    # Citation traceability: chunk has enough metadata to generate a citation
    traceable = sum(
        1 for c in chunks
        if c.doc_id and (c.page_no or c.clause_id or c.slide_no or c.speaker or c.sheet_name)
    )
    citation_traceability = traceable / n

    # Context completeness: chunk ends on a sentence boundary and has >100 tokens
    complete = sum(
        1 for c in chunks
        if c.text.rstrip().endswith((".", "!", "?", "\u06D4", "\u061F"))
        and c.token_count >= 100
    )
    context_completeness = complete / n

    # Self-containment: chunk has a section title or is a named clause/slide/turn
    self_contained = sum(
        1 for c in chunks
        if c.section_title or c.clause_id or c.slide_no is not None or c.speaker
    )
    chunk_self_containment = self_contained / n

    return {
        "citation_traceability_score": citation_traceability,
        "context_completeness_score": context_completeness,
        "chunk_self_containment_score": chunk_self_containment,
    }


# ═══════════════════════════════════════════════════════════════════════
# 4. Governance traceability
# ═══════════════════════════════════════════════════════════════════════

def governance_traceability(chunks: list[Chunk]) -> dict[str, float]:
    if not chunks:
        return {}
    n = len(chunks)
    return {
        "pct_chunks_with_doc_trace": sum(1 for c in chunks if c.doc_id) / n,
        "pct_chunks_with_page_or_time_ref": sum(
            1 for c in chunks if c.page_no is not None or c.start_time_ms is not None
        ) / n,
        "pct_chunks_with_required_acl_inheritance_placeholder": 1.0,  # always inherited from doc
        "pct_chunks_with_section_or_speaker_context": sum(
            1 for c in chunks
            if c.section_title or c.clause_id or c.speaker or c.sheet_name or c.slide_no is not None
        ) / n,
    }


# ═══════════════════════════════════════════════════════════════════════
# 5. Operational metrics
# ═══════════════════════════════════════════════════════════════════════

def operational_metrics(chunks: list[Chunk], elapsed_ms: float = 0.0) -> dict[str, float]:
    if not chunks:
        return {}
    return {
        "total_chunks_generated": float(len(chunks)),
        "average_processing_time_ms_per_doc": elapsed_ms,
        "storage_estimate_chars": float(sum(len(c.text) for c in chunks)),
        "estimated_embedding_calls": float(len(chunks)),
    }
