"""Document ingestion pipeline.

Flow
----
MinIO bucket
  └─ for each PDF / Excel
       ├─ download bytes
       ├─ register document in Postgres (documents table)
       ├─ start pipeline run record (document_pipeline_runs)
       ├─ extract text chunks (legacy or content-aware chunking)
       ├─ embed chunks in batches (sentence-transformers)
       ├─ insert embeddings → Milvus
       ├─ index keywords + text → Elasticsearch
       ├─ complete pipeline run record
       └─ log audit event (document_events)

Chunking modes (set via CHUNKING_MODE env var):
  - "legacy"  : word-window chunking (500 words, 50 overlap) — original behaviour
  - "smart"   : content-aware chunking via the chunking framework — new default

Usage
-----
    from src.services.pipeline.document_pipeline import run_pipeline
    results = run_pipeline()           # process all files in the default bucket
    results = run_pipeline(clean=True) # drop & recreate indexes first
"""

import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional

from minio import Minio

from src.data.relational.database import SessionLocal
from src.data.repositories.document_repository import (
    complete_pipeline_run,
    fail_pipeline_run,
    log_event,
    register_document,
    start_pipeline_run,
)
from src.data.search.elasticsearch_adapter import detect_language, index_chunks
from src.data.vector_store.milvus_adapter import connect as milvus_connect, insert_embeddings
from src.multimodal.documents.pdf_extractor import extract_chunks_from_pdf
from src.multimodal.documents.excel_extractor import extract_chunks_from_excel
from src.services.embeddings.embedder import embed_texts
from src.services.elibrary.analyser import compute_content_hash
from src.services.elibrary.deduplicator import find_duplicates, find_exact_duplicate
from src.services.pii.scanner import scan as pii_scan

logger = logging.getLogger(__name__)

_orchestrator = None  # ChunkingOrchestrator singleton — loaded once per process


def _get_orchestrator():
    global _orchestrator
    if _orchestrator is None:
        from src.services.chunking.orchestrator import ChunkingOrchestrator
        _orchestrator = ChunkingOrchestrator()
    return _orchestrator


MINIO_ENDPOINT   = os.getenv("MINIO_ENDPOINT",     "localhost:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER",    "admin")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "devpassword123")
MINIO_BUCKET     = os.getenv("MINIO_BUCKET",       "enterprise-ai-docs")

CHUNKING_MODE    = os.getenv("CHUNKING_MODE",       "smart")   # "legacy" or "smart"

EMBED_BATCH_SIZE = 32
_UUID_NAMESPACE_DNS = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


def _get_minio_client() -> Minio:
    return Minio(
        MINIO_ENDPOINT,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=False,
    )


def _embed_in_batches(texts: List[str]) -> List[List[float]]:
    embeddings: List[List[float]] = []
    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        embeddings.extend(embed_texts(texts[i : i + EMBED_BATCH_SIZE]))
    return embeddings


_MIME_MAP = {
    ".pdf":  "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain; charset=utf-8",
}


def _extract_chunks_legacy(minio_key: str, file_bytes: bytes):
    """Legacy extraction: word-window chunking via existing extractors."""
    ext = "." + minio_key.rsplit(".", 1)[-1].lower() if "." in minio_key else ""
    if ext == ".txt":
        text = file_bytes.decode("utf-8", errors="replace")
        return _chunks_from_plain_text(text, minio_key)
    if ext == ".xlsx":
        return extract_chunks_from_excel(file_bytes, minio_key)
    return extract_chunks_from_pdf(file_bytes, minio_key)


def _chunks_from_plain_text(text: str, minio_key: str, chunk_words: int = 500, overlap: int = 50):
    words = text.split()
    if not words:
        return []

    chunks = []
    start = 0
    idx = 0
    while start < len(words):
        end = min(start + chunk_words, len(words))
        chunk_text = " ".join(words[start:end])
        chunks.append(
            type("TextChunk", (), {
                "chunk_id": f"{minio_key}::text::{idx}",
                "doc_id": minio_key,
                "page_num": 0,
                "source": "text",
                "text": chunk_text,
            })()
        )
        if end == len(words):
            break
        start = max(end - overlap, start + 1)
        idx += 1
    return chunks


