"""Compliance tagging service — auto-assigns retention policies to documents.

Matching logic (in priority order):
  1. Exact match on both doc_type AND sensitivity_level
  2. Match on doc_type only (any sensitivity_level)
  3. Match on sensitivity_level only (any doc_type)
  4. Fallback: 'standard_internal' policy (always present from seed data)

If a document already has a document_retention row the existing record is kept
unless force=True is passed.
"""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import and_, any_
from sqlalchemy.orm import Session

from src.data.relational.models import Document, DocumentRetention, RetentionPolicy

logger = logging.getLogger(__name__)


def _pick_policy(
    db: Session, doc_type: Optional[str], sensitivity_level: Optional[str]
) -> Optional[RetentionPolicy]:
    """Return the best-matching auto-apply retention policy."""
    candidates = (
        db.query(RetentionPolicy)
        .filter(RetentionPolicy.auto_apply == True)
        .all()
    )
    if not candidates:
        return None

    def _score(p: RetentionPolicy) -> int:
        type_match = doc_type and doc_type in (p.applicable_types or [])
        sens_match = sensitivity_level and sensitivity_level in (p.sensitivity_levels or [])
        if type_match and sens_match:
            return 3
        if type_match:
            return 2
        if sens_match:
            return 1
        return 0

    scored = sorted(candidates, key=_score, reverse=True)
    best = scored[0]
    if _score(best) == 0:
        # No field match — try the generic 'standard_internal' fallback
        fallback = next((p for p in candidates if p.policy_name == "standard_internal"), None)
        return fallback or best
    return best


def _compute_expiry(applied_at: datetime, retention_days: int) -> Optional[date]:
    if retention_days == 0:
        return None  # permanent
    return (applied_at + timedelta(days=retention_days)).date()


def tag_document(
    db: Session,
    doc_id: UUID,
    doc_type: Optional[str] = None,
    sensitivity_level: Optional[str] = None,
    force: bool = False,
) -> Optional[DocumentRetention]:
    """Assign (or update) a retention policy for a document.

    Returns the DocumentRetention row, or None if no policy matched.
    """
    existing = db.query(DocumentRetention).filter_by(doc_id=doc_id).first()
    if existing and not force:
        logger.debug("Document %s already has retention policy — skipping.", doc_id)
        return existing

    policy = _pick_policy(db, doc_type, sensitivity_level)
    if policy is None:
        logger.warning("No retention policy found for doc_id=%s type=%s sens=%s", doc_id, doc_type, sensitivity_level)
        return None

    now = datetime.now(timezone.utc)
    expiry = _compute_expiry(now, policy.retention_days)

    if existing and force:
        existing.policy_id = policy.policy_id
        existing.applied_at = now
        existing.expiry_date = expiry
        existing.disposal_date = None
        db.flush()
        logger.info(
            "Retention policy updated for doc %s → %s (expiry=%s)",
            doc_id, policy.policy_name, expiry,
        )
        return existing

    retention = DocumentRetention(
        doc_id=doc_id,
        policy_id=policy.policy_id,
        applied_at=now,
        expiry_date=expiry,
    )
    db.add(retention)
    db.flush()
    logger.info(
        "Retention policy assigned to doc %s → %s (expiry=%s)",
        doc_id, policy.policy_name, expiry,
    )
    return retention


def tag_document_safe(
    db: Session,
    doc_id: UUID,
    doc_type: Optional[str] = None,
    sensitivity_level: Optional[str] = None,
) -> None:
    """tag_document wrapped with exception handling — never raises."""
    try:
        tag_document(db, doc_id, doc_type, sensitivity_level)
    except Exception as exc:
        logger.warning("Compliance tagging failed for doc %s: %s", doc_id, exc)


def backfill_untagged(db: Session) -> int:
    """Tag all documents that have no retention record yet. Returns count tagged."""
    subq = db.query(DocumentRetention.doc_id)
    docs = (
        db.query(Document)
        .filter(
            Document.is_active == True,
            Document.doc_id.not_in(subq),
        )
        .all()
    )
    tagged = 0
    for doc in docs:
        result = tag_document_safe(db, doc.doc_id, doc.doc_type, doc.sensitivity_level)
        tagged += 1
    if tagged:
        db.commit()
        logger.info("Backfill: tagged %d documents with retention policies.", tagged)
    return tagged
