#!/usr/bin/env python3
"""Populate asset_lineage edges between evaluation meetings and documents.

Examples:
    python scripts/populate_asset_lineage.py \
      --document-prefix evaluation_En \
      --meeting-prefix evaluation_meetings \
      --limit-documents 20 \
      --limit-meetings 20

    python scripts/populate_asset_lineage.py \
      --document-prefix evaluation_Ar/run_20260501 \
      --meeting-prefix evaluation_meetings/run_20260501 \
      --semantic-threshold 0.75 \
      --dry-run

The script uses:
  - sample_docs_for_evaluation and sample_meetings_for_evaluation as source catalogs
  - MinIO object text extraction for documents
  - meeting full_transcript from Postgres
  - sentence-transformer embeddings for semantic similarity and context match
  - GLiNER NER for shared entity co-occurrence
  - an OpenAI-compatible local LLM endpoint for relationship_type and confidence
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    select,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.orm import Session, sessionmaker

try:
    from minio import Minio
except ModuleNotFoundError:
    Minio = None

try:
    from openai import OpenAI
except ModuleNotFoundError:
    OpenAI = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.knowledge_graph_builder import (  # noqa: E402
    configure_gliner_model,
    extract_entities,
    extract_text,
    minio_download_path,
)
from scripts.asset_lineage_relationships import (  # noqa: E402
    RELATIONSHIP_TYPES,
    infer_asset_relationship_from_text,
    normalize_relationship_type,
    relationship_type_weight as get_relationship_type_weight,
)

load_dotenv()

LOGGER = logging.getLogger("populate_asset_lineage")
PROMPT_VERSION = "asset_lineage_relationship_v1"

metadata = MetaData()

sample_docs_for_evaluation = Table(
    "sample_docs_for_evaluation",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("minio_bucket", String(255), nullable=False),
    Column("minio_key", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("document_type", String(50), nullable=False),
    Column("sensitivity_level", String(50), nullable=False),
    Column("domain", String(100), nullable=False),
    Column("evaluation_document_tag", String(100), nullable=False),
    Column("topic", Text, nullable=False),
    Column("language", String(10), nullable=False),
    Column("page_count", Integer, nullable=False),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    Column("model_name", String(128), nullable=False),
    Column("run_id", Text),
    Column("noise_level", String(20)),
    Column("english_mix_ratio", Float),
    Column("noise_profile", JSONB),
    Column("gold_entities", JSONB),
    Column("gold_keywords", JSONB),
    Column("gold_summary", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("is_active", Boolean, nullable=False),
)

sample_meetings_for_evaluation = Table(
    "sample_meetings_for_evaluation",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("minio_bucket", Text, nullable=False),
    Column("minio_key", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("meeting_title", Text, nullable=False),
    Column("meeting_type", Text, nullable=False),
    Column("language", Text, nullable=False),
    Column("duration_minutes", Integer, nullable=False),
    Column("speaker_count", Integer, nullable=False),
    Column("speakers", JSONB, nullable=False),
    Column("transcript_segments", JSONB, nullable=False),
    Column("full_transcript", Text, nullable=False),
    Column("gold_summary", Text),
    Column("gold_decisions", JSONB),
    Column("gold_action_items", JSONB),
    Column("gold_open_questions", JSONB),
    Column("noise_level", Text),
    Column("noise_profile", JSONB),
    Column("model_name", Text, nullable=False),
    Column("prompt_version", Text),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("is_active", Boolean, nullable=False),
)

asset_lineage = Table(
    "asset_lineage",
    metadata,
    Column("source_asset_type", Text, nullable=False),
    Column("source_asset_id", Text, nullable=False),
    Column("target_asset_type", Text, nullable=False),
    Column("target_asset_id", Text, nullable=False),
    Column("relationship_type", Text, nullable=False),
    Column("composite_relationship_score", Float),
    Column("evidence_confidence_score", Float),
    Column("semantic_similarity_score", Float),
    Column("cooccurrence_count", Integer),
    Column("cooccurrence_score", Float),
    Column("relationship_type_weight", Float),
    Column("context_match_score", Float),
    Column("evidence_text", Text),
    Column("evidence_source", Text),
    Column("extraction_method", Text),
    Column("extraction_model", Text),
    Column("extraction_version", Text),
    Column("properties", JSONB),
    Column("updated_at", DateTime(timezone=True)),
    UniqueConstraint(
        "source_asset_type",
        "source_asset_id",
        "target_asset_type",
        "target_asset_id",
        "relationship_type",
        name="uq_asset_lineage_edge",
    ),
)


@dataclass
class Asset:
    asset_type: str
    asset_id: str
    minio_bucket: str
    minio_key: str
    title: str
    text: str
    context_text: str
    metadata: dict[str, Any]
    entities: set[str] | None = None
    embedding: list[float] | None = None
    context_embedding: list[float] | None = None


@dataclass(frozen=True)
class RelationshipDecision:
    relationship_type: str
    confidence: float
    evidence_text: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Populate asset_lineage from meeting/document semantic matches.")
    parser.add_argument("--document-prefix", required=True, help="MinIO prefix/folder for document source rows.")
    parser.add_argument("--meeting-prefix", required=True, help="MinIO prefix/folder for meeting source rows.")
    parser.add_argument("--bucket", default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"))
    parser.add_argument("--database-url", default=default_database_url())
    parser.add_argument("--minio-endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"))
    parser.add_argument("--minio-access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--minio-secure", action="store_true")
    parser.add_argument("--semantic-threshold", type=float, default=0.70)
    parser.add_argument("--limit-documents", type=int, default=None)
    parser.add_argument("--limit-meetings", type=int, default=None)
    parser.add_argument("--max-pairs", type=int, default=None)
    parser.add_argument("--max-text-chars", type=int, default=12000)
    parser.add_argument("--max-llm-chars", type=int, default=3500)
    parser.add_argument("--llm-model", default=os.getenv("ASSET_LINEAGE_LLM_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b")))
    parser.add_argument("--llm-base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--llm-timeout", type=int, default=int(os.getenv("LLM_TIMEOUT", "180")))
    parser.add_argument("--llm-temperature", type=float, default=0.0)
    parser.add_argument("--skip-llm", action="store_true", help="Use heuristic relationship labels and confidence.")
    parser.add_argument("--embedding-model", default=os.getenv("EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2"))
    parser.add_argument("--gliner-model", default=os.getenv("GLINER_MULTI_MODEL", os.getenv("GLINER_MODEL", "models/urchade/gliner_multi-v2.1")))
    parser.add_argument("--gliner-local-files-only", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--dry-run", action="store_true", help="Compute and print candidate edges without inserting.")
    return parser.parse_args()


def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def openai_base_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/v1") else f"{trimmed}/v1"


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    return sessionmaker(bind=engine)()


def get_minio_client(args: argparse.Namespace) -> Any:
    if Minio is None:
        raise RuntimeError("The 'minio' package is required to download document objects.")
    return Minio(
        args.minio_endpoint,
        access_key=args.minio_access_key,
        secret_key=args.minio_secret_key,
        secure=args.minio_secure,
    )


def prefix_filter(column: Any, prefix: str) -> Any:
    normalized = prefix.strip()
    return column.like(f"{normalized}%")


def fetch_document_rows(session: Session, args: argparse.Namespace) -> list[dict[str, Any]]:
    conditions = [
        sample_docs_for_evaluation.c.minio_bucket == args.bucket,
        prefix_filter(sample_docs_for_evaluation.c.minio_key, args.document_prefix),
    ]
    if "is_active" in sample_docs_for_evaluation.c:
        conditions.append(sample_docs_for_evaluation.c.is_active.is_(True))
    query = (
        select(sample_docs_for_evaluation)
        .where(*conditions)
        .order_by(sample_docs_for_evaluation.c.minio_key)
    )
    if args.limit_documents:
        query = query.limit(args.limit_documents)
    return [dict(row._mapping) for row in session.execute(query)]


def fetch_meeting_rows(session: Session, args: argparse.Namespace) -> list[dict[str, Any]]:
    conditions = [
        sample_meetings_for_evaluation.c.minio_bucket == args.bucket,
        prefix_filter(sample_meetings_for_evaluation.c.minio_key, args.meeting_prefix),
    ]
    if "is_active" in sample_meetings_for_evaluation.c:
        conditions.append(sample_meetings_for_evaluation.c.is_active.is_(True))
    query = (
        select(sample_meetings_for_evaluation)
        .where(*conditions)
        .order_by(sample_meetings_for_evaluation.c.minio_key)
    )
    if args.limit_meetings:
        query = query.limit(args.limit_meetings)
    return [dict(row._mapping) for row in session.execute(query)]


def load_documents(rows: list[dict[str, Any]], args: argparse.Namespace) -> list[Asset]:
    client = get_minio_client(args)
    assets: list[Asset] = []
    with tempfile.TemporaryDirectory(prefix="asset-lineage-docs-") as raw_dir:
        download_dir = Path(raw_dir)
        for row in rows:
            key = str(row["minio_key"])
            destination = minio_download_path(download_dir, key)
            destination.parent.mkdir(parents=True, exist_ok=True)
            LOGGER.info("Downloading document: %s/%s", args.bucket, key)
            client.fget_object(args.bucket, key, str(destination))
            try:
                text = extract_text(str(destination))
            except Exception as exc:
                LOGGER.warning("Skipping document %s; text extraction failed: %s", key, exc)
                continue
            if not text.strip():
                LOGGER.warning("Skipping document %s; no text extracted.", key)
                continue
            metadata_payload = {
                "minio_key": key,
                "file_name": row.get("file_name"),
                "document_type": row.get("document_type"),
                "sensitivity_level": row.get("sensitivity_level"),
                "domain": row.get("domain"),
                "topic": row.get("topic"),
                "language": row.get("language"),
                "run_id": row.get("run_id"),
                "gold_keywords": row.get("gold_keywords") or [],
            }
            assets.append(
                Asset(
                    asset_type="document",
                    asset_id=str(row["id"]),
                    minio_bucket=str(row["minio_bucket"]),
                    minio_key=key,
                    title=str(row.get("file_name") or key.rsplit("/", 1)[-1]),
                    text=clip_text(text, args.max_text_chars),
                    context_text=document_context(row, text),
                    metadata=metadata_payload,
                )
            )
    return assets


def load_meetings(rows: list[dict[str, Any]], args: argparse.Namespace) -> list[Asset]:
    assets: list[Asset] = []
    for row in rows:
        text = str(row.get("full_transcript") or "")
        if not text.strip():
            LOGGER.warning("Skipping meeting %s; full_transcript is empty.", row.get("id"))
            continue
        metadata_payload = {
            "minio_key": row.get("minio_key"),
            "file_name": row.get("file_name"),
            "meeting_title": row.get("meeting_title"),
            "meeting_type": row.get("meeting_type"),
            "language": row.get("language"),
            "run_id": row.get("run_id"),
            "gold_decisions": row.get("gold_decisions") or [],
            "gold_action_items": row.get("gold_action_items") or [],
        }
        assets.append(
            Asset(
                asset_type="meeting",
                asset_id=str(row["id"]),
                minio_bucket=str(row["minio_bucket"]),
                minio_key=str(row["minio_key"]),
                title=str(row.get("meeting_title") or row.get("file_name") or row["id"]),
                text=clip_text(text, args.max_text_chars),
                context_text=meeting_context(row),
                metadata=metadata_payload,
            )
        )
    return assets


def document_context(row: dict[str, Any], text: str) -> str:
    parts = [
        row.get("file_name"),
        row.get("document_type"),
        row.get("domain"),
        row.get("topic"),
        row.get("gold_summary"),
        " ".join(str(item) for item in (row.get("gold_keywords") or [])[:20]),
        clip_text(text, 1800),
    ]
    return "\n".join(str(part) for part in parts if part)


def meeting_context(row: dict[str, Any]) -> str:
    parts = [
        row.get("meeting_title"),
        row.get("meeting_type"),
        row.get("gold_summary"),
        json.dumps(row.get("gold_decisions") or [], ensure_ascii=False),
        json.dumps(row.get("gold_action_items") or [], ensure_ascii=False),
    ]
    return "\n".join(str(part) for part in parts if part)


def clip_text(value: str, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", value).strip()
    return text[:max_chars]


def embed_assets(assets: list[Asset], embedding_model: str) -> None:
    os.environ["EMBEDDING_MODEL"] = embedding_model
    from src.services.embeddings.embedder import embed_texts

    texts = [asset.text for asset in assets] + [asset.context_text for asset in assets]
    vectors = embed_texts(texts)
    asset_vectors = vectors[: len(assets)]
    context_vectors = vectors[len(assets) :]
    for asset, embedding, context_embedding in zip(assets, asset_vectors, context_vectors):
        asset.embedding = [float(value) for value in embedding]
        asset.context_embedding = [float(value) for value in context_embedding]


def cosine_similarity(left: list[float] | None, right: list[float] | None) -> float:
    if left is None or right is None or len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return clamp01((dot / (left_norm * right_norm) + 1.0) / 2.0)


def extract_asset_entities(assets: list[Asset], args: argparse.Namespace) -> None:
    configure_gliner_model(args.gliner_model, args.gliner_local_files_only)
    for asset in assets:
        try:
            entities = extract_entities(asset.text)
        except Exception as exc:
            LOGGER.warning("NER failed for %s %s: %s", asset.asset_type, asset.asset_id, exc)
            entities = []
        asset.entities = {normalize_entity(entity.get("text", "")) for entity in entities}
        asset.entities.discard("")


def normalize_entity(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def cooccurrence_signals(meeting: Asset, document: Asset) -> tuple[int, float, list[str]]:
    meeting_entities = meeting.entities or set()
    document_entities = document.entities or set()
    shared = sorted(meeting_entities & document_entities)
    count = len(shared)
    score = clamp01(math.log1p(count) / math.log1p(20))
    return count, score, shared[:25]


def get_llm_client(args: argparse.Namespace) -> Any:
    if OpenAI is None:
        raise RuntimeError("The 'openai' package is required unless --skip-llm is set.")
    return OpenAI(
        base_url=openai_base_url(args.llm_base_url),
        api_key=os.getenv("OPENAI_API_KEY", "ollama"),
        timeout=args.llm_timeout,
    )


def decide_relationship(
    client: Any,
    args: argparse.Namespace,
    meeting: Asset,
    document: Asset,
    semantic_similarity: float,
    context_match_score: float,
    cooccurrence_count: int,
    shared_entities: list[str],
) -> RelationshipDecision:
    if args.skip_llm:
        return heuristic_relationship(meeting, document, semantic_similarity, context_match_score, cooccurrence_count)

    prompt = build_relationship_prompt(
        meeting,
        document,
        semantic_similarity,
        context_match_score,
        cooccurrence_count,
        shared_entities,
        args.max_llm_chars,
    )
    response = client.chat.completions.create(
        model=args.llm_model,
        temperature=args.llm_temperature,
        max_tokens=500,
        messages=[
            {
                "role": "system",
                "content": (
                    "You label enterprise asset lineage edges. "
                    "Return strict JSON only, with calibrated confidence between 0 and 1."
                ),
            },
            {"role": "user", "content": prompt},
        ],
    )
    raw = response.choices[0].message.content or "{}"
    payload = parse_json_object(raw)
    relationship_type = normalize_relationship_type(payload.get("relationship_type"))
    confidence = clamp01(float(payload.get("confidence", 0.0)))
    evidence_text = clip_text(str(payload.get("evidence_text") or ""), 1200)
    if not evidence_text:
        evidence_text = (
            f"Semantic similarity {semantic_similarity:.3f}; "
            f"context match {context_match_score:.3f}; "
            f"{cooccurrence_count} shared NER entities."
        )
    return RelationshipDecision(relationship_type, confidence, evidence_text)


def build_relationship_prompt(
    meeting: Asset,
    document: Asset,
    semantic_similarity: float,
    context_match_score: float,
    cooccurrence_count: int,
    shared_entities: list[str],
    max_chars: int,
) -> str:
    allowed = ", ".join(sorted(RELATIONSHIP_TYPES))
    return f"""\