def _extract_chunks_smart(minio_key: str, file_bytes: bytes):
    """Content-aware chunking via the chunking framework.

    Returns the micro chunks (Level 1) for embedding and indexing.
    Also runs hierarchical grouping and — if HIERARCHICAL_SUMMARIZE is
    enabled — LLM summarisation (Levels 2 & 3).
    """
    from src.services.chunking.adapter import extract_to_document, infer_doc_type
    from src.services.chunking.hierarchy import build_hierarchy
    from src.services.chunking.utils import detect_language as detect_chunk_language

    ext = "." + minio_key.rsplit(".", 1)[-1].lower() if "." in minio_key else ""
    if ext == ".txt":
        from src.services.chunking.models import DocType, Document, SourceType
        text = file_bytes.decode("utf-8", errors="replace")
        lower_key = minio_key.lower()
        doc_type = DocType.CONTRACT if "contract" in lower_key else infer_doc_type(minio_key, text[:1000])
        document = Document(
            doc_id=minio_key,
            source_type=SourceType.TXT,
            doc_type=doc_type,
            title=minio_key.rsplit("/", 1)[-1],
            language=detect_chunk_language(text[:2000]) if text else "en",
            text=text,
            metadata={"minio_key": minio_key},
        )
    else:
        document = extract_to_document(minio_key, file_bytes)
    if not document.text.strip():
        return []

    orchestrator = _get_orchestrator()
    result = orchestrator.process(document)
    logger.info(
        "Smart chunking [%s]: %d chunks via %s in %.1f ms (valid=%s)",
        minio_key, len(result.chunks), result.strategy_name,
        result.elapsed_ms, result.validation.passed,
    )

    # Hierarchical grouping + optional summarisation
    do_summarize = os.getenv("HIERARCHICAL_SUMMARIZE", "false").lower() == "true"
    hierarchy = build_hierarchy(
        result.chunks, document,
        summarize=do_summarize,
    )

    if hierarchy.section_groups:
        logger.info(
            "Hierarchy [%s]: %d sections, doc_summary=%d chars",
            minio_key, len(hierarchy.section_groups),
            len(hierarchy.document_summary),
        )

    return result.chunks


def _extract_chunks(minio_key: str, file_bytes: bytes, mode: str = CHUNKING_MODE):
    """Dispatch to legacy or smart chunking based on mode."""
    if mode == "smart":
        return _extract_chunks_smart(minio_key, file_bytes)
    return _extract_chunks_legacy(minio_key, file_bytes)


