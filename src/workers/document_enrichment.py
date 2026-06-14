"""
Async document enrichment task.

Runs LLM classification + summarisation after a document is already indexed,
so the main pipeline (extract → embed → index) is never blocked by slow LLM calls.
"""

import logging
import os
import uuid

from src.services.tasks import celery_app

logger = logging.getLogger(__name__)

ENRICHMENT_ENABLED = os.getenv("ENRICHMENT_ENABLED", "true").lower() == "true"


@celery_app.task(
    name="pipeline.enrich_document",
    bind=True,
    max_retries=2,
    default_retry_delay=60,
    queue="enrichment",
    rate_limit="1/m",          # max 1 enrichment/min — keeps Ollama free for search queries
    soft_time_limit=300,       # give up after 5 min if LLM is unresponsive
)
def enrich_document_task(self, doc_id: str, minio_key: str, chunk_texts: list[str]) -> dict:
    """Enrich an already-indexed document with LLM classification and summarisation.

    Updates the Postgres document record in-place — no re-indexing needed.
    """
    from src.data.relational.database import SessionLocal
    from src.data.relational.models import Document
    from src.data.repositories.document_repository import log_event
    from src.services.elibrary.analyser import analyse_document
    from src.services.elibrary.compliance_tagger import tag_document_safe

    if not ENRICHMENT_ENABLED:
        logger.info("Enrichment disabled (ENRICHMENT_ENABLED=false) — skipping '%s'.", minio_key)
        return {"doc_id": doc_id, "status": "skipped"}

    logger.info("Enriching document '%s' (doc_id=%s)", minio_key, doc_id)
    db = SessionLocal()
    try:
        title = minio_key.rsplit("/", 1)[-1]

        enrichment = analyse_document(
            chunk_texts,
            filename=title,
            document_id=doc_id,
            minio_key=minio_key,
        )

        doc = db.query(Document).filter(Document.doc_id == uuid.UUID(doc_id)).first()
        if not doc:
            logger.warning("Document %s not found — skipping enrichment update.", doc_id)
            return {"doc_id": doc_id, "status": "not_found"}

        doc.doc_type = enrichment["doc_type"]
        doc.brief_summary = enrichment["brief_summary"]
        doc.keywords = enrichment["keywords"]
        doc.entities = enrichment["entities"]
        doc.sensitivity_level = enrichment["sensitivity_level"]
        db.commit()

        tag_document_safe(db, uuid.UUID(doc_id), enrichment["doc_type"], enrichment["sensitivity_level"])

        log_event(db, "enriched", doc_id=uuid.UUID(doc_id), metadata={
            "minio_key": minio_key,
            "doc_type": enrichment["doc_type"],
            "sensitivity": enrichment["sensitivity_level"],
            "keywords_count": len(enrichment["keywords"]),
            "summary_chars": len(enrichment["brief_summary"] or ""),
        })

        logger.info(
            "Enrichment complete for '%s': type=%s, sensitivity=%s",
            minio_key, enrichment["doc_type"], enrichment["sensitivity_level"],
        )
        return {"doc_id": doc_id, "status": "enriched", "doc_type": enrichment["doc_type"]}

    except Exception as exc:
        logger.exception("Enrichment failed for '%s': %s", minio_key, exc)
        raise self.retry(exc=exc)
    finally:
        db.close()
