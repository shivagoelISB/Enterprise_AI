"""Metrics for classification evaluation runs."""

from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import select

from src.services.evaluation.classification_db import (
    classification_eval_results,
    get_session,
)


def _records(df_or_rows: Any) -> list[dict[str, Any]]:
    if df_or_rows is None:
        return []
    if hasattr(df_or_rows, "to_dict"):
        return df_or_rows.to_dict("records")
    return [dict(row) for row in df_or_rows]


def load_eval_results(run_id: str, database_url: str | None = None) -> list[dict[str, Any]]:
    run_uuid = UUID(str(run_id))
    session = get_session(database_url)
    try:
        rows = session.execute(
            select(classification_eval_results).where(classification_eval_results.c.run_id == run_uuid)
        ).mappings()
        return [dict(row) for row in rows]
    finally:
        session.close()


def compute_accuracy(df, label_column: str) -> float:
    rows = _records(df)
    correct_col = f"{label_column}_correct"
    values = [row.get(correct_col) for row in rows if row.get(correct_col) is not None]
    return sum(1 for value in values if value is True) / len(values) if values else 0.0


def compute_precision_recall_f1(df, actual_col: str, pred_col: str) -> dict[str, dict[str, float]]:
    rows = [row for row in _records(df) if row.get(actual_col) is not None]
    labels = sorted({row.get(actual_col) for row in rows} | {row.get(pred_col) for row in rows if row.get(pred_col)})
    metrics: dict[str, dict[str, float]] = {}
    f1_values = []

    for label in labels:
        tp = sum(1 for row in rows if row.get(actual_col) == label and row.get(pred_col) == label)
        fp = sum(1 for row in rows if row.get(actual_col) != label and row.get(pred_col) == label)
        fn = sum(1 for row in rows if row.get(actual_col) == label and row.get(pred_col) != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        support = sum(1 for row in rows if row.get(actual_col) == label)
        metrics[str(label)] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": support,
        }
        f1_values.append(f1)

    metrics["macro_avg"] = {
        "precision": sum(m["precision"] for key, m in metrics.items() if key != "macro_avg") / len(labels) if labels else 0.0,
        "recall": sum(m["recall"] for key, m in metrics.items() if key != "macro_avg") / len(labels) if labels else 0.0,
        "f1": sum(f1_values) / len(f1_values) if f1_values else 0.0,
        "support": len(rows),
    }
    return metrics


def compute_confusion_matrix(df, actual_col: str, pred_col: str) -> dict[str, dict[str, int]]:
    rows = [row for row in _records(df) if row.get(actual_col) is not None]
    labels = sorted({row.get(actual_col) for row in rows} | {row.get(pred_col) for row in rows if row.get(pred_col)})
    matrix = {str(actual): {str(pred): 0 for pred in labels} for actual in labels}
    for row in rows:
        actual = row.get(actual_col)
        pred = row.get(pred_col)
        if actual is None:
            continue
        if pred not in labels:
            pred = "missing"
            if pred not in labels:
                labels.append(pred)
                for values in matrix.values():
                    values[pred] = 0
        matrix.setdefault(str(actual), {str(label): 0 for label in labels})
        matrix[str(actual)][str(pred)] += 1
    return matrix


