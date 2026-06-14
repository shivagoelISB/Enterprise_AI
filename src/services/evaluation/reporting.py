"""Reporting — build scorecard DataFrames and CSV exports."""

from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

from src.services.evaluation.models import DimensionScores, StrategyScorecard

logger = logging.getLogger(__name__)


def build_scorecard_table(scorecards: list[StrategyScorecard]) -> list[dict]:
    """Convert scorecards to a flat list-of-dicts (DataFrame-ready)."""
    rows = []
    for sc in scorecards:
        rows.append({
            "strategy": sc.strategy_name,
            "structural": round(sc.dimension_scores.structural_quality, 4),
            "retrieval": round(sc.dimension_scores.retrieval_quality, 4),
            "rag_usefulness": round(sc.dimension_scores.rag_usefulness, 4),
            "governance": round(sc.dimension_scores.governance_traceability, 4),
            "operational": round(sc.dimension_scores.operational_efficiency, 4),
            "weighted_score": round(sc.weighted_score, 4),
            "rank": sc.rank,
        })
    return rows


def scorecards_to_dataframe(scorecards: list[StrategyScorecard]):
    """Return a pandas DataFrame if pandas is available, else the raw rows."""
    rows = build_scorecard_table(scorecards)
    try:
        import pandas as pd
        return pd.DataFrame(rows).sort_values("rank")
    except ImportError:
        return rows


def export_csv(scorecards: list[StrategyScorecard], path: str | Path | None = None) -> str:
    """Write scorecard to CSV.  Returns CSV as a string; optionally writes to *path*."""
    rows = build_scorecard_table(scorecards)
    if not rows:
        return ""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    csv_str = buf.getvalue()
    if path:
        Path(path).write_text(csv_str)
        logger.info("Scorecard CSV written to %s", path)
    return csv_str


def print_scorecard(scorecards: list[StrategyScorecard]):
    """Pretty-print scorecard to stdout."""
    rows = build_scorecard_table(scorecards)
    if not rows:
        print("No scorecards to display.")
        return

    # Column widths
    headers = list(rows[0].keys())
    widths = {h: max(len(h), max(len(str(r[h])) for r in rows)) for h in headers}

    header_line = " | ".join(h.ljust(widths[h]) for h in headers)
    separator = "-+-".join("-" * widths[h] for h in headers)
    print(header_line)
    print(separator)
    for row in sorted(rows, key=lambda r: r["rank"]):
        print(" | ".join(str(row[h]).ljust(widths[h]) for h in headers))