def process_document(
    minio_key: str,
    file_bytes: bytes,
    clean: bool = False,
    file_size_bytes: Optional[int] = None,
) -> dict:
    """Process a single document (PDF or Excel) and push to Milvus + Elasticsearch + Postgres.

    Args:
        minio_key:        MinIO object name (used as doc identifier everywhere).
        file_bytes:       Raw file content.
        clean:            Drop and recreate target indexes/collections.
        file_size_bytes:  Object size from MinIO metadata (stored in Postgres).

    Returns:
        Dict with minio_key, doc_id (Postgres UUID), and chunks indexed.
    """
    logger.info("Processing document: %s", minio_key)
    ext = "." + minio_key.rsplit(".", 1)[-1].lower() if "." in minio_key else ""
    mime_type = _MIME_MAP.get(ext, "application/octet-stream")
    db = SessionLocal()

    try:
        # 1. Register in Postgres document registry
        title = minio_key.rsplit("/", 1)[-1]          # strip any path prefix

        # 2. Start pipeline run
        run = start_pipeline_run(db, minio_key=minio_key)
        pending_doc_id = uuid.uuid5(_UUID_NAMESPACE_DNS, f"{title}::{minio_key}")

        # 3. Extract chunks (legacy DocumentChunk objects or new Chunk objects)
        raw_chunks = _extract_chunks(minio_key, file_bytes)
        if not raw_chunks:
            fail_pipeline_run(db, run, "No chunks extracted")
            logger.warning("No chunks extracted from '%s' — skipping.", minio_key)
            return {"minio_key": minio_key, "doc_id": None, "chunks": 0}

        # Normalise to a common shape: detect whether we got new Chunk objects
        from src.services.chunking.models import Chunk as SmartChunk
        if raw_chunks and isinstance(raw_chunks[0], SmartChunk):
            # Smart chunking path — convert to list of dicts
            chunks = [
                type("LegacyChunk", (), {
                    "chunk_id": c.chunk_id,
                    "doc_id": c.doc_id,
                    "page_num": c.page_no or 0,
                    "source": "text",
                    "text": c.text,
                })()
                for c in raw_chunks
            ]
        else:
            chunks = raw_chunks

        # Detect language from first text chunk
        text_chunks = [c for c in chunks if c.source == "text"]
        lang = detect_language(text_chunks[0].text) if text_chunks else "en"

        # 4a. Build full text for hashing and enrichment
        chunk_texts = [c.text for c in chunks]
        full_text = " ".join(chunk_texts)

        # 4b. Content hash + early exact-duplicate check (before expensive embedding)
        content_hash = compute_content_hash(full_text)
        early_exact = find_exact_duplicate(db, content_hash)
        if early_exact:
            logger.warning(
                "Exact duplicate of '%s' already indexed (%s) — skipping embedding and indexing.",
                minio_key, early_exact.title,
            )
            fail_pipeline_run(db, run, "exact_duplicate")
            return {"minio_key": minio_key, "doc_id": None, "chunks": 0, "duplicate_of": early_exact.doc_id}

        # 4c. PII scan — scan each chunk independently to avoid allocating a
        #     multi-MB joined string; aggregate category counts across chunks.
        pii_categories: dict[str, int] = {}
        for chunk in chunks:
            for m in pii_scan(chunk.text):
                pii_categories[m.category] = pii_categories.get(m.category, 0) + 1
        pii_matches = list(pii_categories)  # truthy if any categories found

        # Documents containing PII are classified as at least "confidential"
        # so RBAC correctly restricts access before LLM enrichment runs.
        initial_sensitivity = "confidential" if pii_categories else "internal"

        if pii_categories:
            logger.warning(
                "PII detected in '%s' during ingestion: %s — sensitivity set to '%s'",
                minio_key,
                pii_categories,
                initial_sensitivity,
            )

        # 4d. Embed chunks (no longer blocked by LLM — enrichment is async)
        embeddings = _embed_in_batches(chunk_texts)

        # 4e. Register document with placeholder enrichment — LLM enrichment runs async below
        doc = register_document(
            db,
            minio_key=minio_key,
            title=title,
            language=lang,
            mime_type=mime_type,
            file_size_bytes=file_size_bytes,
            doc_type="other",
            brief_summary=None,
            keywords=[],
            entities=[],
            sensitivity_level=initial_sensitivity,
            content_hash=content_hash,
        )

        # Update run with doc_id now that we have it
        run.doc_id = doc.doc_id

        # 4e. Duplicate detection (log, do not block ingestion)
        duplicates = find_duplicates(minio_key, content_hash, db, exclude_doc_id=doc.doc_id)
        if duplicates:
            logger.warning(
                "Potential duplicate(s) for '%s': %s",
                minio_key,
                [{"doc_id": d.doc_id, "type": d.match_type, "score": d.similarity} for d in duplicates],
            )

        db.commit()

        # 5. Build chunk records
        chunks_data = [
            {
                "chunk_id":  c.chunk_id,
                "doc_id":    c.doc_id,
                "page_num":  c.page_num,
                "source":    c.source,
                "text":      c.text,
                "lang":      lang,
                "embedding": embeddings[i],
            }
            for i, c in enumerate(chunks)
        ]

        # 6. Push to Milvus then Elasticsearch
        insert_embeddings(chunks_data, drop_existing=clean)
        index_chunks(chunks_data, drop_existing=clean)

        # 7. Mark run complete + log audit event
        complete_pipeline_run(db, run, chunks_extracted=len(chunks), chunks_indexed=len(chunks))
        log_event(
            db,
            "ingested",
            doc_id=doc.doc_id,
            metadata={
                "minio_key":        minio_key,
                "chunks":           len(chunks),
                "language":         lang,
                "ocr_chunks":       sum(1 for c in chunks if c.source == "ocr"),
                "duplicates_found": len(duplicates),
                "duplicate_ids":    [d.doc_id for d in duplicates],
                "pii_detected":     bool(pii_matches),
                "pii_categories":   pii_categories,
                "sensitivity_set":  initial_sensitivity,
            },
        )

        # 8. Dispatch async LLM enrichment — runs after indexing, never blocks search
        from src.workers.document_enrichment import enrich_document_task
        enrich_document_task.delay(str(doc.doc_id), minio_key, chunk_texts)
        logger.info("Queued async enrichment for '%s'.", minio_key)

        logger.info("Indexed %d chunks for '%s' (lang=%s).", len(chunks), minio_key, lang)
        return {"minio_key": minio_key, "doc_id": str(doc.doc_id), "chunks": len(chunks)}

    except Exception as exc:
        if "run" in dir():
            fail_pipeline_run(db, run, str(exc))
            log_event(db, "ingest_failed", metadata={"minio_key": minio_key, "error": str(exc)})
        logger.exception("Pipeline failed for '%s': %s", minio_key, exc)
        raise

    finally:
        db.close()