Choose the best relationship_type for a source meeting -> target document edge.

Allowed relationship_type values:
{allowed}

Scoring context:
- semantic_similarity_score: {semantic_similarity:.4f}
- context_match_score: {context_match_score:.4f}
- cooccurrence_count from shared NER: {cooccurrence_count}
- shared NER examples: {", ".join(shared_entities[:15]) or "none"}

Return strict JSON only:
{{
  "relationship_type": "one allowed value",
  "confidence": 0.0,
  "evidence_text": "brief evidence supporting the relationship"
}}

Guidance:
- Prefer the strongest specific relationship supported by the text. Do not use related_to when reviewed,
  discussed, references, requested_creation, approved, rejected, follow_up_for, evidence_for, or derived_from applies.
- Use requested_creation when the meeting asks for a new document or brief.
- Use discussed when the meeting talks about the document or its content.
- Use reviewed when the meeting evaluates, audits, or reviews the document.
- Use approved or rejected only when the meeting explicitly accepts or rejects the document.
- Use references when the document is merely cited.
- Use related_to or co_occurs_with for weaker indirect links.

Meeting metadata:
{json.dumps(meeting.metadata, ensure_ascii=False, default=str)}

Document metadata:
{json.dumps(document.metadata, ensure_ascii=False, default=str)}

