"""RAG query routes."""

import json
import logging
import re
import uuid
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import Optional

from src.api.middleware.auth import allowed_sensitivity_levels, get_current_user
from src.api.schemas.query import LineageEdgeSchema, QueryRequest, QueryResponse, SourceCitationSchema
from src.data.relational.database import get_db
from src.data.relational.models import Document
from src.data.repositories.meeting_repository import get_accessible_meeting_ids
from src.services.llm.ollama_adapter import active_model, check_availability, stream
from src.services.pii.scanner import contains_pii, redact as pii_redact
from src.services.rag.lineage import load_lineage_for_query
from src.services.rag.pipeline import ask, ask_stream, _build_context, _build_citations, _PROMPT_TEMPLATE
from src.services.rag.prompt_builder import build_system_prompt
from src.services.rag.retriever import retrieve
from src.observability.metrics import SAFETY_CHECKS, SAFETY_FLAGS, SAFETY_SCORE, QUERY_REQUESTS

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/query", tags=["Query"])

# ---------------------------------------------------------------------------
# Input safety guardrail
# ---------------------------------------------------------------------------
_HARMFUL_PATTERNS = re.compile(
    r"\b(bomb|exploit|hack|malware|ransomware|suicide|self.harm|weapon)\b",
    re.IGNORECASE,
)


def _safety_check(text: str) -> tuple[bool, float]:
    """Return (is_safe, score). Score 0=safe, 1=unsafe.

    Uses the central PII scanner for PII detection so patterns stay in sync
    with output redaction.
    """
    score = 0.0
    if _HARMFUL_PATTERNS.search(text):
        SAFETY_FLAGS.labels(category="harmful").inc()
        score = max(score, 0.9)
    if contains_pii(text):
        SAFETY_FLAGS.labels(category="pii").inc()
        score = max(score, 0.7)
    is_safe = score < 0.5
    SAFETY_SCORE.observe(score)
    SAFETY_CHECKS.labels(result="allowed" if is_safe else "blocked").inc()
    return is_safe, score


def _normal_search_mode(value: str | None) -> str:
    return "lineage" if value == "lineage" else "hybrid"


def _lineage_schema(edge) -> LineageEdgeSchema:
    return LineageEdgeSchema(
        source_asset_type=edge.source_asset_type,
        source_asset_id=edge.source_asset_id,
        source_title=edge.source_title,
        target_asset_type=edge.target_asset_type,
        target_asset_id=edge.target_asset_id,
        target_title=edge.target_title,
        relationship_type=edge.relationship_type,
        composite_relationship_score=edge.composite_relationship_score,
        evidence_confidence_score=edge.evidence_confidence_score,
        semantic_similarity_score=edge.semantic_similarity_score,
        cooccurrence_score=edge.cooccurrence_score,
        relationship_type_weight=edge.relationship_type_weight,
        context_match_score=edge.context_match_score,
        evidence_text=edge.evidence_text,
    )


def _redact_response(answer: str) -> str:
    """Scan the LLM answer for PII and redact any matches."""
    clean, matches = pii_redact(answer)
    if matches:
        categories = ", ".join(sorted({m.category for m in matches}))
        logger.warning(
            "PII detected in LLM response — redacted %d match(es): %s",
            len(matches),
            categories,
        )
        for m in matches:
            SAFETY_FLAGS.labels(category=f"pii_output_{m.category}").inc()
    return clean


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _allowed_document_identifiers(db: Session, visible_levels: set[str]) -> set[str]:
    """Return all indexed document identifiers visible to the current role.

    Older document indexes used minio_key/title as chunk doc_id. Newer pipeline
    runs use the Postgres UUID. Include all three identifiers so RBAC filtering
    remains strict while supporting existing indexed data.
    """
    rows = (
        db.query(Document.doc_id, Document.minio_key, Document.title)
        .filter(
            Document.is_active == True,
            Document.sensitivity_level.in_(visible_levels),
        )
        .all()
    )
    identifiers: set[str] = set()
    for doc_id, minio_key, title in rows:
        identifiers.add(str(doc_id))
        if minio_key:
            identifiers.add(str(minio_key))
        if title:
            identifiers.add(str(title))
    return identifiers


@router.post("/", response_model=QueryResponse)
async def query(
    request: QueryRequest,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_current_user),
) -> QueryResponse:
    """Ask a question and get a full RAG response."""
    QUERY_REQUESTS.labels(endpoint="sync").inc()

    # --- Input gate ---
    is_safe, _ = _safety_check(request.question)
    if not is_safe:
        raise HTTPException(status_code=400, detail="Query blocked by safety guardrails.")

    role = current_user.get("role") if current_user else "general"
    is_executive = role == "executive"
    visible_levels = allowed_sensitivity_levels(role)
    # NOTE: chunks store doc_id = MinIO object key (filename), not the registry UUID,
    # so RBAC must be evaluated in MinIO-key space to intersect with retrieved hits.
    allowed_doc_ids = {
        r.minio_key
        for r in db.query(Document.minio_key).filter(
            Document.is_active == True,
            Document.sensitivity_level.in_(visible_levels),
            Document.minio_key.isnot(None),
            Document.minio_key != "",
        ).all()
    }
    allowed_doc_ids = _allowed_document_identifiers(db, visible_levels)
    user_id_for_meetings = uuid.UUID(current_user["sub"]) if current_user else None
    allowed_meeting_ids = (
        get_accessible_meeting_ids(db, user_id_for_meetings, is_executive)
        if user_id_for_meetings else set()
    )

    # --- RAG + LLM ---
    response = ask(
        request.question,
        top_k=request.top_k,
        allowed_doc_ids=allowed_doc_ids,
        allowed_meeting_ids=allowed_meeting_ids,
        role=role,
        session_id=request.session_id,
        conversation_id=request.conversation_id,
        model=request.model,
        search_mode=_normal_search_mode(request.search_mode),
    )

    # --- Output gate: redact PII from the LLM answer before it leaves the API ---
    clean_answer = _redact_response(response.answer)

    return QueryResponse(
        question=response.question,
        answer=clean_answer,
        sources=[
            SourceCitationSchema(
                doc_id=s.doc_id,
                page_num=s.page_num,
                source=s.source,
                combined_score=s.combined_score,
                excerpt=s.excerpt,
                source_type=s.source_type,
                meeting_id=s.meeting_id,
                speaker_label=s.speaker_label,
                start_time_ms=s.start_time_ms,
                end_time_ms=s.end_time_ms,
            )
            for s in response.sources
        ],
        lineage=[_lineage_schema(edge) for edge in response.lineage],
        chunks_used=response.chunks_used,
        model=request.model or active_model(),
    )


