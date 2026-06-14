"""Metrics routes for dashboard-quality evaluation reporting."""

from __future__ import annotations

import logging
from decimal import Decimal
from uuid import UUID
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import create_engine, text

from src.data.relational.database import DATABASE_URL

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/metrics", tags=["Metrics"])


def _engine():
    return create_engine(DATABASE_URL, pool_pre_ping=True)


@router.get("/meeting-intelligence/runs")
def list_meeting_intelligence_runs(limit: int = Query(25, ge=1, le=100)):
    try:
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM meeting_eval_run_summary
                    ORDER BY started_at DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            ).mappings()
            return {"runs": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Meeting Intelligence runs metrics unavailable: %s", exc)
        return {"runs": []}


@router.get("/meeting-intelligence/runs/{run_id}")
def get_meeting_intelligence_run(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            row = conn.execute(
                text("SELECT * FROM meeting_eval_run_summary WHERE eval_run_id = :run_id"),
                {"run_id": uid},
            ).mappings().first()
            return {"summary": _json_ready(dict(row)) if row else None}
    except Exception as exc:
        logger.warning("Meeting Intelligence run metrics unavailable for %s: %s", run_id, exc)
        return {"summary": None}


@router.get("/meeting-intelligence/runs/{run_id}/breakdowns")
def get_meeting_intelligence_breakdowns(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = [
                _json_ready(dict(row))
                for row in conn.execute(
                    text(
                        """
                        SELECT *
                        FROM meeting_eval_breakdown_summary
                        WHERE eval_run_id = :run_id
                        ORDER BY language NULLS LAST, meeting_type NULLS LAST, noise_level NULLS LAST
                        """
                    ),
                    {"run_id": uid},
                ).mappings()
            ]
        return {
            "breakdowns": rows,
            "by_language": _collapse_breakdowns(rows, "language"),
            "by_meeting_type": _collapse_breakdowns(rows, "meeting_type"),
            "by_noise_level": _collapse_breakdowns(rows, "noise_level"),
        }
    except Exception as exc:
        logger.warning("Meeting Intelligence breakdowns unavailable for %s: %s", run_id, exc)
        return {"breakdowns": [], "by_language": [], "by_meeting_type": [], "by_noise_level": []}


@router.get("/meeting-intelligence/runs/{run_id}/examples")
def get_meeting_intelligence_examples(run_id: str, limit: int = Query(25, ge=1, le=100)):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT
                        COALESCE(src.meeting_title, res.minio_key, res.meeting_id) AS meeting_title,
                        res.language,
                        res.meeting_type,
                        res.noise_level,
                        CASE
                            WHEN res.error_message IS NOT NULL THEN 'error'
                            WHEN res.parse_error IS NOT NULL OR res.is_valid_json IS FALSE THEN 'invalid_json'
                            WHEN COALESCE((res.parsed_response #>> '{action_items,metrics,rough_title_f1}')::DOUBLE PRECISION, 1) < 0.5 THEN 'action_items'
                            WHEN COALESCE((res.parsed_response #>> '{decisions,metrics,rough_f1}')::DOUBLE PRECISION, 1) < 0.5 THEN 'decisions'
                            WHEN COALESCE((res.parsed_response #>> '{open_questions,metrics,rough_question_f1}')::DOUBLE PRECISION, 1) < 0.5 THEN 'open_questions'
                            ELSE 'review'
                        END AS task_with_failure,
                        res.gold_action_items,
                        res.action_items_pred,
                        res.gold_decisions,
                        res.decisions_pred,
                        res.error_message,
                        res.parse_error,
                        res.minio_key
                    FROM meeting_eval_results res
                    LEFT JOIN sample_meetings_for_evaluation src
                        ON src.id::text = res.meeting_id
                    WHERE res.eval_run_id = :run_id
                    ORDER BY
                        CASE WHEN res.error_message IS NOT NULL THEN 0 ELSE 1 END,
                        CASE WHEN res.parse_error IS NOT NULL OR res.is_valid_json IS FALSE THEN 0 ELSE 1 END,
                        LEAST(
                            COALESCE((res.parsed_response #>> '{action_items,metrics,rough_title_f1}')::DOUBLE PRECISION, 1),
                            COALESCE((res.parsed_response #>> '{decisions,metrics,rough_f1}')::DOUBLE PRECISION, 1),
                            COALESCE((res.parsed_response #>> '{open_questions,metrics,rough_question_f1}')::DOUBLE PRECISION, 1)
                        ) ASC,
                        res.created_at DESC
                    LIMIT :limit
                    """
                ),
                {"run_id": uid, "limit": limit},
            ).mappings()
            return {"examples": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Meeting Intelligence examples unavailable for %s: %s", run_id, exc)
        return {"examples": []}


@router.get("/meeting-intelligence/llm-usage")
def get_meeting_intelligence_llm_usage(
    run_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        filters = []
        params: dict[str, Any] = {"limit": limit}
        if run_id:
            filters.append("run_id = :run_id")
            params["run_id"] = run_id
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    f"""
                    SELECT *
                    FROM meeting_llm_usage_summary
                    {where_clause}
                    ORDER BY total_calls DESC, task_type
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings()
            return {"usage": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Meeting Intelligence LLM usage unavailable: %s", exc)
        return {"usage": []}


@router.get("/llm-esg/summary")
def get_llm_esg_summary(
    task_type: str | None = Query(None),
    model_name: str | None = Query(None),
    provider: str | None = Query(None),
    time_window: str = Query("all"),
):
    try:
        where_clause, params = _llm_usage_filters(task_type, model_name, provider, time_window)
        with _engine().connect() as conn:
            row = conn.execute(
                text(
                    f"""
                    SELECT
                        COUNT(*)::INTEGER AS total_calls,
                        COUNT(*) FILTER (WHERE success)::INTEGER AS successful_calls,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
                        COALESCE(SUM(input_tokens), 0)::BIGINT AS total_input_tokens,
                        COALESCE(SUM(output_tokens), 0)::BIGINT AS total_output_tokens,
                        COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                        COALESCE(SUM(estimated_energy_wh), 0) AS total_estimated_energy_wh,
                        COALESCE(SUM(estimated_co2e_g), 0) AS total_estimated_co2e_g,
                        AVG(latency_ms) AS avg_latency_ms,
                        percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms)
                            FILTER (WHERE latency_ms IS NOT NULL) AS p50_latency_ms,
                        percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                            FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
                        COALESCE(
                            COUNT(*) FILTER (WHERE NOT success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0),
                            0
                        ) AS failure_rate,
                        COUNT(DISTINCT COALESCE(document_id, minio_key)) FILTER (
                            WHERE COALESCE(document_id, minio_key) IS NOT NULL
                        )::INTEGER AS document_count,
                        COALESCE(
                            SUM(total_tokens)::DOUBLE PRECISION
                            / NULLIF(COUNT(DISTINCT COALESCE(document_id, minio_key)) FILTER (
                                WHERE COALESCE(document_id, minio_key) IS NOT NULL
                            ), 0),
                            0
                        ) AS tokens_per_document,
                        COALESCE(
                            SUM(estimated_energy_wh)::DOUBLE PRECISION
                            / NULLIF(COUNT(DISTINCT COALESCE(document_id, minio_key)) FILTER (
                                WHERE COALESCE(document_id, minio_key) IS NOT NULL
                            ), 0),
                            0
                        ) AS energy_wh_per_document,
                        MIN(created_at) AS first_seen_at,
                        MAX(created_at) AS last_seen_at
                    FROM llm_call_events
                    {where_clause}
                    """
                ),
                params,
            ).mappings().first()
        return {"summary": _json_ready(dict(row)) if row else None}
    except Exception as exc:
        logger.warning("LLM ESG summary unavailable: %s", exc)
        return {"summary": None}


@router.get("/llm-esg/runs")
def list_llm_esg_runs(
    task_type: str | None = Query(None),
    model_name: str | None = Query(None),
    provider: str | None = Query(None),
    time_window: str = Query("all"),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        where_clause, params = _llm_usage_filters(task_type, model_name, provider, time_window)
        params["limit"] = limit
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    f"""
                    SELECT
                        run_id,
                        task_type,
                        provider,
                        model_name,
                        COUNT(*)::INTEGER AS total_calls,
                        COUNT(*) FILTER (WHERE success)::INTEGER AS successful_calls,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
                        COALESCE(SUM(input_tokens), 0)::BIGINT AS total_input_tokens,
                        COALESCE(SUM(output_tokens), 0)::BIGINT AS total_output_tokens,
                        COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                        COALESCE(SUM(estimated_energy_wh), 0) AS total_estimated_energy_wh,
                        COALESCE(SUM(estimated_co2e_g), 0) AS total_estimated_co2e_g,
                        AVG(latency_ms) AS avg_latency_ms,
                        percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                            FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
                        MIN(created_at) AS first_seen_at,
                        MAX(created_at) AS last_seen_at
                    FROM llm_call_events
                    {where_clause}
                    GROUP BY run_id, task_type, provider, model_name
                    ORDER BY MAX(created_at) DESC NULLS LAST, total_calls DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings()
        return {"runs": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("LLM ESG runs unavailable: %s", exc)
        return {"runs": []}


@router.get("/llm-esg/breakdowns")
def get_llm_esg_breakdowns(
    task_type: str | None = Query(None),
    model_name: str | None = Query(None),
    provider: str | None = Query(None),
    time_window: str = Query("all"),
):
    try:
        where_clause, params = _llm_usage_filters(task_type, model_name, provider, time_window)
        with _engine().connect() as conn:
            rows = [
                _json_ready(dict(row))
                for row in conn.execute(
                    text(
                        f"""
                        SELECT
                            task_type,
                            provider,
                            model_name,
                            COUNT(*)::INTEGER AS total_calls,
                            COUNT(*) FILTER (WHERE success)::INTEGER AS successful_calls,
                            COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
                            COALESCE(SUM(input_tokens), 0)::BIGINT AS total_input_tokens,
                            COALESCE(SUM(output_tokens), 0)::BIGINT AS total_output_tokens,
                            COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                            COALESCE(SUM(estimated_energy_wh), 0) AS total_estimated_energy_wh,
                            COALESCE(SUM(estimated_co2e_g), 0) AS total_estimated_co2e_g,
                            AVG(latency_ms) AS avg_latency_ms,
                            percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                                FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
                            COALESCE(
                                COUNT(*) FILTER (WHERE NOT success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0),
                                0
                            ) AS failure_rate
                        FROM llm_call_events
                        {where_clause}
                        GROUP BY task_type, provider, model_name
                        ORDER BY total_tokens DESC NULLS LAST, total_calls DESC
                        """
                    ),
                    params,
                ).mappings()
            ]
        return {"breakdowns": rows}
    except Exception as exc:
        logger.warning("LLM ESG breakdowns unavailable: %s", exc)
        return {"breakdowns": []}


@router.get("/llm-esg/documents")
def list_llm_esg_documents(
    task_type: str | None = Query(None),
    model_name: str | None = Query(None),
    provider: str | None = Query(None),
    time_window: str = Query("all"),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        where_clause, params = _llm_usage_filters(task_type, model_name, provider, time_window)
        params["limit"] = limit
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    f"""
                    SELECT
                        run_id,
                        task_type,
                        document_id,
                        minio_key,
                        provider,
                        model_name,
                        COUNT(*)::INTEGER AS total_calls,
                        COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                        COALESCE(SUM(latency_ms), 0)::BIGINT AS total_latency_ms,
                        COALESCE(SUM(estimated_energy_wh), 0) AS estimated_energy_wh,
                        COALESCE(SUM(estimated_co2e_g), 0) AS estimated_co2e_g,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
                        MIN(created_at) AS first_seen_at,
                        MAX(created_at) AS last_seen_at
                    FROM llm_call_events
                    {where_clause}
                    GROUP BY run_id, task_type, document_id, minio_key, provider, model_name
                    ORDER BY estimated_energy_wh DESC NULLS LAST, total_tokens DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings()
        return {"documents": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("LLM ESG document usage unavailable: %s", exc)
        return {"documents": []}


@router.get("/promptfoo/runs")
def list_promptfoo_runs(limit: int = Query(50, ge=1, le=200)):
    try:
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT s.*, r.stdout_excerpt, r.stderr_excerpt
                    FROM promptfoo_eval_run_summary s
                    JOIN promptfoo_eval_runs r ON r.run_id = s.run_id
                    ORDER BY s.started_at DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            ).mappings()
        return {"runs": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Promptfoo runs unavailable: %s", exc)
        return {"runs": []}


@router.get("/promptfoo/runs/{run_id}")
def get_promptfoo_run(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT s.*, r.stdout_excerpt, r.stderr_excerpt
                    FROM promptfoo_eval_run_summary s
                    JOIN promptfoo_eval_runs r ON r.run_id = s.run_id
                    WHERE s.run_id = :run_id
                    """
                ),
                {"run_id": uid},
            ).mappings().first()
        return {"summary": _json_ready(dict(row)) if row else None}
    except Exception as exc:
        logger.warning("Promptfoo run unavailable for %s: %s", run_id, exc)
        return {"summary": None}


@router.get("/promptfoo/runs/{run_id}/breakdowns")
def get_promptfoo_breakdowns(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            category_rows = conn.execute(
                text(
                    """
                    SELECT
                        COALESCE(NULLIF(split_part(description, ':', 1), ''), 'Uncategorized') AS group,
                        COUNT(*)::INTEGER AS total_tests,
                        COUNT(*) FILTER (WHERE success)::INTEGER AS passed_tests,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_tests,
                        COALESCE(COUNT(*) FILTER (WHERE success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS pass_rate,
                        AVG(score) AS average_score,
                        AVG(latency_ms) AS avg_latency_ms,
                        COALESCE(SUM(assertion_failures), 0)::INTEGER AS assertion_failures
                    FROM promptfoo_eval_results
                    WHERE run_id = :run_id
                    GROUP BY group
                    ORDER BY group
                    """
                ),
                {"run_id": uid},
            ).mappings()
            role_rows = conn.execute(
                text(
                    """
                    SELECT
                        COALESCE(role, 'none') AS group,
                        COUNT(*)::INTEGER AS total_tests,
                        COUNT(*) FILTER (WHERE success)::INTEGER AS passed_tests,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_tests,
                        COALESCE(COUNT(*) FILTER (WHERE success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS pass_rate,
                        AVG(score) AS average_score,
                        AVG(latency_ms) AS avg_latency_ms,
                        COALESCE(SUM(assertion_failures), 0)::INTEGER AS assertion_failures
                    FROM promptfoo_eval_results
                    WHERE run_id = :run_id
                    GROUP BY group
                    ORDER BY group
                    """
                ),
                {"run_id": uid},
            ).mappings()
            model_rows = conn.execute(
                text(
                    """
                    SELECT
                        COALESCE(model_name, 'unknown') AS group,
                        COUNT(*)::INTEGER AS total_tests,
                        COUNT(*) FILTER (WHERE success)::INTEGER AS passed_tests,
                        COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_tests,
                        COALESCE(COUNT(*) FILTER (WHERE success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS pass_rate,
                        AVG(score) AS average_score,
                        AVG(latency_ms) AS avg_latency_ms,
                        COALESCE(SUM(assertion_failures), 0)::INTEGER AS assertion_failures
                    FROM promptfoo_eval_results
                    WHERE run_id = :run_id
                    GROUP BY group
                    ORDER BY group
                    """
                ),
                {"run_id": uid},
            ).mappings()
        return {
            "by_category": [_json_ready(dict(row)) for row in category_rows],
            "by_role": [_json_ready(dict(row)) for row in role_rows],
            "by_model": [_json_ready(dict(row)) for row in model_rows],
        }
    except Exception as exc:
        logger.warning("Promptfoo breakdowns unavailable for %s: %s", run_id, exc)
        return {"by_category": [], "by_role": [], "by_model": []}


@router.get("/promptfoo/runs/{run_id}/failures")
def get_promptfoo_failures(run_id: str, limit: int = Query(100, ge=1, le=500)):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT
                        test_index,
                        description,
                        COALESCE(NULLIF(split_part(description, ':', 1), ''), 'Uncategorized') AS category,
                        success,
                        score,
                        latency_ms,
                        role,
                        chunks_used,
                        source_count,
                        model_name,
                        assertion_failures,
                        error_message,
                        question,
                        answer_length
                    FROM promptfoo_eval_results
                    WHERE run_id = :run_id
                    ORDER BY
                        CASE WHEN success THEN 1 ELSE 0 END,
                        assertion_failures DESC,
                        score ASC NULLS LAST,
                        test_index
                    LIMIT :limit
                    """
                ),
                {"run_id": uid, "limit": limit},
            ).mappings()
        return {"failures": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Promptfoo failures unavailable for %s: %s", run_id, exc)
        return {"failures": []}


@router.get("/chunking/runs")
def list_chunking_runs(limit: int = Query(25, ge=1, le=100)):
    try:
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM chunking_eval_run_summary
                    ORDER BY started_at DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            ).mappings()
        return {"runs": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Chunking evaluation runs unavailable: %s", exc)
        return {"runs": []}


@router.get("/chunking/runs/{run_id}")
def get_chunking_run(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            row = conn.execute(
                text("SELECT * FROM chunking_eval_run_summary WHERE comparison_run_id = :run_id"),
                {"run_id": uid},
            ).mappings().first()
        return {"summary": _json_ready(dict(row)) if row else None}
    except Exception as exc:
        logger.warning("Chunking evaluation run unavailable for %s: %s", run_id, exc)
        return {"summary": None}


@router.get("/chunking/runs/{run_id}/strategies")
def get_chunking_strategy_summaries(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM chunking_eval_strategy_summary
                    WHERE comparison_run_id = :run_id
                    ORDER BY overall_score DESC NULLS LAST, strategy_name
                    """
                ),
                {"run_id": uid},
            ).mappings()
        return {"strategies": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Chunking strategy summaries unavailable for %s: %s", run_id, exc)
        return {"strategies": []}


@router.get("/chunking/runs/{run_id}/metrics")
def get_chunking_metric_comparison(run_id: str):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM chunking_eval_metric_comparison
                    WHERE comparison_run_id = :run_id
                    ORDER BY
                        CASE metric_category
                            WHEN 'structural' THEN 1
                            WHEN 'rag' THEN 2
                            WHEN 'governance' THEN 3
                            WHEN 'operational' THEN 4
                            ELSE 5
                        END,
                        metric_name,
                        strategy_name
                    """
                ),
                {"run_id": uid},
            ).mappings()
        return {"metrics": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Chunking metric comparison unavailable for %s: %s", run_id, exc)
        return {"metrics": []}


@router.get("/chunking/runs/{run_id}/documents")
def get_chunking_document_results(run_id: str, limit: int = Query(100, ge=1, le=500)):
    try:
        uid = str(UUID(str(run_id)))
        with _engine().connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM chunking_eval_document_summary
                    WHERE comparison_run_id = :run_id
                    ORDER BY file_name
                    LIMIT :limit
                    """
                ),
                {"run_id": uid, "limit": limit},
            ).mappings()
        return {"documents": [_json_ready(dict(row)) for row in rows]}
    except Exception as exc:
        logger.warning("Chunking document results unavailable for %s: %s", run_id, exc)
        return {"documents": []}


def _llm_usage_filters(
    task_type: str | None,
    model_name: str | None,
    provider: str | None,
    time_window: str,
) -> tuple[str, dict[str, Any]]:
    filters = []
    params: dict[str, Any] = {}
    if task_type and task_type != "all":
        filters.append("task_type = :task_type")
        params["task_type"] = task_type
    if model_name and model_name != "all":
        filters.append("model_name = :model_name")
        params["model_name"] = model_name
    if provider and provider != "all":
        filters.append("provider = :provider")
        params["provider"] = provider
    if time_window in {"24h", "7d", "30d"}:
        intervals = {"24h": "24 hours", "7d": "7 days", "30d": "30 days"}
        filters.append(f"created_at >= now() - interval '{intervals[time_window]}'")
    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
    return where_clause, params


def _collapse_breakdowns(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        group_key = str(row.get(key) or "unknown")
        groups.setdefault(group_key, []).append(row)

    collapsed = []
    for group_key, group_rows in groups.items():
        total = sum(int(row.get("total_meetings") or 0) for row in group_rows)
        collapsed.append({
            "group": group_key,
            "total_meetings": total,
            "summary_present_rate": _weighted(group_rows, "summary_present_rate"),
            "decision_f1": _weighted(group_rows, "decision_f1"),
            "action_item_f1": _weighted(group_rows, "action_item_f1"),
            "open_question_f1": _weighted(group_rows, "open_question_f1"),
            "speaker_attribution_accuracy": _weighted(group_rows, "speaker_attribution_accuracy"),
            "source_quote_support_rate": _weighted(group_rows, "source_quote_support_rate"),
            "invalid_json_rate": _weighted(group_rows, "invalid_json_rate"),
            "error_rate": _weighted(group_rows, "error_rate"),
        })
    return sorted(collapsed, key=lambda item: item["group"])


def _weighted(rows: list[dict[str, Any]], field: str) -> float | None:
    numerator = 0.0
    denominator = 0
    for row in rows:
        value = row.get(field)
        weight = int(row.get("total_meetings") or 0)
        if value is None or weight <= 0:
            continue
        numerator += float(value) * weight
        denominator += weight
    return numerator / denominator if denominator else None


def _json_ready(value: Any):
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    if isinstance(value, tuple):
        return [_json_ready(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    return value