def summarize_run(run_id: str, database_url: str | None = None) -> dict[str, Any]:
    rows = load_eval_results(run_id, database_url)
    latency_values = sorted(
        int(row["latency_ms"]) for row in rows if row.get("latency_ms") is not None
    )
    total = len(rows)
    errors = sum(1 for row in rows if row.get("error_message"))
    invalid_json = sum(1 for row in rows if row.get("is_valid_json") is False)

    return {
        "run_id": run_id,
        "total_docs": total,
        "doc_type_accuracy": compute_accuracy(rows, "doc_type"),
        "doc_type_precision_recall_f1": compute_precision_recall_f1(rows, "doc_type_actual", "doc_type_pred"),
        "doc_type_macro_f1": compute_precision_recall_f1(rows, "doc_type_actual", "doc_type_pred")["macro_avg"]["f1"],
        "doc_type_confusion_matrix": compute_confusion_matrix(rows, "doc_type_actual", "doc_type_pred"),
        "sensitivity_accuracy": compute_accuracy(rows, "sensitivity"),
        "sensitivity_precision_recall_f1": compute_precision_recall_f1(rows, "sensitivity_actual", "sensitivity_pred"),
        "sensitivity_macro_f1": compute_precision_recall_f1(rows, "sensitivity_actual", "sensitivity_pred")["macro_avg"]["f1"],
        "sensitivity_confusion_matrix": compute_confusion_matrix(rows, "sensitivity_actual", "sensitivity_pred"),
        "entity_precision": _average_metric(rows, "entity_precision"),
        "entity_recall": _average_metric(rows, "entity_recall"),
        "entity_f1": _average_metric(rows, "entity_f1"),
        "entity_evaluated_docs": sum(1 for row in rows if row.get("entity_f1") is not None),
        "entity_skipped_docs": sum(
            1
            for row in rows
            if row.get("entities_actual") and row.get("entities_pred") is not None and row.get("entity_f1") is None
        ),
        "keyword_precision_at_k": _average_metric(rows, "keyword_precision_at_k"),
        "keyword_recall_at_k": _average_metric(rows, "keyword_recall_at_k"),
        "keyword_f1_at_k": _average_metric(rows, "keyword_f1_at_k"),
        "keyword_jaccard": _average_metric(rows, "keyword_jaccard"),
        "summary_overall_score": _average_metric(rows, "summary_overall_score"),
        "summary_coverage_score": _average_metric(rows, "summary_coverage_score"),
        "summary_no_hallucination_score": _average_metric(rows, "summary_no_hallucination_score"),
        "summary_sensitivity_compliance_score": _average_metric(rows, "summary_sensitivity_compliance_score"),
        "summary_clarity_conciseness_score": _average_metric(rows, "summary_clarity_conciseness_score"),
        "summary_obligations_score": _average_metric(rows, "summary_obligations_score"),
        "invalid_json_rate": invalid_json / total if total else 0.0,
        "classification_error_rate": errors / total if total else 0.0,
        "latency_p50_ms": _percentile(latency_values, 0.50),
        "latency_p95_ms": _percentile(latency_values, 0.95),
        "by_language": _breakdown_by_language(rows),
    }


def _percentile(values: list[int], quantile: float) -> float | None:
    if not values:
        return None
    if quantile == 0.50:
        return float(median(values))
    index = (len(values) - 1) * quantile
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)
    weight = index - lower
    return float(values[lower] * (1 - weight) + values[upper] * weight)


def _average_metric(rows: Iterable[dict[str, Any]], key: str) -> float:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return sum(values) / len(values) if values else 0.0


def _breakdown_by_language(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, float]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row.get("language") or "unknown")].append(row)

    breakdown = {}
    for language, language_rows in groups.items():
        total = len(language_rows)
        breakdown[language] = {
            "total_docs": total,
            "doc_type_accuracy": compute_accuracy(language_rows, "doc_type"),
            "sensitivity_accuracy": compute_accuracy(language_rows, "sensitivity"),
            "entity_f1": _average_metric(language_rows, "entity_f1"),
            "keyword_f1_at_k": _average_metric(language_rows, "keyword_f1_at_k"),
            "keyword_jaccard": _average_metric(language_rows, "keyword_jaccard"),
            "summary_overall_score": _average_metric(language_rows, "summary_overall_score"),
            "invalid_json_rate": sum(1 for row in language_rows if row.get("is_valid_json") is False) / total if total else 0.0,
            "classification_error_rate": sum(1 for row in language_rows if row.get("error_message")) / total if total else 0.0,
        }
    return breakdown


def format_confusion_matrix(matrix: dict[str, dict[str, int]]) -> str:
    labels = sorted(set(matrix.keys()) | {label for row in matrix.values() for label in row})
    if not labels:
        return "(empty)"
    widths = {label: max(len(label), 5) for label in labels}
    actual_width = max(len("actual\\pred"), *(len(label) for label in labels))
    header = "actual\\pred".ljust(actual_width) + " | " + " | ".join(label.rjust(widths[label]) for label in labels)
    line = "-" * len(header)
    rows = [header, line]
    for actual in labels:
        values = matrix.get(actual, {})
        rows.append(
            actual.ljust(actual_width)
            + " | "
            + " | ".join(str(values.get(pred, 0)).rjust(widths[pred]) for pred in labels)
        )
    return "\n".join(rows)
