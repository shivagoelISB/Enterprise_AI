"""Hybrid retriever — combines Milvus (semantic) + Elasticsearch (BM25).

Strategy
--------
1. Search document chunks using the document semantic + BM25 indexes.
2. Search meeting transcript chunks using the meeting semantic + BM25 indexes.
3. Merge results:
     - Normalise both score sets to [0, 1].
     - Combined score = SEMANTIC_WEIGHT * sem + (1 - SEMANTIC_WEIGHT) * kw
     - Deduplicate by chunk_id; keep the higher combined score on collision.
4. Optionally filter document hits to doc_ids the requesting user can access (RBAC).
5. Return top-k RetrievedChunk objects across documents and meetings.
"""

import logging
import os
from dataclasses import dataclass
from typing import List, Optional

from pymilvus import Collection
from elasticsearch import Elasticsearch, NotFoundError as ESNotFoundError

from src.services.embeddings.embedder import embed_texts
from src.data.vector_store.milvus_adapter import connect as milvus_connect
from src.data.vector_store import meeting_milvus_adapter
from src.data.search import meeting_elasticsearch_adapter
from src.observability.metrics import (
    RAG_RETRIEVAL_SCORE, RAG_CHUNKS_RETURNED, RAG_NO_RESULTS,
)

logger = logging.getLogger(__name__)

ES_URL           = os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")
ES_INDEX         = "document_chunks"
MILVUS_COLLECTION = "document_chunks"
SEMANTIC_WEIGHT  = float(os.getenv("SEMANTIC_WEIGHT", "0.7"))  # 0=pure BM25, 1=pure semantic
MEETING_EMBEDDING_MODEL = os.getenv("MEETING_EMBEDDING_MODEL", "BAAI/bge-large-en-v1.5")

_meeting_embed_model = None


@dataclass
class RetrievedChunk:
    chunk_id:      str
    doc_id:        str          # document id or meeting id for compatibility
    page_num:      int          # 0 for meetings
    source:        str          # "text" | "ocr" | "transcript"
    text:          str
    semantic_score: float       # normalised cosine similarity
    keyword_score:  float       # normalised BM25
    combined_score: float       # weighted blend
    source_type:   str = "document"  # "document" | "meeting"
    meeting_id:    Optional[str] = None
    speaker_label: Optional[str] = None
    start_time_ms: Optional[int] = None
    end_time_ms:   Optional[int] = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _semantic_search(query_embedding: List[float], top_k: int) -> List[dict]:
    """Search Milvus and return raw result dicts."""
    milvus_connect()
    collection = Collection(MILVUS_COLLECTION)
    collection.load()

    results = collection.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"ef": 128}},
        limit=top_k,
        output_fields=["chunk_id", "doc_id", "page_num", "source", "text"],
    )

    hits = []
    for hit in results[0]:
        hits.append({
            "source_type": "document",
            "chunk_id":  hit.entity.get("chunk_id"),
            "doc_id":    hit.entity.get("doc_id"),
            "page_num":  hit.entity.get("page_num"),
            "source":    hit.entity.get("source"),
            "text":      hit.entity.get("text"),
            "raw_score": float(hit.score),   # COSINE: -1 to 1
        })
    return hits


def _keyword_search(query: str, top_k: int) -> List[dict]:
    """Search Elasticsearch and return raw result dicts."""
    es = Elasticsearch(ES_URL)
    resp = es.search(
        index=ES_INDEX,
        body={
            "query": {
                "multi_match": {
                    "query": query,
                    "fields": ["text^2", "text.en^1.5", "keywords^1"],
                    "type": "best_fields",
                }
            },
            "size": top_k,
        },
    )

    hits = []
    for hit in resp["hits"]["hits"]:
        src = hit["_source"]
        hits.append({
            "source_type": "document",
            "chunk_id":  src["chunk_id"],
            "doc_id":    src["doc_id"],
            "page_num":  src["page_num"],
            "source":    src["source"],
            "text":      src["text"],
            "raw_score": float(hit["_score"]),
        })
    return hits


def _get_meeting_embed_model():
    global _meeting_embed_model
    if _meeting_embed_model is None:
        from sentence_transformers import SentenceTransformer  # type: ignore

        logger.info("Loading meeting retrieval embedding model '%s'...", MEETING_EMBEDDING_MODEL)
        _meeting_embed_model = SentenceTransformer(MEETING_EMBEDDING_MODEL)
    return _meeting_embed_model