Meeting excerpt:
{meeting.text[:max_chars]}

Document excerpt:
{document.text[:max_chars]}
"""


def parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", raw.strip())
    cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        payload = json.loads(cleaned[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("LLM response JSON must be an object.")
    return payload


def heuristic_relationship(
    meeting: Asset,
    document: Asset,
    semantic_similarity: float,
    context_match_score: float,
    cooccurrence_count: int,
) -> RelationshipDecision:
    evidence_source = "\n".join(
        [
            meeting.title,
            document.title,
            meeting.context_text,
            document.context_text,
            meeting.text[:1800],
        ]
    )
    relationship_type = infer_asset_relationship_from_text(evidence_source)
    if semantic_similarity >= 0.86 and context_match_score >= 0.80:
        confidence = 0.74
    elif semantic_similarity >= 0.80 and cooccurrence_count >= 4:
        confidence = 0.68
    elif cooccurrence_count >= 6:
        confidence = 0.60
    else:
        confidence = 0.52
    evidence = (
        f"Heuristic {relationship_type} edge from semantic similarity {semantic_similarity:.3f}, "
        f"context match {context_match_score:.3f}, and {cooccurrence_count} shared NER entities."
    )
    return RelationshipDecision(relationship_type, confidence, evidence)


def composite_score(
    *,
    evidence_confidence_score: float,
    semantic_similarity_score: float,
    cooccurrence_score: float,
    relationship_type_weight: float,
    context_match_score: float,
) -> float:
    return clamp01(
        0.50 * semantic_similarity_score
        + 0.25 * context_match_score
        + 0.15 * relationship_type_weight
        + 0.10 * evidence_confidence_score
    )


def clamp01(value: float) -> float:
    if math.isnan(value) or math.isinf(value):
        return 0.0
    return max(0.0, min(1.0, value))


def build_lineage_row(
    *,
    meeting: Asset,
    document: Asset,
    decision: RelationshipDecision,
    semantic_similarity_score: float,
    context_match_score: float,
    cooccurrence_count: int,
    cooccurrence_score: float,
    shared_entities: list[str],
    args: argparse.Namespace,
) -> dict[str, Any]:
    relationship_type_weight = get_relationship_type_weight(decision.relationship_type)
    composite_relationship_score = composite_score(
        evidence_confidence_score=decision.confidence,
        semantic_similarity_score=semantic_similarity_score,
        cooccurrence_score=cooccurrence_score,
        relationship_type_weight=relationship_type_weight,
        context_match_score=context_match_score,
    )
    return {
        "source_asset_type": "meeting",
        "source_asset_id": meeting.asset_id,
        "target_asset_type": "document",
        "target_asset_id": document.asset_id,
        "relationship_type": decision.relationship_type,
        "composite_relationship_score": round(composite_relationship_score, 6),
        "evidence_confidence_score": round(decision.confidence, 6),
        "semantic_similarity_score": round(semantic_similarity_score, 6),
        "cooccurrence_count": cooccurrence_count,
        "cooccurrence_score": round(cooccurrence_score, 6),
        "relationship_type_weight": relationship_type_weight,
        "context_match_score": round(context_match_score, 6),
        "evidence_text": decision.evidence_text,
        "evidence_source": "llm_relationship_classifier" if not args.skip_llm else "heuristic_relationship_classifier",
        "extraction_method": "semantic_similarity_ner_llm" if not args.skip_llm else "semantic_similarity_ner_heuristic",
        "extraction_model": args.llm_model if not args.skip_llm else None,
        "extraction_version": PROMPT_VERSION,
        "properties": {
            "document_minio_key": document.minio_key,
            "meeting_minio_key": meeting.minio_key,
            "document_title": document.title,
            "meeting_title": meeting.title,
            "semantic_threshold": args.semantic_threshold,
            "embedding_model": args.embedding_model,
            "ner_model": args.gliner_model,
            "shared_entities": shared_entities,
            "composite_weights": {
                "evidence_confidence_score": 0.25,
                "semantic_similarity_score": 0.35,
                "cooccurrence_score": 0.15,
                "relationship_type_weight": 0.15,
                "context_match_score": 0.10,
            },
        },
        "updated_at": datetime.now(timezone.utc),
    }


def upsert_lineage_row(session: Session, row: dict[str, Any]) -> None:
    statement = insert(asset_lineage).values(**row)
    updates = {
        column.name: statement.excluded[column.name]
        for column in asset_lineage.columns
        if column.name
        not in {
            "source_asset_type",
            "source_asset_id",
            "target_asset_type",
            "target_asset_id",
            "relationship_type",
        }
    }
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_asset_lineage_edge",
            set_=updates,
        )
    )


def print_edge(row: dict[str, Any]) -> None:
    print(
        " | ".join(
            [
                f"{row['source_asset_type']}:{row['source_asset_id']}",
                row["relationship_type"],
                f"{row['target_asset_type']}:{row['target_asset_id']}",
                f"semantic={row['semantic_similarity_score']:.3f}",
                f"confidence={row['evidence_confidence_score']:.3f}",
                f"cooccurrence={row['cooccurrence_count']}",
                f"context={row['context_match_score']:.3f}",
                f"composite={row['composite_relationship_score']:.3f}",
            ]
        )
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")
    args = parse_args()

    session = get_session(args.database_url)
    try:
        document_rows = fetch_document_rows(session, args)
        meeting_rows = fetch_meeting_rows(session, args)
        LOGGER.info("Fetched %d document rows and %d meeting rows.", len(document_rows), len(meeting_rows))
        if not document_rows or not meeting_rows:
            LOGGER.warning("No candidate rows found. Check --document-prefix, --meeting-prefix, and --bucket.")
            return 0

        documents = load_documents(document_rows, args)
        meetings = load_meetings(meeting_rows, args)
        LOGGER.info("Loaded %d documents and %d meetings with text.", len(documents), len(meetings))
        if not documents or not meetings:
            return 0

        LOGGER.info("Embedding assets with model: %s", args.embedding_model)
        embed_assets([*meetings, *documents], args.embedding_model)

        LOGGER.info("Extracting NER entities with GLiNER model: %s", args.gliner_model)
        extract_asset_entities([*meetings, *documents], args)

        llm_client = None if args.skip_llm else get_llm_client(args)
        inserted = 0
        skipped_low_similarity = 0
        evaluated = 0
        started = time.perf_counter()

        for meeting in meetings:
            for document in documents:
                if args.max_pairs is not None and evaluated >= args.max_pairs:
                    break
                evaluated += 1
                semantic_score = cosine_similarity(meeting.embedding, document.embedding)
                if semantic_score < args.semantic_threshold:
                    skipped_low_similarity += 1
                    continue

                context_score = cosine_similarity(meeting.context_embedding, document.context_embedding)
                co_count, co_score, shared_entities = cooccurrence_signals(meeting, document)
                try:
                    decision = decide_relationship(
                        llm_client,
                        args,
                        meeting,
                        document,
                        semantic_score,
                        context_score,
                        co_count,
                        shared_entities,
                    )
                except Exception as exc:
                    LOGGER.warning(
                        "Skipping pair meeting=%s document=%s; relationship classification failed: %s",
                        meeting.asset_id,
                        document.asset_id,
                        exc,
                    )
                    continue

                row = build_lineage_row(
                    meeting=meeting,
                    document=document,
                    decision=decision,
                    semantic_similarity_score=semantic_score,
                    context_match_score=context_score,
                    cooccurrence_count=co_count,
                    cooccurrence_score=co_score,
                    shared_entities=shared_entities,
                    args=args,
                )
                print_edge(row)
                if not args.dry_run:
                    upsert_lineage_row(session, row)
                    inserted += 1
            if args.max_pairs is not None and evaluated >= args.max_pairs:
                break

        if not args.dry_run:
            session.commit()
        elapsed = time.perf_counter() - started
        action = "Would upsert" if args.dry_run else "Upserted"
        LOGGER.info(
            "%s %d lineage rows. Evaluated %d pairs; skipped %d below threshold %.2f. Elapsed %.1fs.",
            action,
            inserted if not args.dry_run else evaluated - skipped_low_similarity,
            evaluated,
            skipped_low_similarity,
            args.semantic_threshold,
            elapsed,
        )
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
