"""Data models for the evaluation framework."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class BenchmarkQuery:
    """A query with known-relevant chunk or document IDs for retrieval eval."""
    query_id: str
    text: str
    expected_doc_ids: list[str] = field(default_factory=list)
    expected_chunk_ids: list[str] = field(default_factory=list)
    ideal_chunk_boundaries: list[tuple[int, int]] = field(default_factory=list)
    expected_citations: list[str] = field(default_factory=list)


@dataclass
class BenchmarkRecord:
    """One document in the benchmark dataset, with its evaluation queries."""
    doc_id: str
    document: Any           # chunking.models.Document
    queries: list[BenchmarkQuery] = field(default_factory=list)


@dataclass
class MetricValue:
    """A single named metric with its computed value."""
    name: str
    value: float
    doc_type: str = ""
    source_type: str = ""


@dataclass
class DimensionScores:
    """Scores for one evaluation dimension."""
    structural_quality: float = 0.0
    retrieval_quality: float = 0.0
    rag_usefulness: float = 0.0
    governance_traceability: float = 0.0
    operational_efficiency: float = 0.0


@dataclass
class StrategyScorecard:
    """Final scorecard for one chunking strategy."""
    strategy_name: str
    dimension_scores: DimensionScores = field(default_factory=DimensionScores)
    weighted_score: float = 0.0
    rank: int = 0
    metrics: list[MetricValue] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
