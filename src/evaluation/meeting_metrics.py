"""Deterministic metrics for Meeting Intelligence evaluation runs."""

from __future__ import annotations

import os
import json
from collections import defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text


def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    user = os.getenv("POSTGRES_USER", "aiuser")
    password = os.getenv("POSTGRES_PASSWORD", "postgres123")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def load_meeting_eval_results(eval_run_id: str, database_url: str | None = None) -> list[dict[str, Any]]:
    engine = create_engine(database_url or default_database_url(), pool_pre_ping=True)
    statement = text("SELECT * FROM meeting_eval_results WHERE eval_run_id = :eval_run_id ORDER BY created_at, meeting_id")
    with engine.connect() as conn:
        rows = conn.execute(statement, {"eval_run_id": str(UUID(str(eval_run_id)))}).mappings()
        return [_normalize_row(dict(row)) for row in rows]


def compute_summary_basic_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    summaries = [row.get("summary_pred") for row in rows if row.get("summary_pred")]
    words = [_summary_metric(row, "summary_length_words", len(str(row.get("summary_pred") or "").split())) for row in rows if row.get("summary_pred")]
    english_only = [
        not bool(_summary_metric(row, "contains_arabic_chars", _contains_arabic(row.get("summary_pred"))))
        for row in rows
        if row.get("summary_pred")
    ]
    return {
        "total_meetings": total,
        "summary_present_rate": _safe_div(len(summaries), total),
        "english_only_rate": _safe_div(sum(1 for value in english_only if value), len(english_only)),
        "avg_summary_words": _avg(words),
    }


def compute_decision_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pred_total = _sum_metric(rows, "decisions", "predicted_decision_count", fallback_key="decisions_pred")
    gold_total = _sum_metric(rows, "decisions", "gold_decision_count", fallback_key="gold_decisions")
    match_total = _sum_metric(rows, "decisions", "rough_semantic_match_count")
    quote_match_total = _sum_metric(rows, "decisions", "exact_source_quote_match_count")
    gold_empty_rows = [row for row in rows if _count_json(row.get("gold_decisions")) == 0]
    gold_nonempty_rows = [row for row in rows if _count_json(row.get("gold_decisions")) > 0]
    return {
        "avg_predicted_decisions": _safe_div(pred_total, len(rows)),
        "avg_gold_decisions": _safe_div(gold_total, len(rows)),
        **_precision_recall_f1(match_total, pred_total, gold_total),
        "source_quote_match_rate": _safe_div(quote_match_total, pred_total),
        "false_positive_empty_gold_rate": _safe_div(
            sum(1 for row in gold_empty_rows if _count_json(row.get("decisions_pred")) > 0),
            len(gold_empty_rows),
        ),
        "missed_decision_rate": _safe_div(
            sum(1 for row in gold_nonempty_rows if _count_json(row.get("decisions_pred")) == 0),
            len(gold_nonempty_rows),
        ),
    }


def compute_action_item_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pred_total = _sum_metric(rows, "action_items", "predicted_action_count", fallback_key="action_items_pred")
    gold_total = _sum_metric(rows, "action_items", "gold_action_count", fallback_key="gold_action_items")
    match_total = _sum_metric(rows, "action_items", "rough_title_match_count")
    owner_match_total = _sum_metric(rows, "action_items", "owner_exact_match_count")
    due_date_match_total = _sum_metric(rows, "action_items", "due_date_exact_match_count")
    priority_match_total = _sum_metric(rows, "action_items", "priority_exact_match_count")
    quote_match_total = _sum_metric(rows, "action_items", "source_quote_exact_or_substring_match_count")
    gold_empty_rows = [row for row in rows if _count_json(row.get("gold_action_items")) == 0]
    gold_nonempty_rows = [row for row in rows if _count_json(row.get("gold_action_items")) > 0]
    return {
        **_precision_recall_f1(match_total, pred_total, gold_total, prefix="rough_title_"),
        "owner_match_rate": _safe_div(owner_match_total, match_total),
        "due_date_match_rate": _safe_div(due_date_match_total, match_total),
        "priority_match_rate": _safe_div(priority_match_total, match_total),
        "source_quote_match_rate": _safe_div(quote_match_total, match_total),
        "false_positive_empty_gold_rate": _safe_div(
            sum(1 for row in gold_empty_rows if _count_json(row.get("action_items_pred")) > 0),
            len(gold_empty_rows),
        ),
        "missed_action_rate": _safe_div(
            sum(1 for row in gold_nonempty_rows if _count_json(row.get("action_items_pred")) == 0),
            len(gold_nonempty_rows),
        ),
    }


def compute_open_question_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pred_total = _sum_metric(rows, "open_questions", "predicted_open_question_count", fallback_key="open_questions_pred")
    gold_total = _sum_metric(rows, "open_questions", "gold_open_question_count", fallback_key="gold_open_questions")
    match_total = _sum_metric(rows, "open_questions", "rough_question_match_count")
    owner_match_total = _sum_metric(rows, "open_questions", "owner_exact_match_count")
    quote_match_total = _sum_metric(rows, "open_questions", "source_quote_match_count")
    gold_empty_rows = [row for row in rows if _count_json(row.get("gold_open_questions")) == 0]
    gold_nonempty_rows = [row for row in rows if _count_json(row.get("gold_open_questions")) > 0]
    return {
        **_precision_recall_f1(match_total, pred_total, gold_total, prefix="rough_question_"),
        "owner_match_rate": _safe_div(owner_match_total, match_total),
        "source_quote_match_rate": _safe_div(quote_match_total, match_total),
        "false_positive_empty_gold_rate": _safe_div(
            sum(1 for row in gold_empty_rows if _count_json(row.get("open_questions_pred")) > 0),
            len(gold_empty_rows),
        ),
        "missed_question_rate": _safe_div(
            sum(1 for row in gold_nonempty_rows if _count_json(row.get("open_questions_pred")) == 0),
            len(gold_nonempty_rows),
        ),
    }


