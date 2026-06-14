"""Unit tests for the evaluation framework."""

from __future__ import annotations

import pytest

from src.services.chunking.models import Chunk, ChunkType
from src.services.evaluation.benchmark import build_benchmark_dataset
from src.services.evaluation.metrics import (
    governance_traceability,
    operational_metrics,
    rag_usefulness,
    retrieval_quality,
    structural_quality,
)
from src.services.evaluation.models import BenchmarkQuery, StrategyScorecard, DimensionScores
from src.services.evaluation.reporting import build_scorecard_table, export_csv
from src.services.evaluation.runner import EvaluationRunner


def _sample_chunks() -> list[Chunk]:
    return [
        Chunk(
            chunk_id="c1", doc_id="d1", chunk_type=ChunkType.CLAUSE,
            text="This is clause one about data protection. " * 5,
            token_count=50, language="en",
            start_offset=0, end_offset=200,
            clause_id="1", section_title="Definitions", page_no=1,
        ),
        Chunk(
            chunk_id="c2", doc_id="d1", chunk_type=ChunkType.CLAUSE,
            text="This is clause two about data retention. " * 5,
            token_count=50, language="en",
            start_offset=201, end_offset=400,
            clause_id="2", section_title="Scope", page_no=1,
        ),
        Chunk(
            chunk_id="c3", doc_id="d1", chunk_type=ChunkType.CLAUSE,
            text="Breach notification within 72 hours. " * 5,
            token_count=45, language="en",
            start_offset=401, end_offset=600,
            clause_id="3", section_title="Breach", page_no=2,
        ),
    ]


# ═══════════════════════════════════════════════════════════════════════
# Metric tests
# ═══════════════════════════════════════════════════════════════════════

class TestStructuralQuality:
    def test_returns_expected_keys(self):
        m = structural_quality(_sample_chunks())
        assert "chunk_count_per_doc" in m
        assert "avg_tokens_per_chunk" in m
        assert "pct_small_chunks" in m
        assert "pct_large_chunks" in m

    def test_empty_input(self):
        assert structural_quality([]) == {}

    def test_no_large_chunks(self):
        m = structural_quality(_sample_chunks(), max_tokens=600)
        assert m["pct_large_chunks"] == 0.0


class TestRetrievalQuality:
    def test_with_queries(self):
        chunks = _sample_chunks()
        queries = [
            BenchmarkQuery(
                query_id="q1",
                text="breach notification",
                expected_chunk_ids=["c3"],
            ),
        ]
        m = retrieval_quality(chunks, queries, k=3)
        assert "recall@3" in m
        assert "mrr" in m

    def test_empty_queries(self):
        assert retrieval_quality(_sample_chunks(), []) == {}

    def test_hit_rate_range(self):
        chunks = _sample_chunks()
        queries = [
            BenchmarkQuery(query_id="q1", text="breach", expected_chunk_ids=["c3"]),
        ]
        m = retrieval_quality(chunks, queries, k=5)
        assert 0.0 <= m["hit_rate"] <= 1.0


class TestRagUsefulness:
    def test_returns_scores(self):
        m = rag_usefulness(_sample_chunks())
        assert "citation_traceability_score" in m
        assert 0.0 <= m["citation_traceability_score"] <= 1.0

    def test_self_containment(self):
        m = rag_usefulness(_sample_chunks())
        # All sample chunks have section_title or clause_id
        assert m["chunk_self_containment_score"] > 0


class TestGovernanceTraceability:
    def test_all_chunks_traced(self):
        m = governance_traceability(_sample_chunks())
        assert m["pct_chunks_with_doc_trace"] == 1.0

    def test_page_refs(self):
        m = governance_traceability(_sample_chunks())
        assert m["pct_chunks_with_page_or_time_ref"] == 1.0


class TestOperationalMetrics:
    def test_returns_counts(self):
        m = operational_metrics(_sample_chunks(), elapsed_ms=50.0)
        assert m["total_chunks_generated"] == 3.0
        assert m["estimated_embedding_calls"] == 3.0


# ═══════════════════════════════════════════════════════════════════════
# Benchmark tests
# ═══════════════════════════════════════════════════════════════════════

class TestBenchmark:
    def test_dataset_not_empty(self):
        dataset = build_benchmark_dataset()
        assert len(dataset) >= 5

    def test_all_records_have_doc(self):
        for rec in build_benchmark_dataset():
            assert rec.document is not None
            assert rec.doc_id

    def test_arabic_benchmark_present(self):
        dataset = build_benchmark_dataset()
        ar = [r for r in dataset if r.document.language == "ar"]
        assert len(ar) >= 1


# ═══════════════════════════════════════════════════════════════════════
# Runner tests
# ═══════════════════════════════════════════════════════════════════════

class TestEvaluationRunner:
    def test_produces_scorecards(self):
        benchmarks = build_benchmark_dataset()
        runner = EvaluationRunner(strategies=["fallback_token"])
        scorecards = runner.run(benchmarks)
        assert len(scorecards) >= 1

    def test_scorecards_ranked(self):
        benchmarks = build_benchmark_dataset()
        runner = EvaluationRunner(strategies=["fallback_token", "legal"])
        scorecards = runner.run(benchmarks)
        ranks = [s.rank for s in scorecards]
        assert sorted(ranks) == list(range(1, len(ranks) + 1))

    def test_weighted_score_in_range(self):
        benchmarks = build_benchmark_dataset()
        runner = EvaluationRunner(strategies=["fallback_token"])
        scorecards = runner.run(benchmarks)
        for sc in scorecards:
            assert 0.0 <= sc.weighted_score <= 1.0


# ═══════════════════════════════════════════════════════════════════════
# Reporting tests
# ═══════════════════════════════════════════════════════════════════════

class TestReporting:
    def test_build_table(self):
        sc = StrategyScorecard(
            strategy_name="test",
            dimension_scores=DimensionScores(0.8, 0.7, 0.6, 0.9, 0.5),
            weighted_score=0.72,
            rank=1,
        )
        rows = build_scorecard_table([sc])
        assert len(rows) == 1
        assert rows[0]["strategy"] == "test"

    def test_csv_export(self):
        sc = StrategyScorecard(
            strategy_name="test",
            dimension_scores=DimensionScores(0.8, 0.7, 0.6, 0.9, 0.5),
            weighted_score=0.72,
            rank=1,
        )
        csv_str = export_csv([sc])
        assert "strategy" in csv_str
        assert "test" in csv_str
