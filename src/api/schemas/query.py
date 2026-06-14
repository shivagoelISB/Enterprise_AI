from pydantic import BaseModel, Field
from typing import List, Literal, Optional


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    role: Optional[Literal["executive", "analyst", "compliance", "it_admin", "general"]] = None
    session_id: Optional[str] = Field(default=None, max_length=128)
    conversation_id: Optional[str] = Field(default=None, max_length=128)
    model: Optional[str] = Field(default=None, max_length=100)
    question: str
    top_k: int = 5
    role: Optional[str] = None            # executive | analyst | compliance | it_admin | general
    session_id: Optional[str] = None      # browser session — groups all queries in one visit
    conversation_id: Optional[str] = None # chat thread — groups a multi-turn exchange
    model: Optional[str] = None           # Ollama model id; falls back to LLM_MODEL env when None
    search_mode: str = "hybrid"           # hybrid | lineage


class SourceCitationSchema(BaseModel):
    doc_id: str
    page_num: int
    source: str
    combined_score: float
    excerpt: str
    source_type: str = "document"
    meeting_id: Optional[str] = None
    speaker_label: Optional[str] = None
    start_time_ms: Optional[int] = None
    end_time_ms: Optional[int] = None


class LineageEdgeSchema(BaseModel):
    source_asset_type: str
    source_asset_id: str
    source_title: str
    target_asset_type: str
    target_asset_id: str
    target_title: str
    relationship_type: str
    composite_relationship_score: Optional[float] = None
    evidence_confidence_score: Optional[float] = None
    semantic_similarity_score: Optional[float] = None
    cooccurrence_score: Optional[float] = None
    relationship_type_weight: Optional[float] = None
    context_match_score: Optional[float] = None
    evidence_text: Optional[str] = None


class QueryResponse(BaseModel):
    question: str
    answer: str
    sources: List[SourceCitationSchema]
    lineage: List[LineageEdgeSchema] = []
    chunks_used: int
    model: Optional[str]


class DocumentSchema(BaseModel):
    doc_id: str
    title: str
    minio_key: Optional[str]
    language: Optional[str]
    mime_type: Optional[str]
    file_size_bytes: Optional[int]
    is_active: bool
    # E-Library enrichment fields
    doc_type: Optional[str] = None
    brief_summary: Optional[str] = None
    keywords: Optional[List[str]] = None
    entities: Optional[List[str]] = None
    sensitivity_level: Optional[str] = None
    content_hash: Optional[str] = None


class RetentionPolicySchema(BaseModel):
    policy_id: str
    policy_name: str
    description: Optional[str]
    retention_days: int
    applicable_types: List[str]
    sensitivity_levels: List[str]
    auto_apply: bool


class DocumentRetentionSchema(BaseModel):
    id: str
    doc_id: str
    policy_id: str
    policy_name: str
    retention_days: int
    applied_at: str
    expiry_date: Optional[str]
    disposal_date: Optional[str]


class DuplicateMatchSchema(BaseModel):
    doc_id: str
    title: str
    match_type: str
    similarity: float
