"""SQLAlchemy models and helpers for persisting evaluation results to PostgreSQL."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from src.services.evaluation.models import MetricValue, StrategyScorecard

logger = logging.getLogger(__name__)

EvalBase = declarative_base()


# ── tables ───────────────────────────────────────────────────────────

class ChunkingRun(EvalBase):
    __tablename__ = "chunking_runs"

    run_id = Column(String(64), primary_key=True, default=lambda: uuid4().hex[:16])
    run_timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    strategy_name = Column(String(128), nullable=False)
    strategy_version = Column(String(32), default="1.0")
    config_json = Column(JSON, default=dict)
    notes = Column(Text, default="")


class ChunkingMetric(EvalBase):
    __tablename__ = "chunking_metrics"

    metric_id = Column(String(64), primary_key=True, default=lambda: uuid4().hex[:16])
    run_id = Column(String(64), nullable=False, index=True)
    metric_name = Column(String(128), nullable=False)
    metric_value = Column(Float, nullable=False)
    doc_type = Column(String(64), default="")
    source_type = Column(String(64), default="")


class ChunkValidationResult(EvalBase):
    __tablename__ = "chunk_validation_results"

    validation_id = Column(String(64), primary_key=True, default=lambda: uuid4().hex[:16])
    run_id = Column(String(64), nullable=False, index=True)
    doc_id = Column(String(128), nullable=False)
    chunk_id = Column(String(256), default="")
    check_name = Column(String(128), nullable=False)
    passed = Column(Boolean, nullable=False)
    severity = Column(String(32), default="warning")
    details_json = Column(JSON, default=dict)


class ChunkingScorecard(EvalBase):
    __tablename__ = "chunking_scorecards"

    scorecard_id = Column(String(64), primary_key=True, default=lambda: uuid4().hex[:16])
    run_id = Column(String(64), nullable=False, index=True)
    strategy_name = Column(String(128), nullable=False)
    weighted_score = Column(Float, nullable=False)
    rank = Column(Integer, nullable=False)


# ── database helpers ─────────────────────────────────────────────────

def get_eval_engine(database_url: str | None = None):
    import os
    url = database_url or os.getenv(
        "DATABASE_URL",
        "postgresql://aiuser:devpassword@localhost:5432/enterprise_ai",
    )
    return create_engine(url, pool_pre_ping=True)


def create_eval_tables(database_url: str | None = None):
    """Create evaluation tables if they don't exist."""
    engine = get_eval_engine(database_url)
    EvalBase.metadata.create_all(engine)
    logger.info("Evaluation tables created / verified")
    return engine


def get_eval_session(database_url: str | None = None) -> Session:
    engine = get_eval_engine(database_url)
    return sessionmaker(bind=engine)()


# ── write helpers ────────────────────────────────────────────────────

def log_run(
    session: Session,
    strategy_name: str,
    config: dict[str, Any],
    notes: str = "",
) -> str:
    """Insert a chunking_runs row and return run_id."""
    run = ChunkingRun(
        strategy_name=strategy_name,
        config_json=config,
        notes=notes,
    )
    session.add(run)
    session.flush()
    return run.run_id


def log_metrics(session: Session, run_id: str, metrics: list[MetricValue]):
    for m in metrics:
        session.add(ChunkingMetric(
            run_id=run_id,
            metric_name=m.name,
            metric_value=m.value,
            doc_type=m.doc_type,
            source_type=m.source_type,
        ))
    session.flush()


def log_validation(session: Session, run_id: str, doc_id: str, checks: list[dict]):
    for check in checks:
        session.add(ChunkValidationResult(
            run_id=run_id,
            doc_id=doc_id,
            check_name=check["check_name"],
            passed=check["passed"],
            severity=check.get("severity", "warning"),
            details_json={"details": check.get("details", "")},
        ))
    session.flush()


def log_scorecard(session: Session, run_id: str, scorecard: StrategyScorecard):
    session.add(ChunkingScorecard(
        run_id=run_id,
        strategy_name=scorecard.strategy_name,
        weighted_score=scorecard.weighted_score,
        rank=scorecard.rank,
    ))
    session.flush()


# ── query helpers ────────────────────────────────────────────────────

def recent_runs(session: Session, limit: int = 10) -> list[ChunkingRun]:
    return (
        session.query(ChunkingRun)
        .order_by(ChunkingRun.run_timestamp.desc())
        .limit(limit)
        .all()
    )