@router.post("/stream")
async def query_stream(
    request: QueryRequest,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream answer tokens via SSE.

    The full LLM response is buffered before delivery so PII can be scanned
    and redacted. The redacted text is then re-streamed word-by-word to
    preserve the streaming UX. Sources are emitted before tokens.
    """

    role = current_user.get("role") if current_user else "general"
    is_executive = role == "executive"
    visible_levels = allowed_sensitivity_levels(role)
    # NOTE: chunks store doc_id = MinIO object key (filename), not the registry UUID,
    # so RBAC must be evaluated in MinIO-key space to intersect with retrieved hits.
    allowed_doc_ids = {
        r.minio_key
        for r in db.query(Document.minio_key).filter(
            Document.is_active == True,
            Document.sensitivity_level.in_(visible_levels),
            Document.minio_key.isnot(None),
            Document.minio_key != "",
        ).all()
    }
    user_id_for_meetings = uuid.UUID(current_user["sub"]) if current_user else None
    allowed_meeting_ids = (
        get_accessible_meeting_ids(db, user_id_for_meetings, is_executive)
        if user_id_for_meetings else set()
    )
    """Stream answer tokens via SSE, with a sources event emitted before tokens."""

    role = current_user.get("role") if current_user else "general"
    is_executive = role == "executive"
    visible_levels = allowed_sensitivity_levels(role)
    allowed_doc_ids = _allowed_document_identifiers(db, visible_levels)
    user_id_for_meetings = uuid.UUID(current_user["sub"]) if current_user else None
    allowed_meeting_ids = (
        get_accessible_meeting_ids(db, user_id_for_meetings, is_executive)
        if user_id_for_meetings else set()
    )

    def generate():
        try:
            QUERY_REQUESTS.labels(endpoint="stream").inc()

            # --- Input gate ---
            is_safe, _ = _safety_check(request.question)
            if not is_safe:
                yield f"data: {json.dumps({'type': 'error', 'content': 'Query blocked by safety guardrails.'})}\n\n"
                return

            if not check_availability(model=request.model):
                yield f"data: {json.dumps({'type': 'error', 'content': 'LLM not available'})}\n\n"
                return

            chunks = retrieve(request.question, top_k=request.top_k, allowed_doc_ids=allowed_doc_ids, allowed_meeting_ids=allowed_meeting_ids)
            if not chunks:
                if _normal_search_mode(request.search_mode) != "lineage":
                    yield f"data: {json.dumps({'type': 'token', 'content': 'No relevant documents found.'})}\n\n"
                    return
                lineage = [_lineage_schema(edge).model_dump() for edge in load_lineage_for_query(request.question)]
                if not lineage:
                    yield f"data: {json.dumps({'type': 'token', 'content': 'No relevant documents found.'})}\n\n"
                    return
                yield f"data: {json.dumps({'type': 'sources', 'content': []})}\n\n"
                yield f"data: {json.dumps({'type': 'lineage', 'content': lineage})}\n\n"
            else:
                citations = [
                    {'doc_id': c.doc_id, 'page_num': c.page_num + 1, 'source': c.source,
                     'combined_score': c.combined_score, 'excerpt': c.text[:200].replace('\n', ' '),
                     'source_type': c.source_type, 'meeting_id': c.meeting_id,
                     'speaker_label': c.speaker_label, 'start_time_ms': c.start_time_ms,
                     'end_time_ms': c.end_time_ms}
                    for c in chunks
                ]
                yield f"data: {json.dumps({'type': 'sources', 'content': citations})}\n\n"
                if _normal_search_mode(request.search_mode) == "lineage":
                    lineage = [_lineage_schema(edge).model_dump() for edge in load_lineage_for_query(request.question, [c.doc_id for c in chunks])]
                    yield f"data: {json.dumps({'type': 'lineage', 'content': lineage})}\n\n"

            # Buffer the full LLM response so we can scan it before delivery
            tokens: list[str] = []
            # Delegate to ask_stream() — carries full observability (spans + structured log)
            for token in ask_stream(
                request.question,
                top_k=request.top_k,
                allowed_doc_ids=allowed_doc_ids,
                allowed_meeting_ids=allowed_meeting_ids,
                role=role,
                session_id=request.session_id,
                conversation_id=request.conversation_id,
                model=request.model,
                search_mode=_normal_search_mode(request.search_mode),
            ):
                tokens.append(token)

            # --- Output gate: redact PII from the complete response ---
            full_response = "".join(tokens)
            clean_response = _redact_response(full_response)

            # Re-stream the clean response word-by-word to preserve streaming UX
            import re as _re
            for piece in _re.findall(r"\S+|\s+", clean_response):
                yield f"data: {json.dumps({'type': 'token', 'content': piece})}\n\n"

        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'content': str(exc)})}\n\n"
        finally:
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