def compute_speaker_attribution_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rates = [_task_metric(row, "speaker_attribution", "valid_speaker_id_rate") for row in rows]
    rates = [float(value) for value in rates if value is not None]
    invented = _sum_metric(rows, "speaker_attribution", "invented_speaker_count")
    owner_matches = (
        _sum_metric(rows, "speaker_attribution", "owner_match_against_gold_action_items")
        + _sum_metric(rows, "speaker_attribution", "made_by_match_against_gold_decisions")
        + _sum_metric(rows, "speaker_attribution", "question_owner_match_against_gold_open_questions")
    )
    known_owner_gold = sum(_known_owner_gold_count(row) for row in rows)
    return {
        "valid_speaker_id_rate": _avg(rates),
        "invented_speaker_count": invented,
        "known_owner_match_rate": _safe_div(owner_matches, known_owner_gold),
    }


def summarize_meeting_eval_run(eval_run_id: str, database_url: str | None = None) -> dict[str, Any]:
    rows = load_meeting_eval_results(eval_run_id, database_url)
    return {
        "eval_run_id": eval_run_id,
        "summary": compute_summary_basic_metrics(rows),
        "decisions": compute_decision_metrics(rows),
        "action_items": compute_action_item_metrics(rows),
        "open_questions": compute_open_question_metrics(rows),
        "speaker_attribution": compute_speaker_attribution_metrics(rows),
        "by_language": _grouped(rows, "language"),
        "by_noise_level": _grouped(rows, "noise_level"),
        "by_meeting_type": _grouped(rows, "meeting_type"),
        "by_model": _grouped(rows, "model_name"),
    }


def format_meeting_eval_summary(summary: dict[str, Any]) -> str:
    summary_metrics = summary["summary"]
    decisions = summary["decisions"]
    actions = summary["action_items"]
    questions = summary["open_questions"]
    speakers = summary["speaker_attribution"]
    return "\n".join(
        [
            "\nMeeting Intelligence evaluation summary",
            f"Run ID: {summary['eval_run_id']}",
            f"Total meetings: {summary_metrics['total_meetings']}",
            f"Summary present/English-only: {summary_metrics['summary_present_rate']:.4f} / {summary_metrics['english_only_rate']:.4f}",
            f"Avg summary words: {summary_metrics['avg_summary_words']:.2f}",
            f"Decision rough P/R/F1: {decisions['precision']:.4f} / {decisions['recall']:.4f} / {decisions['f1']:.4f}",
            f"Action rough title P/R/F1: {actions['rough_title_precision']:.4f} / {actions['rough_title_recall']:.4f} / {actions['rough_title_f1']:.4f}",
            f"Open question rough P/R/F1: {questions['rough_question_precision']:.4f} / {questions['rough_question_recall']:.4f} / {questions['rough_question_f1']:.4f}",
            f"Speaker valid ID rate / invented count: {speakers['valid_speaker_id_rate']:.4f} / {speakers['invented_speaker_count']}",
        ]
    )


def _grouped(rows: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row.get(key) or "unknown")].append(row)
    return {
        group: {
            "summary": compute_summary_basic_metrics(group_rows),
            "decisions": compute_decision_metrics(group_rows),
            "action_items": compute_action_item_metrics(group_rows),
            "open_questions": compute_open_question_metrics(group_rows),
            "speaker_attribution": compute_speaker_attribution_metrics(group_rows),
        }
        for group, group_rows in groups.items()
    }


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    for key in [
        "decisions_pred",
        "action_items_pred",
        "open_questions_pred",
        "speaker_attribution_pred",
        "gold_decisions",
        "gold_action_items",
        "gold_open_questions",
        "speakers",
        "raw_response",
        "parsed_response",
    ]:
        row[key] = _maybe_json(row.get(key))
    return row


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _task_metric(row: dict[str, Any], task: str, metric: str) -> Any:
    parsed = row.get("parsed_response") or {}
    if not isinstance(parsed, dict):
        return None
    task_payload = parsed.get(task) or {}
    if not isinstance(task_payload, dict):
        return None
    metrics = task_payload.get("metrics") or {}
    return metrics.get(metric) if isinstance(metrics, dict) else None


def _summary_metric(row: dict[str, Any], metric: str, fallback: Any = None) -> Any:
    return _task_metric(row, "summary", metric) if _task_metric(row, "summary", metric) is not None else fallback


def _sum_metric(rows: list[dict[str, Any]], task: str, metric: str, fallback_key: str | None = None) -> float:
    total = 0.0
    for row in rows:
        value = _task_metric(row, task, metric)
        if value is None and fallback_key:
            value = _count_json(row.get(fallback_key))
        total += float(value or 0)
    return total


def _count_json(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _safe_div(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if denominator else 0.0


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _precision_recall_f1(matches: float, predicted: float, gold: float, prefix: str = "") -> dict[str, float]:
    precision = _safe_div(matches, predicted)
    recall = _safe_div(matches, gold)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        f"{prefix}precision" if prefix else "precision": precision,
        f"{prefix}recall" if prefix else "recall": recall,
        f"{prefix}f1" if prefix else "f1": f1,
    }


def _contains_arabic(text_value: Any) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in str(text_value or ""))


def _known_owner_gold_count(row: dict[str, Any]) -> int:
    return (
        sum(1 for item in row.get("gold_action_items") or [] if item.get("assigned_name"))
        + sum(1 for item in row.get("gold_decisions") or [] if item.get("made_by"))
        + sum(1 for item in row.get("gold_open_questions") or [] if item.get("owner"))
    )
