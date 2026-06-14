"""Compliance and retention policy routes."""

import logging
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from src.api.schemas.query import DocumentRetentionSchema, RetentionPolicySchema
from src.data.relational.database import get_db
from src.data.relational.models import Document, DocumentRetention, RetentionPolicy

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/compliance", tags=["Compliance"])


@router.get("/retention/policies", response_model=List[RetentionPolicySchema])
def list_retention_policies(db: Session = Depends(get_db)) -> List[RetentionPolicySchema]:
    """List all configured retention policies."""
    policies = db.query(RetentionPolicy).order_by(RetentionPolicy.policy_name).all()
    return [
        RetentionPolicySchema(
            policy_id=str(p.policy_id),
            policy_name=p.policy_name,
            description=p.description,
            retention_days=p.retention_days,
            applicable_types=p.applicable_types or [],
            sensitivity_levels=p.sensitivity_levels or [],
            auto_apply=p.auto_apply,
        )
        for p in policies
    ]


@router.get("/retention/documents", response_model=List[DocumentRetentionSchema])
def list_document_retentions(
    expiring_within_days: Optional[int] = None,
    db: Session = Depends(get_db),
) -> List[DocumentRetentionSchema]:
    """List all document retention records, optionally filtered to those expiring soon."""
    from datetime import date, timedelta

    q = (
        db.query(DocumentRetention, RetentionPolicy)
        .join(RetentionPolicy, DocumentRetention.policy_id == RetentionPolicy.policy_id)
    )
    if expiring_within_days is not None:
        cutoff = date.today() + timedelta(days=expiring_within_days)
        q = q.filter(
            DocumentRetention.expiry_date != None,
            DocumentRetention.expiry_date <= cutoff,
        )
    rows = q.order_by(DocumentRetention.expiry_date).all()
    return [
        DocumentRetentionSchema(
            id=str(r.id),
            doc_id=str(r.doc_id),
            policy_id=str(r.policy_id),
            policy_name=p.policy_name,
            retention_days=p.retention_days,
            applied_at=r.applied_at.isoformat(),
            expiry_date=r.expiry_date.isoformat() if r.expiry_date else None,
            disposal_date=r.disposal_date.isoformat() if r.disposal_date else None,
        )
        for r, p in rows
    ]


@router.get("/retention/documents/{doc_id}", response_model=DocumentRetentionSchema)
def get_document_retention(doc_id: str, db: Session = Depends(get_db)) -> DocumentRetentionSchema:
    """Get the retention record for a specific document."""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid doc_id format")

    row = (
        db.query(DocumentRetention, RetentionPolicy)
        .join(RetentionPolicy, DocumentRetention.policy_id == RetentionPolicy.policy_id)
        .filter(DocumentRetention.doc_id == uid)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="No retention record found for this document")

    r, p = row
    return DocumentRetentionSchema(
        id=str(r.id),
        doc_id=str(r.doc_id),
        policy_id=str(r.policy_id),
        policy_name=p.policy_name,
        retention_days=p.retention_days,
        applied_at=r.applied_at.isoformat(),
        expiry_date=r.expiry_date.isoformat() if r.expiry_date else None,
        disposal_date=r.disposal_date.isoformat() if r.disposal_date else None,
    )


@router.post("/retention/backfill")
def backfill_retention(db: Session = Depends(get_db)) -> dict:
    """Assign retention policies to all documents that don't have one yet."""
    from src.services.elibrary.compliance_tagger import backfill_untagged
    tagged = backfill_untagged(db)
    return {"tagged": tagged, "message": f"Assigned retention policies to {tagged} document(s)."}