def _embed_meeting_query(query: str) -> List[float]:
    model = _get_meeting_embed_model()
    embedding = model.encode(
        [query],
        batch_size=1,
        show_progress_bar=False,
        normalize_embeddings=True,
    )[0]
    return embedding.tolist()


def _meeting_semantic_search(query: str, top_k: int) -> List[dict]:
    """Search meeting transcript vectors. Fail soft when meeting search is unavailable."""
    try:
        query_embedding = _embed_meeting_query(query)
        raw_hits = meeting_milvus_adapter.search(query_embedding, top_k=top_k)
    except Exception as exc:
        # Collection-not-loaded / not-found is the normal state on systems
        # without ingested meetings — log at DEBUG to avoid per-query noise.
        msg = str(exc).lower()
        if "not exist" in msg or "not found" in msg or "not loaded" in msg:
            logger.debug("Meeting semantic search skipped (no collection yet): %s", exc)
        else:
            logger.warning("Meeting semantic search unavailable: %s", exc)
        return []

    return [
        {
            "source_type": "meeting",
            "chunk_id": hit["chunk_id"],
            "doc_id": hit["meeting_id"],
            "page_num": 0,
            "source": "transcript",
            "text": hit["text"],
            "meeting_id": hit["meeting_id"],
            "speaker_label": hit.get("speaker_label"),
            "start_time_ms": hit.get("start_time_ms"),
            "end_time_ms": hit.get("end_time_ms"),
            "raw_score": float(hit["score"]),
        }
        for hit in raw_hits
    ]


def _meeting_keyword_search(query: str, top_k: int) -> List[dict]:
    """Search meeting transcript BM25 index. Fail soft when meeting search is unavailable."""
    try:
        raw_hits = meeting_elasticsearch_adapter.search(query, top_k=top_k)
    except ESNotFoundError as exc:
        # Expected when no meetings have been ingested yet — ES index is auto-created on first write.
        logger.debug("Meeting keyword search skipped (index not created yet): %s", exc)
        return []
    except Exception as exc:
        logger.warning("Meeting keyword search unavailable: %s", exc)
        return []

    return [
        {
            "source_type": "meeting",
            "chunk_id": hit["chunk_id"],
            "doc_id": hit["meeting_id"],
            "page_num": 0,
            "source": "transcript",
            "text": hit["text"],
            "meeting_id": hit["meeting_id"],
            "speaker_label": hit.get("speaker_label"),
            "start_time_ms": hit.get("start_time_ms"),
            "end_time_ms": hit.get("end_time_ms"),
            "raw_score": float(hit["score"]),
        }
        for hit in raw_hits
    ]


def _normalise(hits: List[dict], min_val: float, max_val: float) -> List[dict]:
    span = max_val - min_val if max_val > min_val else 1.0
    for h in hits:
        h["norm_score"] = (h["raw_score"] - min_val) / span
    return hits


