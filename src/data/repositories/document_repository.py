"""Document repository — CRUD, RBAC access checks, and pipeline tracking."""

import uuid
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.data.relational.models import Document, DocumentEvent, DocumentPipelineRun

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Document registry
# ---------------------------------------------------------------------------

def register_document(
    db: Session,
    *,
    minio_key: str,
    title: str,
    department: Optional[str] = None,
    tags: Optional[list] = None,
    file_size_bytes: Optional[int] = None,
    mime_type: Optional[str] = None,
    language: str = "en",
    collection_id: Optional[uuid.UUID] = None,
    # E-Library Phase 1
    doc_type: Optional[str] = None,
    brief_summary: Optional[str] = None,
    keywords: Optional[list] = None,
    entities: Optional[list] = None,
    content_hash: Optional[str] = None,
    sensitivity_level: str = "internal",
) -> Document:
    """Insert or update a document registry entry keyed by minio_key."""
    doc = db.query(Document).filter_by(minio_key=minio_key).first()

    if doc is None:
        doc_id = uuid.uuid5(
            uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8"),
            f"{title}::{minio_key}",
        )
        doc = Document(
            doc_id=doc_id,
            title=title,
            minio_key=minio_key,
            department=department,
            tags=tags or [],
            file_size_bytes=file_size_bytes,
            mime_type=mime_type,
            language=language,
            collection_id=collection_id,
            doc_type=doc_type,
            brief_summary=brief_summary,
            keywords=keywords or [],
            entities=entities or [],
            content_hash=content_hash,
            sensitivity_level=sensitivity_level,
        )
        db.add(doc)
        logger.info("Registered new document: %s (%s)", title, minio_key)
    else:
        doc.updated_at = datetime.now(timezone.utc)
        doc.language = language
        if file_size_bytes is not None:
            doc.file_size_bytes = file_size_bytes
        if doc_type is not None:
            doc.doc_type = doc_type
        if brief_summary is not None:
            doc.brief_summary = brief_summary
        if keywords is not None:
            doc.keywords = keywords
        if entities is not None:
            doc.entities = entities
        if content_hash is not None:
            doc.content_hash = content_hash
        doc.sensitivity_level = sensitivity_level
        logger.info("Updated existing document: %s (%s)", title, minio_key)

    db.commit()
    db.refresh(doc)
    return doc


def get_document_by_minio_key(db: Session, minio_key: str) -> Optional[Document]:
    return db.query(Document).filter_by(minio_key=minio_key).first()


# ---------------------------------------------------------------------------
# RBAC access check
# ---------------------------------------------------------------------------

def user_can_access(db: Session, user_id: uuid.UUID, doc_id: uuid.UUID) -> bool:
    """Return True if the user has effective access to the document.

    Uses the pre-computed materialized view for O(1) lookup.
    Superusers always have access (handled inside the view).
    """
    row = db.execute(
        text(
            "SELECT 1 FROM user_effective_doc_ids "
            "WHERE user_id = :uid AND doc_id = :did "
            "LIMIT 1"
        ),
        {"uid": user_id, "did": doc_id},
    ).fetchone()
    return row is not None


def list_accessible_docs(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Return all doc_ids the user can access."""
    rows = db.execute(
        text("SELECT doc_id FROM user_effective_doc_ids WHERE user_id = :uid"),
        {"uid": user_id},
    ).fetchall()
    return [r.doc_id for r in rows]


# ---------------------------------------------------------------------------
# Pipeline run tracking
# ---------------------------------------------------------------------------

def start_pipeline_run(db: Session, minio_key: str, doc_id: Optional[uuid.UUID] = None) -> DocumentPipelineRun:
    run = DocumentPipelineRun(
        minio_key=minio_key,
        doc_id=doc_id,
        status="processing",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def complete_pipeline_run(
    db: Session,
    run: DocumentPipelineRun,
    chunks_extracted: int,
    chunks_indexed: int,
) -> DocumentPipelineRun:
    run.status = "completed"
    run.chunks_extracted = chunks_extracted
    run.chunks_indexed = chunks_indexed
    run.completed_at = datetime.now(timezone.utc)
    db.commit()
    return run


def fail_pipeline_run(db: Session, run: DocumentPipelineRun, error: str) -> DocumentPipelineRun:
    run.status = "failed"
    run.error_message = error
    run.completed_at = datetime.now(timezone.utc)
    db.commit()
    return run


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------

def log_event(
    db: Session,
    event_type: str,
    *,
    doc_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
    metadata: Optional[dict] = None,
) -> DocumentEvent:
    """Append an immutable audit event."""
    event = DocumentEvent(
        doc_id=doc_id,
        user_id=user_id,
        event_type=event_type,
        event_metadata=metadata or {},
    )
    db.add(event)
    db.commit()
    return event


def get_document_history(db: Session, doc_id: uuid.UUID) -> list[DocumentEvent]:
    """Return all events for a document ordered by time."""
    return (
        db.query(DocumentEvent)
        .filter_by(doc_id=doc_id)
        .order_by(DocumentEvent.created_at)
        .all()
    )


def get_user_activity(db: Session, user_id: uuid.UUID, limit: int = 100) -> list[DocumentEvent]:
    """Return recent events for a user."""
    return (
        db.query(DocumentEvent)
        .filter_by(user_id=user_id)
        .order_by(DocumentEvent.created_at.desc())
        .limit(limit)
        .all()
    )
