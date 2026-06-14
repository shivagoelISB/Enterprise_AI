#!/usr/bin/env python3
"""CLI entrypoint — run the chunking evaluation framework.

Usage:
    # Run full evaluation on benchmark data and print scorecard
    python run_evaluation.py

    # Also log results to PostgreSQL
    python run_evaluation.py --log-db

    # Export scorecard to CSV
    python run_evaluation.py --csv results/scorecard.csv

    # Override strategy list
    python run_evaluation.py --strategies legal,report,fallback_token
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Enterprise AI chunking evaluation CLI")
    parser.add_argument("--strategies", type=str, default=None,
                        help="Comma-separated list of strategies to evaluate")
    parser.add_argument("--csv", type=str, default=None,
                        help="Export scorecard CSV to this path")
    parser.add_argument("--log-db", action="store_true",
                        help="Log results to PostgreSQL")
    parser.add_argument("--db-url", type=str, default=None,
                        help="PostgreSQL URL (defaults to DATABASE_URL env)")
    args = parser.parse_args()

    from src.services.evaluation.benchmark import build_benchmark_dataset
    from src.services.evaluation.reporting import export_csv, print_scorecard
    from src.services.evaluation.runner import EvaluationRunner
    from src.observability.batch_metrics import configure_batch_metrics

    batch_metrics = configure_batch_metrics("run_evaluation.py", run_id=f"chunking-eval-{int(time.time())}")
    strategies = args.strategies.split(",") if args.strategies else None
    runner = EvaluationRunner(strategies=strategies)

    try:
        logger.info("Building benchmark dataset...")
        benchmarks = build_benchmark_dataset()

        logger.info("Running evaluation across %d strategies...", len(runner.strategies))
        scorecards = runner.run(benchmarks)
        for sc in scorecards:
            batch_metrics.record_evaluation_item(f"chunking_{sc.strategy_name}", "success")
    except Exception:
        batch_metrics.record_evaluation_item("chunking", "error")
        raise
    finally:
        batch_metrics.push()

    print("\n" + "=" * 70)
    print("CHUNKING STRATEGY SCORECARD")
    print("=" * 70)
    print_scorecard(scorecards)

    if args.csv:
        from pathlib import Path
        Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
        export_csv(scorecards, args.csv)
        print(f"\nCSV exported to {args.csv}")

    if args.log_db:
        _log_to_db(scorecards, args.db_url)


def _log_to_db(scorecards, db_url: str | None):
    from src.services.evaluation.db import (
        create_eval_tables,
        get_eval_session,
        log_metrics,
        log_run,
        log_scorecard,
    )
    from src.services.evaluation.models import MetricValue

    create_eval_tables(db_url)
    session = get_eval_session(db_url)

    try:
        for sc in scorecards:
            run_id = log_run(session, sc.strategy_name, {"weighted_score": sc.weighted_score})
            log_metrics(session, run_id, sc.metrics)
            log_scorecard(session, run_id, sc)
        session.commit()
        logger.info("Evaluation results logged to PostgreSQL (%d strategies)", len(scorecards))
    except Exception:
        session.rollback()
        logger.exception("Failed to log evaluation results to PostgreSQL")
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