def _merge(
    sem_hits: List[dict],
    kw_hits: List[dict],
    top_k: int,
    allowed_doc_ids: Optional[set] = None,
    allowed_meeting_ids: Optional[set] = None,
) -> List[RetrievedChunk]:
    # Normalise semantic scores (COSINE -1..1 → 0..1)
    if sem_hits:
        scores = [h["raw_score"] for h in sem_hits]
        sem_hits = _normalise(sem_hits, min(scores), max(scores))

    # Normalise BM25 scores
    if kw_hits:
        scores = [h["raw_score"] for h in kw_hits]
        kw_hits = _normalise(kw_hits, 0, max(scores))

    # Build lookup maps. Chunk IDs come from separate document and meeting systems,
    # so include the source type to avoid accidental cross-corpus collisions.
    sem_map = {f"{h.get('source_type', 'document')}::{h['chunk_id']}": h for h in sem_hits}
    kw_map  = {f"{h.get('source_type', 'document')}::{h['chunk_id']}": h for h in kw_hits}

    merged: dict[str, dict] = {}
    for cid, h in {**sem_map, **kw_map}.items():
        sem_score = sem_map[cid]["norm_score"] if cid in sem_map else 0.0
        kw_score  = kw_map[cid]["norm_score"]  if cid in kw_map  else 0.0
        combined  = SEMANTIC_WEIGHT * sem_score + (1 - SEMANTIC_WEIGHT) * kw_score
        merged[cid] = {**h, "sem_score": sem_score, "kw_score": kw_score, "combined": combined}

    # RBAC filter: documents by sensitivity level, meetings by participant membership.
    if allowed_doc_ids is not None or allowed_meeting_ids is not None:
        merged = {
            cid: h
            for cid, h in merged.items()
            if (
                h.get("source_type") == "document" and (allowed_doc_ids is None or h["doc_id"] in allowed_doc_ids)
            ) or (
                h.get("source_type") == "meeting" and (allowed_meeting_ids is None or h["doc_id"] in allowed_meeting_ids)
            )
        }

    # Sort by combined score descending
    ranked = sorted(merged.values(), key=lambda x: x["combined"], reverse=True)[:top_k]

    return [
        RetrievedChunk(
            chunk_id=h["chunk_id"],
            doc_id=h["doc_id"],
            page_num=h["page_num"],
            source=h["source"],
            text=h["text"],
            semantic_score=round(h["sem_score"], 4),
            keyword_score=round(h["kw_score"], 4),
            combined_score=round(h["combined"], 4),
            source_type=h.get("source_type", "document"),
            meeting_id=h.get("meeting_id"),
            speaker_label=h.get("speaker_label"),
            start_time_ms=h.get("start_time_ms"),
            end_time_ms=h.get("end_time_ms"),
        )
        for h in ranked
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def retrieve(
    query: str,
    top_k: int = 5,
    candidate_k: int = 20,
    allowed_doc_ids: Optional[set] = None,
    allowed_meeting_ids: Optional[set] = None,
) -> List[RetrievedChunk]:
    """Retrieve the most relevant chunks for a query.

    Args:
        query:               Natural-language question.
        top_k:               Number of chunks to return after merging.
        candidate_k:         Number of candidates to fetch from each store before merging.
        allowed_doc_ids:     Set of doc_id strings the user may access (document RBAC).
                             Pass None to skip document filtering.
        allowed_meeting_ids: Set of meeting_id strings the user may access (meeting RBAC).
                             Pass None to skip meeting filtering.

    Returns:
        List of RetrievedChunk sorted by combined_score descending.
    """
    logger.info("Retrieving chunks for query: '%s'", query[:80])

    query_embedding = embed_texts([query])[0]

    sem_hits = _semantic_search(query_embedding, candidate_k)
    kw_hits  = _keyword_search(query, candidate_k)
    document_semantic_hits = len(sem_hits)
    document_keyword_hits = len(kw_hits)
    meeting_sem_hits = _meeting_semantic_search(query, candidate_k)
    meeting_kw_hits = _meeting_keyword_search(query, candidate_k)
    sem_hits.extend(meeting_sem_hits)
    kw_hits.extend(meeting_kw_hits)

    logger.info(
        "Semantic hits: %d (%d meeting) | Keyword hits: %d (%d meeting)",
        len(sem_hits),
        len(meeting_sem_hits),
        len(kw_hits),
        len(meeting_kw_hits),
    )

    chunks = _merge(sem_hits, kw_hits, top_k, allowed_doc_ids, allowed_meeting_ids)

    # Drift / retrieval quality metrics
    RAG_CHUNKS_RETURNED.observe(len(chunks))
    if not chunks:
        RAG_NO_RESULTS.inc()
    else:
        top_score = chunks[0].combined_score
        RAG_RETRIEVAL_SCORE.labels(search_type="hybrid").observe(top_score)
        if sem_hits:
            RAG_RETRIEVAL_SCORE.labels(search_type="semantic").observe(chunks[0].semantic_score)
        if kw_hits:
            RAG_RETRIEVAL_SCORE.labels(search_type="keyword").observe(chunks[0].keyword_score)

    top_chunk = chunks[0] if chunks else None
    logger.info(
        "rag_retrieval_metrics",
        extra={
            "query_len": len(query),
            "top_k": top_k,
            "candidate_k": candidate_k,
            "allowed_doc_filter": allowed_doc_ids is not None,
            "document_semantic_hits": document_semantic_hits,
            "document_keyword_hits": document_keyword_hits,
            "meeting_semantic_hits": len(meeting_sem_hits),
            "meeting_keyword_hits": len(meeting_kw_hits),
            "total_semantic_hits": len(sem_hits),
            "total_keyword_hits": len(kw_hits),
            "chunks_returned": len(chunks),
            "top_score": round(top_chunk.combined_score, 4) if top_chunk else 0,
            "top_semantic_score": round(top_chunk.semantic_score, 4) if top_chunk else 0,
            "top_keyword_score": round(top_chunk.keyword_score, 4) if top_chunk else 0,
            "top_source_type": top_chunk.source_type if top_chunk else None,
        },
    )

    logger.info("Returning %d merged chunks (top combined_score=%.4f)",
                len(chunks), chunks[0].combined_score if chunks else 0)
    return chunks
