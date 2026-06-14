"""Database helpers for classification evaluation runs."""

from __future__ import annotations

import os
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Session, sessionmaker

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

classification_eval_runs = Table(
    "classification_eval_runs",
    metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("run_name", Text),
    Column("dataset_name", Text, nullable=False, default="sample_docs_for_evaluation"),
    Column("model_name", Text, nullable=False),
    Column("prompt_version", Text),
    Column("pipeline_version", Text),
    Column("config", JSONB, nullable=False, default=dict),
    Column("status", Text, nullable=False, default="running"),
    Column("started_at", DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("completed_at", DateTime(timezone=True)),
    Column("error_message", Text),
)

classification_eval_results = Table(
    "classification_eval_results",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("run_id", UUID(as_uuid=True), ForeignKey("classification_eval_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("doc_id", Text),
    Column("minio_bucket", Text),
    Column("minio_key", Text),
    Column("file_name", Text),
    Column("language", Text),
    Column("source_generator_model", Text),
    Column("classifier_model_name", Text, nullable=False),
    Column("document_length_chars", Integer),
    Column("page_count", Integer),
    Column("file_size_bytes", BigInteger),
    Column("doc_type_pred", Text),
    Column("doc_type_actual", Text),
    Column("doc_type_correct", Boolean),
    Column("sensitivity_pred", Text),
    Column("sensitivity_actual", Text),
    Column("sensitivity_correct", Boolean),
    Column("entities_pred", JSONB),
    Column("entities_actual", JSONB),
    Column("entity_precision", Float),
    Column("entity_recall", Float),
    Column("entity_f1", Float),
    Column("entity_matches", JSONB),
    Column("keywords_pred", JSONB),
    Column("keywords_actual", JSONB),
    Column("keyword_k", Integer),
    Column("keyword_precision_at_k", Float),
    Column("keyword_recall_at_k", Float),
    Column("keyword_f1_at_k", Float),
    Column("keyword_jaccard", Float),
    Column("keyword_matches", JSONB),
    Column("summary_pred", Text),
    Column("summary_actual", Text),
    Column("summary_eval", JSONB),
    Column("summary_overall_score", Float),
    Column("summary_coverage_score", Float),
    Column("summary_no_hallucination_score", Float),
    Column("summary_sensitivity_compliance_score", Float),
    Column("summary_clarity_conciseness_score", Float),
    Column("summary_obligations_score", Float),
    Column("extraction_latency_ms", Integer),
    Column("summary_latency_ms", Integer),
    Column("raw_response", JSONB),
    Column("parsed_response", JSONB),
    Column("is_valid_json", Boolean),
    Column("parse_error", Text),
    Column("error_message", Text),
    Column("latency_ms", Integer),
    Column("created_at", DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)),
    Index("idx_classification_eval_results_run_id", "run_id"),
    Index("idx_classification_eval_results_language", "language"),
    Index("idx_classification_eval_results_classifier_model", "classifier_model_name"),
    Index("idx_classification_eval_results_doc_type_pair", "doc_type_actual", "doc_type_pred"),
    Index("idx_classification_eval_results_sensitivity_pair", "sensitivity_actual", "sensitivity_pred"),
)


def get_database_url(database_url: str | None = None) -> str:
    if database_url:
        return database_url
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]

    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def get_engine(database_url: str | None = None):
    return create_engine(get_database_url(database_url), pool_pre_ping=True)


def get_session(database_url: str | None = None) -> Session:
    return sessionmaker(bind=get_engine(database_url))()


def create_classification_eval_tables(database_url: str | None = None):
    engine = get_engine(database_url)
    metadata.create_all(
        engine,
        tables=[classification_eval_runs, classification_eval_results],
    )
    ensure_classification_eval_result_columns(engine)
    create_classification_eval_views(engine)
    return engine


def ensure_classification_eval_result_columns(engine) -> None:
    """Add extended evaluation columns to existing databases."""
    statements = [
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entities_pred JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entities_actual JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entity_precision DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entity_recall DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entity_f1 DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS entity_matches JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keywords_pred JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keywords_actual JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_k INTEGER",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_precision_at_k DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_recall_at_k DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_f1_at_k DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_jaccard DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS keyword_matches JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_pred TEXT",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_actual TEXT",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_eval JSONB",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_overall_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_coverage_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_no_hallucination_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_sensitivity_compliance_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_clarity_conciseness_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_obligations_score DOUBLE PRECISION",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS extraction_latency_ms INTEGER",
        "ALTER TABLE classification_eval_results ADD COLUMN IF NOT EXISTS summary_latency_ms INTEGER",
    ]
    with engine.begin() as conn:
        for statement in statements:
            conn.execute(text(statement))


def create_classification_eval_views(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP VIEW IF EXISTS classification_eval_language_summary"))
        conn.execute(text("DROP VIEW IF EXISTS classification_eval_run_summary"))
        conn.execute(text(_RUN_SUMMARY_VIEW_SQL))
        conn.execute(text(_LANGUAGE_SUMMARY_VIEW_SQL))


def create_run(
    session: Session,
    *,
    run_name: str | None,
    model_name: str,
    prompt_version: str | None,
    pipeline_version: str | None,
    config: dict[str, Any],
) -> uuid.UUID:
    run_id = uuid.uuid4()
    session.execute(
        classification_eval_runs.insert().values(
            run_id=run_id,
            run_name=run_name,
            dataset_name="sample_docs_for_evaluation",
            model_name=model_name,
            prompt_version=prompt_version,
            pipeline_version=pipeline_version,
            config=config,
            status="running",
        )
    )
    session.flush()
    return run_id


def finish_run(session: Session, run_id: uuid.UUID, status: str, error_message: str | None = None) -> None:
    session.execute(
        classification_eval_runs.update()
        .where(classification_eval_runs.c.run_id == run_id)
        .values(
            status=status,
            completed_at=datetime.now(timezone.utc),
            error_message=error_message,
        )
    )


def delete_runs_by_name(session: Session, run_name: str) -> int:
    result = session.execute(
        classification_eval_runs.delete().where(classification_eval_runs.c.run_name == run_name)
    )
    return result.rowcount or 0


_RUN_SUMMARY_VIEW_SQL = """
CREATE OR REPLACE VIEW classification_eval_run_summary AS
SELECT
    r.run_id,
    r.run_name,
    r.model_name,
    r.dataset_name,
    r.status,
    r.started_at,
    r.completed_at,
    COUNT(res.id)::INTEGER AS total_docs,
    AVG(CASE WHEN res.doc_type_correct IS TRUE THEN 1.0 WHEN res.doc_type_correct IS FALSE THEN 0.0 END) AS doc_type_accuracy,
    AVG(CASE WHEN res.sensitivity_correct IS TRUE THEN 1.0 WHEN res.sensitivity_correct IS FALSE THEN 0.0 END) AS sensitivity_accuracy,
    AVG(res.entity_precision) AS entity_precision,
    AVG(res.entity_recall) AS entity_recall,
    AVG(res.entity_f1) AS entity_f1,
    AVG(res.keyword_precision_at_k) AS keyword_precision_at_k,
    AVG(res.keyword_recall_at_k) AS keyword_recall_at_k,
    AVG(res.keyword_f1_at_k) AS keyword_f1_at_k,
    AVG(res.keyword_jaccard) AS keyword_jaccard,
    AVG(res.summary_overall_score) AS summary_overall_score,
    AVG(res.summary_coverage_score) AS summary_coverage_score,
    AVG(res.summary_no_hallucination_score) AS summary_no_hallucination_score,
    AVG(res.summary_sensitivity_compliance_score) AS summary_sensitivity_compliance_score,
    AVG(res.summary_clarity_conciseness_score) AS summary_clarity_conciseness_score,
    AVG(res.summary_obligations_score) AS summary_obligations_score,
    AVG(CASE WHEN res.is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN res.error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY res.latency_ms) AS latency_p50_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY res.latency_ms) AS latency_p95_ms
FROM classification_eval_runs r
LEFT JOIN classification_eval_results res ON res.run_id = r.run_id
GROUP BY r.run_id, r.run_name, r.model_name, r.dataset_name, r.status, r.started_at, r.completed_at
"""

_LANGUAGE_SUMMARY_VIEW_SQL = """
CREATE OR REPLACE VIEW classification_eval_language_summary AS
SELECT
    run_id,
    language,
    COUNT(id)::INTEGER AS total_docs,
    AVG(CASE WHEN doc_type_correct IS TRUE THEN 1.0 WHEN doc_type_correct IS FALSE THEN 0.0 END) AS doc_type_accuracy,
    AVG(CASE WHEN sensitivity_correct IS TRUE THEN 1.0 WHEN sensitivity_correct IS FALSE THEN 0.0 END) AS sensitivity_accuracy,
    AVG(entity_f1) AS entity_f1,
    AVG(keyword_f1_at_k) AS keyword_f1_at_k,
    AVG(keyword_jaccard) AS keyword_jaccard,
    AVG(summary_overall_score) AS summary_overall_score,
    AVG(CASE WHEN is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate
FROM classification_eval_results
GROUP BY run_id, language
"""