PIPELINE_WORKERS = int(os.getenv("PIPELINE_WORKERS", "4"))


def run_pipeline(
    bucket: str = MINIO_BUCKET,
    clean: bool = False,
    prefix: Optional[str] = None,
    limit: Optional[int] = None,
    max_workers: int = PIPELINE_WORKERS,
) -> List[dict]:
    """Run the ingestion pipeline for supported documents in a MinIO bucket.

    Args:
        bucket: MinIO bucket to scan.
        clean:  Drop and recreate Milvus collection and ES index before ingesting.
        prefix: Optional MinIO object prefix/folder, e.g. ``evaluation_Ar/contract``.
        limit:  Optional maximum number of documents to process.

    Returns:
        List of per-document result dicts.
    """
    milvus_connect()
    client = _get_minio_client()

    SUPPORTED_EXTS = (".pdf", ".xlsx", ".txt")

    object_prefix = prefix.strip("/") if prefix else None
    objects = list(client.list_objects(bucket, prefix=object_prefix, recursive=True))
    target_objects = [o for o in objects if o.object_name.lower().endswith(SUPPORTED_EXTS)]
    if limit is not None:
        target_objects = target_objects[:limit]

    if not target_objects:
        logger.warning(
            "No supported files found in bucket '%s'%s.",
            bucket,
            f" with prefix '{object_prefix}'" if object_prefix else "",
        )
        return []

    logger.info(
        "Found %d file(s) in bucket '%s'%s%s.",
        len(target_objects),
        bucket,
        f" with prefix '{object_prefix}'" if object_prefix else "",
        f" (limit={limit})" if limit is not None else "",
    )

    # Pre-run clean (drop/recreate indexes) is done once before the pool starts.
    # Only the first document would have triggered it in the old sequential loop;
    # we replicate that by handling it explicitly here.
    if clean:
        from src.data.vector_store.milvus_adapter import ensure_collection
        from src.data.search.elasticsearch_adapter import ensure_index
        ensure_collection(drop_existing=True)
        ensure_index(drop_existing=True)

        # Also clear registry rows for the docs we're about to re-ingest so the
        # exact-duplicate hash check doesn't reject every doc on the second run.
        from src.data.relational.models import Document as RegistryDocument
        target_keys = [o.object_name for o in target_objects]
        clean_db = SessionLocal()
        try:
            deleted = (
                clean_db.query(RegistryDocument)
                .filter(RegistryDocument.minio_key.in_(target_keys))
                .delete(synchronize_session=False)
            )
            clean_db.commit()
            logger.info("Clean: removed %d existing registry row(s) for target docs.", deleted)
        finally:
            clean_db.close()

    def _download_and_process(obj) -> dict:
        response = client.get_object(bucket, obj.object_name)
        try:
            file_bytes = response.read()
        finally:
            response.close()
            response.release_conn()
        return process_document(
            obj.object_name,
            file_bytes,
            clean=False,   # index cleanup already done above
            file_size_bytes=obj.size,
        )

    results: List[dict] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_download_and_process, obj): obj for obj in target_objects}
        for future in as_completed(futures):
            obj = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                logger.error("Pipeline failed for '%s': %s", obj.object_name, exc)
                results.append({"minio_key": obj.object_name, "doc_id": None, "chunks": 0})

    total_chunks = sum(r["chunks"] for r in results)
    logger.info("Pipeline complete. %d documents, %d total chunks.", len(results), total_chunks)
    return results
