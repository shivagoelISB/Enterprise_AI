"""Document management routes — listing, detail, and E-Library metadata."""

import logging
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.api.middleware.auth import allowed_sensitivity_levels, get_current_user
from src.api.schemas.query import (
    DocumentSchema,
    DocumentRetentionSchema,
    DuplicateMatchSchema,
    RetentionPolicySchema,
)
from src.data.relational.database import get_db
from src.data.relational.models import Document, DocumentRetention, RetentionPolicy

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["Documents"])


def _doc_to_schema(d: Document) -> DocumentSchema:
    return DocumentSchema(
        doc_id=str(d.doc_id),
        title=d.title,
        minio_key=d.minio_key,
        language=d.language,
        mime_type=d.mime_type,
        file_size_bytes=d.file_size_bytes,
        is_active=d.is_active,
        doc_type=d.doc_type,
        brief_summary=d.brief_summary,
        keywords=d.keywords or [],
        entities=d.entities or [],
        sensitivity_level=d.sensitivity_level,
        content_hash=d.content_hash,
    )


@router.get("/", response_model=List[DocumentSchema])
def list_documents(
    doc_type: Optional[str] = Query(None, description="Filter by doc_type"),
    sensitivity_level: Optional[str] = Query(None, description="Filter by sensitivity_level"),
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_current_user),
) -> List[DocumentSchema]:
    """List active documents. Sensitivity levels are filtered by the user's role."""
    role = current_user.get("role") if current_user else None
    visible_levels = allowed_sensitivity_levels(role)

    q = db.query(Document).filter(
        Document.is_active == True,
        Document.sensitivity_level.in_(visible_levels),
    )
    if doc_type:
        q = q.filter(Document.doc_type == doc_type)
    if sensitivity_level:
        # Honour the caller's filter only if their role allows that level
        if sensitivity_level in visible_levels:
            q = q.filter(Document.sensitivity_level == sensitivity_level)
        else:
            return []

    docs = q.order_by(Document.created_at.desc()).all()
    return [_doc_to_schema(d) for d in docs]


@router.get("/{doc_id}", response_model=DocumentSchema)
def get_document(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_current_user),
) -> DocumentSchema:
    """Get a single document. Returns 403 if the user's role cannot access this sensitivity level."""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid doc_id format")

    doc = db.query(Document).filter_by(doc_id=uid, is_active=True).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    role = current_user.get("role") if current_user else None
    if doc.sensitivity_level not in allowed_sensitivity_levels(role):
        raise HTTPException(status_code=403, detail="Access denied: insufficient role for this document's sensitivity level")

    return _doc_to_schema(doc)


@router.get("/{doc_id}/duplicates", response_model=List[DuplicateMatchSchema])
def get_document_duplicates(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_current_user),
) -> List[DuplicateMatchSchema]:
    """Run duplicate detection against the given document and return matches."""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid doc_id format")

    doc = db.query(Document).filter_by(doc_id=uid, is_active=True).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    role = current_user.get("role") if current_user else None
    if doc.sensitivity_level not in allowed_sensitivity_levels(role):
        raise HTTPException(status_code=403, detail="Access denied")

    from src.services.elibrary.deduplicator import find_duplicates
    matches = find_duplicates(doc.minio_key, doc.content_hash, db, exclude_doc_id=uid)
    return [
        DuplicateMatchSchema(
            doc_id=m.doc_id,
            title=m.title,
            match_type=m.match_type,
            similarity=m.similarity,
        )
        for m in matches
    ]


class TranslateRequest(BaseModel):
    text: str
    target_language: str  # "arabic" or "english"


class TranslateResponse(BaseModel):
    translated_text: str
    target_language: str


@router.post("/translate", response_model=TranslateResponse)
def translate_text(
    request: TranslateRequest,
    current_user: Optional[dict] = Depends(get_current_user),
) -> TranslateResponse:
    """Translate text to English or Arabic using the on-premise LLM."""
    target = request.target_language.lower().strip()
    if target not in {"arabic", "english"}:
        raise HTTPException(status_code=400, detail="target_language must be 'arabic' or 'english'")
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="text must not be empty")

    from src.services.llm.ollama_adapter import complete
    prompt = (
        f"Translate the following text to {target.capitalize()}. "
        f"Return ONLY the translated text with no explanation, no prefix, no quotes.\n\n"
        f"{request.text.strip()}"
    )
    try:
        translated = complete(prompt, system="You are a professional translator.", max_tokens=2048)
    except Exception as exc:
        logger.error("Translation failed: %s", exc)
        raise HTTPException(status_code=503, detail="Translation service unavailable")

    return TranslateResponse(translated_text=translated, target_language=target)
