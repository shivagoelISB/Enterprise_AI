"""Duplicate detection service — two layers:

1. Exact:   SHA-256 content_hash match in Postgres (O(1), already indexed).
2. Semantic: Cosine similarity search in Milvus on the document's averaged
             chunk embedding. Threshold configurable via env var.

Usage
-----
    from src.services.elibrary.deduplicator import find_duplicates
    results = find_duplicates(doc_id, content_hash, db)
"""

import logging
import os
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from src.data.relational.models import Document

logger = logging.getLogger(__name__)

SEMANTIC_DUP_THRESHOLD = float(os.getenv("SEMANTIC_DUP_THRESHOLD", "0.97"))


@dataclass
class DuplicateMatch:
    doc_id: str
    title: str
    match_type: str          # "exact" | "near_duplicate"
    similarity: float        # 1.0 for exact, cosine score for semantic


def find_exact_duplicate(db: Session, content_hash: str, exclude_doc_id: Optional[UUID] = None) -> Optional[DuplicateMatch]:
    """Return a document with the same content hash, excluding self."""
    q = db.query(Document).filter(
        Document.content_hash == content_hash,
        Document.is_active == True,
    )
    if exclude_doc_id:
        q = q.filter(Document.doc_id != exclude_doc_id)
    match = q.first()
    if match:
        return DuplicateMatch(
            doc_id=str(match.doc_id),
            title=match.title,
            match_type="exact",
            similarity=1.0,
        )
    return None


def find_semantic_duplicates(
    minio_key: str,
    db: Session,
    exclude_doc_id: Optional[UUID] = None,
    threshold: float = SEMANTIC_DUP_THRESHOLD,
    top_k: int = 5,
) -> list[DuplicateMatch]:
    """Find near-duplicate documents using averaged chunk embeddings from Milvus.

    Strategy: query Milvus for chunks belonging to this document, average their
    embeddings to get a document-level vector, then search for other documents
    whose chunks are very similar.
    """
    try:
        from pymilvus import Collection
        from src.data.vector_store.milvus_adapter import COLLECTION_NAME

        col = Collection(COLLECTION_NAME)
        col.load()

        # Fetch all chunk embeddings for this document
        results = col.query(
            expr=f'doc_id == "{minio_key}"',
            output_fields=["embedding"],
            limit=200,
        )
        if not results:
            return []

        import numpy as np
        embeddings = np.array([r["embedding"] for r in results], dtype=np.float32)
        doc_vector = embeddings.mean(axis=0)
        doc_vector = doc_vector / (np.linalg.norm(doc_vector) + 1e-9)

        # Search for similar chunks in other documents
        search_results = col.search(
            data=[doc_vector.tolist()],
            anns_field="embedding",
            param={"metric_type": "COSINE", "params": {"ef": 128}},
            limit=top_k * 10,     # over-fetch to account for same-doc hits
            output_fields=["doc_id"],
        )

        # Group by doc_id, take max similarity per doc
        doc_scores: dict[str, float] = {}
        for hit in search_results[0]:
            hit_doc_id = hit.entity.get("doc_id")
            if hit_doc_id == minio_key:
                continue
            score = float(hit.score)
            if score >= threshold:
                doc_scores[hit_doc_id] = max(doc_scores.get(hit_doc_id, 0.0), score)

        if not doc_scores:
            return []

        # Resolve minio_keys → Document records in one query (avoid N+1)
        top_keys = [k for k, _ in sorted(doc_scores.items(), key=lambda x: -x[1])[:top_k]]
        docs = db.query(Document).filter(
            Document.minio_key.in_(top_keys),
            Document.is_active == True,
        ).all()
        doc_map = {d.minio_key: d for d in docs}

        matches = []
        for dup_minio_key, score in sorted(doc_scores.items(), key=lambda x: -x[1])[:top_k]:
            doc = doc_map.get(dup_minio_key)
            if doc and (exclude_doc_id is None or doc.doc_id != exclude_doc_id):
                matches.append(DuplicateMatch(
                    doc_id=str(doc.doc_id),
                    title=doc.title,
                    match_type="near_duplicate",
                    similarity=round(score, 4),
                ))
        return matches

    except Exception as exc:
        logger.warning("Semantic duplicate search failed: %s", exc)
        return []


def find_duplicates(
    minio_key: str,
    content_hash: Optional[str],
    db: Session,
    exclude_doc_id: Optional[UUID] = None,
) -> list[DuplicateMatch]:
    """Run both exact and semantic duplicate detection, returning combined results."""
    results = []

    if content_hash:
        exact = find_exact_duplicate(db, content_hash, exclude_doc_id)
        if exact:
            logger.info("Exact duplicate found for '%s': %s", minio_key, exact.title)
            results.append(exact)

    semantic = find_semantic_duplicates(minio_key, db, exclude_doc_id)
    results.extend(semantic)

    return results
