#!/usr/bin/env python3
"""Compare legacy (word-window) vs smart (content-aware) chunking on real documents.

Reads files from the data/ folder, runs both chunking approaches,
computes evaluation metrics, and prints a side-by-side scorecard.

Usage:
    python run_chunking_comparison.py
    python run_chunking_comparison.py --csv results/comparison.csv
    python run_chunking_comparison.py --log-db
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent / "data"


def main():
    parser = argparse.ArgumentParser(description="Compare chunking strategies on real documents")
    parser.add_argument("--data-dir", type=str, default=str(DATA_DIR),
                        help="Directory containing documents to evaluate")
    parser.add_argument("--csv", type=str, default=None, help="Export CSV to this path")
    parser.add_argument("--log-db", action="store_true", help="Log results to PostgreSQL")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    files = sorted(
        f for f in data_dir.iterdir()
        if f.suffix.lower() in (".pdf", ".xlsx")
    )
    if not files:
        logger.error("No PDF/Excel files found in %s", data_dir)
        return

    logger.info("Found %d document(s) in %s", len(files), data_dir)

    # ── Run both strategies ──────────────────────────────────────────
    from src.services.chunking.adapter import extract_to_document
    from src.services.chunking.base import ChunkingConfig
    from src.services.chunking.models import Chunk, Document
    from src.services.chunking.orchestrator import ChunkingOrchestrator
    from src.services.chunking.fallback import FallbackTokenChunker
    from src.observability.batch_metrics import configure_batch_metrics
    from src.services.evaluation.metrics import (
        governance_traceability,
        operational_metrics,
        rag_usefulness,
        structural_quality,
    )

    # Legacy config: 500 words ≈ 665 tokens, 50 words overlap ≈ 10%
    legacy_config = ChunkingConfig(max_tokens=665, min_tokens=20, overlap_fraction=0.10)
    smart_orchestrator = ChunkingOrchestrator()

    legacy_all_chunks: list[Chunk] = []
    smart_all_chunks: list[Chunk] = []
    legacy_total_ms = 0.0
    smart_total_ms = 0.0
    doc_results: list[dict] = []
    batch_metrics = configure_batch_metrics("run_chunking_comparison.py", run_id=f"chunking-comparison-{int(time.time())}")

    try:
        for f in files:
            logger.info("Processing: %s", f.name)
            file_bytes = f.read_bytes()
            minio_key = f.name

            # Build Document from file
            try:
                document = extract_to_document(minio_key, file_bytes)
            except Exception as exc:
                batch_metrics.record_pipeline_document("error")
                logger.warning("Failed to extract %s: %s", f.name, exc)
                continue

            if not document.text.strip():
                batch_metrics.record_pipeline_document("no_text")
                logger.warning("No text extracted from %s — skipping", f.name)
                continue

            # Strategy 1: Legacy (fallback token chunker simulating word-window)
            t0 = time.perf_counter()
            legacy_chunker = FallbackTokenChunker(legacy_config)
            legacy_chunks = legacy_chunker.chunk(document)
            legacy_ms = (time.perf_counter() - t0) * 1000

            # Strategy 2: Smart (content-aware via orchestrator)
            smart_result = smart_orchestrator.process(document)
            smart_chunks = smart_result.chunks
            smart_ms = smart_result.elapsed_ms
            batch_metrics.record_evaluation_item("chunking_legacy", "success")
            batch_metrics.record_evaluation_item(f"chunking_{smart_result.strategy_name}", "success")

            legacy_all_chunks.extend(legacy_chunks)
            smart_all_chunks.extend(smart_chunks)
            legacy_total_ms += legacy_ms
            smart_total_ms += smart_ms

            doc_results.append({
                "file": f.name,
                "doc_type": document.doc_type.value,
                "language": document.language,
                "text_chars": len(document.text),
                "legacy_chunks": len(legacy_chunks),
                "smart_chunks": len(smart_chunks),
                "smart_strategy": smart_result.strategy_name,
                "smart_valid": smart_result.validation.passed,
            })
    finally:
        batch_metrics.push()

    if not doc_results:
        logger.error("No documents processed successfully")
        return

    # ── Print per-document summary ───────────────────────────────────
    print("\n" + "=" * 90)
    print("PER-DOCUMENT RESULTS")
    print("=" * 90)
    print(f"{'File':<55} {'Type':<13} {'Lang':<6} {'Legacy':<8} {'Smart':<8} {'Strategy':<15}")
    print("-" * 90)
    for r in doc_results:
        name = r["file"][:52] + "..." if len(r["file"]) > 55 else r["file"]
        print(f"{name:<55} {r['doc_type']:<13} {r['language']:<6} "
              f"{r['legacy_chunks']:<8} {r['smart_chunks']:<8} {r['smart_strategy']:<15}")

    print(f"\nTotal: {len(doc_results)} documents | "
          f"Legacy: {len(legacy_all_chunks)} chunks | "
          f"Smart: {len(smart_all_chunks)} chunks")

    # ── Compute metrics for both ─────────────────────────────────────
    legacy_struct = structural_quality(legacy_all_chunks)
    smart_struct = structural_quality(smart_all_chunks)

    legacy_rag = rag_usefulness(legacy_all_chunks)
    smart_rag = rag_usefulness(smart_all_chunks)

    legacy_gov = governance_traceability(legacy_all_chunks)
    smart_gov = governance_traceability(smart_all_chunks)

    legacy_ops = operational_metrics(legacy_all_chunks, legacy_total_ms)
    smart_ops = operational_metrics(smart_all_chunks, smart_total_ms)

    # ── Side-by-side scorecard ───────────────────────────────────────
    print("\n" + "=" * 90)
    print("METRIC COMPARISON: LEGACY vs SMART CHUNKING")
    print("=" * 90)

    sections = [
        ("STRUCTURAL QUALITY", legacy_struct, smart_struct),
        ("RAG / CITATION USEFULNESS", legacy_rag, smart_rag),
        ("GOVERNANCE TRACEABILITY", legacy_gov, smart_gov),
        ("OPERATIONAL", legacy_ops, smart_ops),
    ]

    for section_name, legacy_m, smart_m in sections:
        print(f"\n  {section_name}")
        print(f"  {'Metric':<50} {'Legacy':>10} {'Smart':>10} {'Winner':>10}")
        print(f"  {'-'*80}")
        all_keys = sorted(set(list(legacy_m.keys()) + list(smart_m.keys())))
        for key in all_keys:
            lv = legacy_m.get(key, 0.0)
            sv = smart_m.get(key, 0.0)
            # Determine winner (higher is better for most; lower for pct_small, pct_large, pct_missing)
            lower_is_better = any(kw in key for kw in ["pct_small", "pct_large", "pct_missing", "processing_time", "storage", "embedding_calls"])
            if lower_is_better:
                winner = "Legacy" if lv < sv else ("Smart" if sv < lv else "Tie")
            else:
                winner = "Smart" if sv > lv else ("Legacy" if lv > sv else "Tie")

            if isinstance(lv, float) and lv < 10:
                print(f"  {key:<50} {lv:>10.4f} {sv:>10.4f} {winner:>10}")
            else:
                print(f"  {key:<50} {lv:>10.1f} {sv:>10.1f} {winner:>10}")

    # ── Overall verdict ──────────────────────────────────────────────
    # Weighted composite
    weights = {"structural": 0.20, "rag": 0.20, "governance": 0.15, "operational": 0.10}

    def _dimension_scores(struct, rag, gov, ops, n_chunks):
        s = max(0, 1.0 - struct.get("pct_small_chunks", 0)*0.3 - struct.get("pct_large_chunks", 0)*0.3
                - struct.get("pct_missing_metadata", 0)*0.2 + struct.get("pct_sentence_breaks", 0)*0.2 - 0.1)
        r = sum(rag.values()) / max(len(rag), 1)
        g = sum(gov.values()) / max(len(gov), 1)
        t = ops.get("average_processing_time_ms_per_doc", 0) / max(n_chunks, 1)
        o = max(0, min(1, 1.0 - t / 100.0))
        overall = (s * weights["structural"] + r * weights["rag"]
                   + g * weights["governance"] + o * weights["operational"])
        return {
            "structural": s,
            "rag": r,
            "governance": g,
            "operational": o,
            "overall": overall,
        }

    legacy_scores = _dimension_scores(legacy_struct, legacy_rag, legacy_gov, legacy_ops, len(legacy_all_chunks))
    smart_scores = _dimension_scores(smart_struct, smart_rag, smart_gov, smart_ops, len(smart_all_chunks))
    legacy_score = legacy_scores["overall"]
    smart_score = smart_scores["overall"]

    print(f"\n{'='*90}")
    print(f"OVERALL WEIGHTED SCORE (structural + RAG + governance + operational)")
    print(f"  Legacy:  {legacy_score:.4f}")
    print(f"  Smart:   {smart_score:.4f}")
    print(f"  Winner:  {'SMART' if smart_score > legacy_score else 'LEGACY'} chunking")
    print(f"{'='*90}")

    # ── CSV export ───────────────────────────────────────────────────
    if args.csv:
        import csv
        Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
        with open(args.csv, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["metric", "legacy", "smart", "winner"])
            for _, legacy_m, smart_m in sections:
                for key in sorted(set(list(legacy_m.keys()) + list(smart_m.keys()))):
                    lv = legacy_m.get(key, 0)
                    sv = smart_m.get(key, 0)
                    writer.writerow([key, f"{lv:.4f}", f"{sv:.4f}", ""])
        print(f"\nCSV exported to {args.csv}")

    # ── DB logging ───────────────────────────────────────────────────
    if args.log_db:
        try:
            _log_comparison_to_postgres(
                data_dir=data_dir,
                doc_results=doc_results,
                legacy_metrics={**legacy_struct, **legacy_rag, **legacy_gov, **legacy_ops},
                smart_metrics={**smart_struct, **smart_rag, **smart_gov, **smart_ops},
                legacy_scores=legacy_scores,
                smart_scores=smart_scores,
                legacy_config={
                    "max_tokens": legacy_config.max_tokens,
                    "min_tokens": legacy_config.min_tokens,
                    "overlap_fraction": legacy_config.overlap_fraction,
                },
            )
            logger.info("Results logged to PostgreSQL")
        except Exception:
            logger.exception("Failed to log to DB")


def _log_comparison_to_postgres(
    *,
    data_dir: Path,
    doc_results: list[dict],
    legacy_metrics: dict[str, float],
    smart_metrics: dict[str, float],
    legacy_scores: dict[str, float],
    smart_scores: dict[str, float],
    legacy_config: dict[str, object],
) -> str:
    """Persist dashboard-ready chunking comparison metrics."""
    from sqlalchemy import create_engine, text

    from src.data.relational.database import DATABASE_URL

    comparison_run_id = str(uuid4())
    started_at = datetime.now(timezone.utc)
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)

    ddl_path = Path(__file__).parent / "infra" / "docker" / "postgres" / "17_chunking_eval_ddl.sql"
    ddl_sql = ddl_path.read_text(encoding="utf-8")

    def _json_metric_map(metrics: dict[str, float]) -> str:
        return json.dumps({key: float(value) for key, value in metrics.items()})

    with engine.begin() as conn:
        for statement in [stmt.strip() for stmt in ddl_sql.split(";") if stmt.strip()]:
            conn.execute(text(statement))
        conn.execute(
            text(
                """
                INSERT INTO chunking_eval_runs (
                    comparison_run_id,
                    run_name,
                    data_dir,
                    document_count,
                    status,
                    config_json,
                    notes,
                    started_at,
                    completed_at
                )
                VALUES (
                    :comparison_run_id,
                    :run_name,
                    :data_dir,
                    :document_count,
                    'completed',
                    CAST(:config_json AS JSONB),
                    :notes,
                    :started_at,
                    now()
                )
                """
            ),
            {
                "comparison_run_id": comparison_run_id,
                "run_name": f"chunking-comparison-{int(started_at.timestamp())}",
                "data_dir": str(data_dir),
                "document_count": len(doc_results),
                "config_json": json.dumps({
                    "legacy": legacy_config,
                    "smart": {"orchestrator": "ChunkingOrchestrator"},
                    "weights": {"structural": 0.20, "rag": 0.20, "governance": 0.15, "operational": 0.10},
                }),
                "notes": "Legacy word-window vs smart content-aware chunking comparison.",
                "started_at": started_at,
            },
        )

        for strategy_name, chunker_name, metrics, scores in [
            ("legacy", "FallbackTokenChunker", legacy_metrics, legacy_scores),
            ("smart", "ChunkingOrchestrator", smart_metrics, smart_scores),
        ]:
            conn.execute(
                text(
                    """
                    INSERT INTO chunking_eval_strategy_results (
                        comparison_run_id,
                        strategy_name,
                        chunker_name,
                        overall_score,
                        structural_score,
                        rag_score,
                        governance_score,
                        operational_score,
                        total_chunks,
                        avg_tokens_per_chunk,
                        avg_processing_time_ms_per_doc,
                        storage_estimate_chars,
                        estimated_embedding_calls,
                        metrics_json
                    )
                    VALUES (
                        :comparison_run_id,
                        :strategy_name,
                        :chunker_name,
                        :overall_score,
                        :structural_score,
                        :rag_score,
                        :governance_score,
                        :operational_score,
                        :total_chunks,
                        :avg_tokens_per_chunk,
                        :avg_processing_time_ms_per_doc,
                        :storage_estimate_chars,
                        :estimated_embedding_calls,
                        CAST(:metrics_json AS JSONB)
                    )
                    """
                ),
                {
                    "comparison_run_id": comparison_run_id,
                    "strategy_name": strategy_name,
                    "chunker_name": chunker_name,
                    "overall_score": scores["overall"],
                    "structural_score": scores["structural"],
                    "rag_score": scores["rag"],
                    "governance_score": scores["governance"],
                    "operational_score": scores["operational"],
                    "total_chunks": int(metrics.get("total_chunks_generated", metrics.get("chunk_count_per_doc", 0))),
                    "avg_tokens_per_chunk": metrics.get("avg_tokens_per_chunk"),
                    "avg_processing_time_ms_per_doc": metrics.get("average_processing_time_ms_per_doc"),
                    "storage_estimate_chars": int(metrics.get("storage_estimate_chars", 0)),
                    "estimated_embedding_calls": int(metrics.get("estimated_embedding_calls", 0)),
                    "metrics_json": _json_metric_map(metrics),
                },
            )

        for row in doc_results:
            conn.execute(
                text(
                    """
                    INSERT INTO chunking_eval_document_results (
                        comparison_run_id,
                        file_name,
                        doc_type,
                        language,
                        text_chars,
                        legacy_chunks,
                        smart_chunks,
                        smart_strategy,
                        smart_valid
                    )
                    VALUES (
                        :comparison_run_id,
                        :file_name,
                        :doc_type,
                        :language,
                        :text_chars,
                        :legacy_chunks,
                        :smart_chunks,
                        :smart_strategy,
                        :smart_valid
                    )
                    """
                ),
                {
                    "comparison_run_id": comparison_run_id,
                    "file_name": row["file"],
                    "doc_type": row["doc_type"],
                    "language": row["language"],
                    "text_chars": row["text_chars"],
                    "legacy_chunks": row["legacy_chunks"],
                    "smart_chunks": row["smart_chunks"],
                    "smart_strategy": row["smart_strategy"],
                    "smart_valid": row["smart_valid"],
                },
            )

    return comparison_run_id


if __name__ == "__main__":
    main()
