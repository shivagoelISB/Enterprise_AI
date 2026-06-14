"""EvaluationRunner — apply multiple strategies to benchmarks, score, rank, and log."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import yaml

from src.services.chunking.base import ChunkingConfig
from src.services.chunking.models import Chunk
from src.services.chunking.orchestrator import ChunkingOrchestrator
from src.services.evaluation.metrics import (
    governance_traceability,
    operational_metrics,
    rag_usefulness,
    retrieval_quality,
    structural_quality,
)
from src.services.evaluation.models import (
    BenchmarkRecord,
    DimensionScores,
    MetricValue,
    StrategyScorecard,
)

logger = logging.getLogger(__name__)

_DEFAULT_WEIGHTS_PATH = Path(__file__).resolve().parents[3] / "config" / "evaluation_weights.yaml"


class EvaluationRunner:
    """Compare chunking strategies on a benchmark dataset."""

    def __init__(
        self,
        strategies: list[str] | None = None,
        weights_path: str | Path | None = None,
        weights_override: dict[str, float] | None = None,
    ):
        self.strategies = strategies or [
            "legal", "report", "spreadsheet", "slides", "meeting", "fallback_token",
        ]
        self.weights = self._load_weights(weights_path or _DEFAULT_WEIGHTS_PATH, weights_override)

    # ── public API ───────────────────────────────────────────────────

    def run(self, benchmarks: list[BenchmarkRecord]) -> list[StrategyScorecard]:
        """Evaluate all strategies on *benchmarks* and return ranked scorecards."""
        scorecards: list[StrategyScorecard] = []

        for strategy_name in self.strategies:
            logger.info("Evaluating strategy: %s", strategy_name)
            all_chunks: list[Chunk] = []
            all_queries = []
            total_elapsed = 0.0

            orchestrator = ChunkingOrchestrator()

            for bench in benchmarks:
                try:
                    result = orchestrator.process(bench.document, strategy_name=strategy_name)
                except Exception:
                    # Strategy may not be suited for this doc type — skip
                    logger.debug("Strategy %s failed on %s — skipping", strategy_name, bench.doc_id)
                    continue
                all_chunks.extend(result.chunks)
                all_queries.extend(bench.queries)
                total_elapsed += result.elapsed_ms

            if not all_chunks:
                logger.warning("Strategy %s produced no chunks — skipping", strategy_name)
                continue

            scorecard = self._score_strategy(
                strategy_name, all_chunks, all_queries, total_elapsed,
            )
            scorecards.append(scorecard)

        # Rank
        scorecards.sort(key=lambda s: s.weighted_score, reverse=True)
        for rank, sc in enumerate(scorecards, 1):
            sc.rank = rank

        return scorecards

    # ── scoring ──────────────────────────────────────────────────────

    def _score_strategy(
        self,
        name: str,
        chunks: list[Chunk],
        queries: list,
        elapsed_ms: float,
    ) -> StrategyScorecard:
        struct = structural_quality(chunks)
        retrieval = retrieval_quality(chunks, queries)
        rag = rag_usefulness(chunks, queries)
        gov = governance_traceability(chunks)
        ops = operational_metrics(chunks, elapsed_ms)

        # Normalise each dimension to 0–1
        dim = DimensionScores(
            structural_quality=self._normalise_structural(struct),
            retrieval_quality=self._normalise_retrieval(retrieval),
            rag_usefulness=self._normalise_rag(rag),
            governance_traceability=self._normalise_governance(gov),
            operational_efficiency=self._normalise_operational(ops, chunks),
        )

        weighted = (
            dim.structural_quality * self.weights.get("structural_quality", 0.20)
            + dim.retrieval_quality * self.weights.get("retrieval_quality", 0.35)
            + dim.rag_usefulness * self.weights.get("rag_usefulness", 0.20)
            + dim.governance_traceability * self.weights.get("governance_traceability", 0.15)
            + dim.operational_efficiency * self.weights.get("operational_efficiency", 0.10)
        )

        metrics = [
            MetricValue(k, v) for d in [struct, retrieval, rag, gov, ops] for k, v in d.items()
        ]

        return StrategyScorecard(
            strategy_name=name,
            dimension_scores=dim,
            weighted_score=weighted,
            metrics=metrics,
        )

    # ── dimension normalisers ────────────────────────────────────────

    @staticmethod
    def _normalise_structural(m: dict) -> float:
        if not m:
            return 0.0
        # Prefer: low pct_small, low pct_large, high sentence breaks, low missing metadata
        score = 1.0
        score -= m.get("pct_small_chunks", 0) * 0.3
        score -= m.get("pct_large_chunks", 0) * 0.3
        score -= m.get("pct_missing_metadata", 0) * 0.2
        score += m.get("pct_sentence_breaks", 0) * 0.2 - 0.1  # bonus if > 50%
        return max(0.0, min(1.0, score))

    @staticmethod
    def _normalise_retrieval(m: dict) -> float:
        if not m:
            return 0.0
        # Average of retrieval metrics (all already 0–1)
        vals = [v for v in m.values() if isinstance(v, (int, float))]
        return sum(vals) / len(vals) if vals else 0.0

    @staticmethod
    def _normalise_rag(m: dict) -> float:
        if not m:
            return 0.0
        vals = list(m.values())
        return sum(vals) / len(vals) if vals else 0.0

    @staticmethod
    def _normalise_governance(m: dict) -> float:
        if not m:
            return 0.0
        vals = list(m.values())
        return sum(vals) / len(vals) if vals else 0.0

    @staticmethod
    def _normalise_operational(m: dict, chunks: list) -> float:
        if not m:
            return 0.0
        # Lower embedding calls per chunk is better (normalise against total)
        # Faster processing is better
        # Simple heuristic: score = 1 - (time_per_chunk / 100ms)
        n = len(chunks)
        if n == 0:
            return 0.0
        time_per_chunk = m.get("average_processing_time_ms_per_doc", 0) / max(n, 1)
        return max(0.0, min(1.0, 1.0 - time_per_chunk / 100.0))

    # ── config ───────────────────────────────────────────────────────

    @staticmethod
    def _load_weights(path: str | Path, override: dict | None) -> dict[str, float]:
        if override:
            return override
        path = Path(path)
        if path.exists():
            with open(path) as f:
                data = yaml.safe_load(f) or {}
                return data.get("weights", {})
        return {
            "retrieval_quality": 0.35,
            "structural_quality": 0.20,
            "rag_usefulness": 0.20,
            "governance_traceability": 0.15,
            "operational_efficiency": 0.10,
        }
