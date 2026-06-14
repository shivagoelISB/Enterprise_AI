-- ============================================================
-- Meeting Intelligence Evaluation Summary Views
-- ============================================================

CREATE OR REPLACE VIEW meeting_eval_result_metric_values AS
SELECT
    res.*,
    COALESCE((res.parsed_response #>> '{decisions,metrics,predicted_decision_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.decisions_pred, '[]'::jsonb))) AS predicted_decision_count,
    COALESCE((res.parsed_response #>> '{decisions,metrics,gold_decision_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.gold_decisions, '[]'::jsonb))) AS gold_decision_count,
    COALESCE((res.parsed_response #>> '{decisions,metrics,rough_semantic_match_count}')::DOUBLE PRECISION, 0) AS decision_match_count,
    COALESCE((res.parsed_response #>> '{decisions,metrics,exact_source_quote_match_count}')::DOUBLE PRECISION, 0) AS decision_source_quote_match_count,

    COALESCE((res.parsed_response #>> '{action_items,metrics,predicted_action_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.action_items_pred, '[]'::jsonb))) AS predicted_action_count,
    COALESCE((res.parsed_response #>> '{action_items,metrics,gold_action_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.gold_action_items, '[]'::jsonb))) AS gold_action_count,
    COALESCE((res.parsed_response #>> '{action_items,metrics,rough_title_match_count}')::DOUBLE PRECISION, 0) AS action_match_count,
    COALESCE((res.parsed_response #>> '{action_items,metrics,source_quote_exact_or_substring_match_count}')::DOUBLE PRECISION, 0) AS action_source_quote_match_count,

    COALESCE((res.parsed_response #>> '{open_questions,metrics,predicted_open_question_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.open_questions_pred, '[]'::jsonb))) AS predicted_open_question_count,
    COALESCE((res.parsed_response #>> '{open_questions,metrics,gold_open_question_count}')::DOUBLE PRECISION, jsonb_array_length(COALESCE(res.gold_open_questions, '[]'::jsonb))) AS gold_open_question_count,
    COALESCE((res.parsed_response #>> '{open_questions,metrics,rough_question_match_count}')::DOUBLE PRECISION, 0) AS open_question_match_count,
    COALESCE((res.parsed_response #>> '{open_questions,metrics,source_quote_match_count}')::DOUBLE PRECISION, 0) AS open_question_source_quote_match_count,

    (res.parsed_response #>> '{speaker_attribution,metrics,valid_speaker_id_rate}')::DOUBLE PRECISION AS valid_speaker_id_rate,
    (res.parsed_response #>> '{speaker_attribution,metrics,known_owner_match_rate}')::DOUBLE PRECISION AS known_owner_match_rate
FROM meeting_eval_results res;

CREATE OR REPLACE VIEW meeting_eval_run_summary AS
SELECT
    r.run_id AS eval_run_id,
    r.run_name,
    r.model_name,
    r.provider,
    r.dataset_run_id,
    r.status,
    r.started_at,
    r.completed_at,
    COUNT(res.id)::INTEGER AS total_meetings,
    ARRAY_REMOVE(ARRAY_AGG(DISTINCT res.language), NULL) AS languages,
    ARRAY_REMOVE(ARRAY_AGG(DISTINCT res.meeting_type), NULL) AS meeting_types,
    ARRAY_REMOVE(ARRAY_AGG(DISTINCT res.noise_level), NULL) AS noise_levels,
    AVG(CASE WHEN res.summary_pred IS NOT NULL AND length(trim(res.summary_pred)) > 0 THEN 1.0 ELSE 0.0 END) AS summary_present_rate,
    AVG(array_length(regexp_split_to_array(trim(COALESCE(res.summary_pred, '')), '[[:space:]]+'), 1)) FILTER (
        WHERE res.summary_pred IS NOT NULL AND length(trim(res.summary_pred)) > 0
    ) AS avg_summary_words,
    SUM(res.decision_match_count) / NULLIF(SUM(res.predicted_decision_count), 0) AS decision_precision,
    SUM(res.decision_match_count) / NULLIF(SUM(res.gold_decision_count), 0) AS decision_recall,
    CASE
        WHEN (SUM(res.decision_match_count) / NULLIF(SUM(res.predicted_decision_count), 0))
           + (SUM(res.decision_match_count) / NULLIF(SUM(res.gold_decision_count), 0)) > 0
        THEN 2
           * (SUM(res.decision_match_count) / NULLIF(SUM(res.predicted_decision_count), 0))
           * (SUM(res.decision_match_count) / NULLIF(SUM(res.gold_decision_count), 0))
           / (
                (SUM(res.decision_match_count) / NULLIF(SUM(res.predicted_decision_count), 0))
              + (SUM(res.decision_match_count) / NULLIF(SUM(res.gold_decision_count), 0))
             )
        ELSE 0
    END AS decision_f1,
    SUM(res.action_match_count) / NULLIF(SUM(res.predicted_action_count), 0) AS action_item_precision,
    SUM(res.action_match_count) / NULLIF(SUM(res.gold_action_count), 0) AS action_item_recall,
    CASE
        WHEN (SUM(res.action_match_count) / NULLIF(SUM(res.predicted_action_count), 0))
           + (SUM(res.action_match_count) / NULLIF(SUM(res.gold_action_count), 0)) > 0
        THEN 2
           * (SUM(res.action_match_count) / NULLIF(SUM(res.predicted_action_count), 0))
           * (SUM(res.action_match_count) / NULLIF(SUM(res.gold_action_count), 0))
           / (
                (SUM(res.action_match_count) / NULLIF(SUM(res.predicted_action_count), 0))
              + (SUM(res.action_match_count) / NULLIF(SUM(res.gold_action_count), 0))
             )
        ELSE 0
    END AS action_item_f1,
    SUM(res.open_question_match_count) / NULLIF(SUM(res.predicted_open_question_count), 0) AS open_question_precision,
    SUM(res.open_question_match_count) / NULLIF(SUM(res.gold_open_question_count), 0) AS open_question_recall,
    CASE
        WHEN (SUM(res.open_question_match_count) / NULLIF(SUM(res.predicted_open_question_count), 0))
           + (SUM(res.open_question_match_count) / NULLIF(SUM(res.gold_open_question_count), 0)) > 0
        THEN 2
           * (SUM(res.open_question_match_count) / NULLIF(SUM(res.predicted_open_question_count), 0))
           * (SUM(res.open_question_match_count) / NULLIF(SUM(res.gold_open_question_count), 0))
           / (
                (SUM(res.open_question_match_count) / NULLIF(SUM(res.predicted_open_question_count), 0))
              + (SUM(res.open_question_match_count) / NULLIF(SUM(res.gold_open_question_count), 0))
             )
        ELSE 0
    END AS open_question_f1,
    AVG(COALESCE(res.known_owner_match_rate, res.valid_speaker_id_rate)) AS speaker_attribution_accuracy,
    (
        SUM(res.decision_source_quote_match_count)
      + SUM(res.action_source_quote_match_count)
      + SUM(res.open_question_source_quote_match_count)
    ) / NULLIF(
        SUM(res.predicted_decision_count)
      + SUM(res.predicted_action_count)
      + SUM(res.predicted_open_question_count),
        0
    ) AS source_quote_support_rate,
    AVG(CASE WHEN res.is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN res.error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate,
    AVG(res.latency_ms) AS avg_latency_ms
FROM meeting_eval_runs r
LEFT JOIN meeting_eval_result_metric_values res ON res.eval_run_id = r.run_id
GROUP BY r.run_id, r.run_name, r.model_name, r.provider, r.dataset_run_id, r.status, r.started_at, r.completed_at;

CREATE OR REPLACE VIEW meeting_eval_breakdown_summary AS
SELECT
    eval_run_id,
    language,
    meeting_type,
    noise_level,
    COUNT(id)::INTEGER AS total_meetings,
    AVG(CASE WHEN summary_pred IS NOT NULL AND length(trim(summary_pred)) > 0 THEN 1.0 ELSE 0.0 END) AS summary_present_rate,
    CASE
        WHEN (SUM(decision_match_count) / NULLIF(SUM(predicted_decision_count), 0))
           + (SUM(decision_match_count) / NULLIF(SUM(gold_decision_count), 0)) > 0
        THEN 2
           * (SUM(decision_match_count) / NULLIF(SUM(predicted_decision_count), 0))
           * (SUM(decision_match_count) / NULLIF(SUM(gold_decision_count), 0))
           / (
                (SUM(decision_match_count) / NULLIF(SUM(predicted_decision_count), 0))
              + (SUM(decision_match_count) / NULLIF(SUM(gold_decision_count), 0))
             )
        ELSE 0
    END AS decision_f1,
    CASE
        WHEN (SUM(action_match_count) / NULLIF(SUM(predicted_action_count), 0))
           + (SUM(action_match_count) / NULLIF(SUM(gold_action_count), 0)) > 0
        THEN 2
           * (SUM(action_match_count) / NULLIF(SUM(predicted_action_count), 0))
           * (SUM(action_match_count) / NULLIF(SUM(gold_action_count), 0))
           / (
                (SUM(action_match_count) / NULLIF(SUM(predicted_action_count), 0))
              + (SUM(action_match_count) / NULLIF(SUM(gold_action_count), 0))
             )
        ELSE 0
    END AS action_item_f1,
    CASE
        WHEN (SUM(open_question_match_count) / NULLIF(SUM(predicted_open_question_count), 0))
           + (SUM(open_question_match_count) / NULLIF(SUM(gold_open_question_count), 0)) > 0
        THEN 2
           * (SUM(open_question_match_count) / NULLIF(SUM(predicted_open_question_count), 0))
           * (SUM(open_question_match_count) / NULLIF(SUM(gold_open_question_count), 0))
           / (
                (SUM(open_question_match_count) / NULLIF(SUM(predicted_open_question_count), 0))
              + (SUM(open_question_match_count) / NULLIF(SUM(gold_open_question_count), 0))
             )
        ELSE 0
    END AS open_question_f1,
    AVG(COALESCE(known_owner_match_rate, valid_speaker_id_rate)) AS speaker_attribution_accuracy,
    (
        SUM(decision_source_quote_match_count)
      + SUM(action_source_quote_match_count)
      + SUM(open_question_source_quote_match_count)
    ) / NULLIF(
        SUM(predicted_decision_count)
      + SUM(predicted_action_count)
      + SUM(predicted_open_question_count),
        0
    ) AS source_quote_support_rate,
    AVG(CASE WHEN is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate
FROM meeting_eval_result_metric_values
GROUP BY eval_run_id, language, meeting_type, noise_level;

DROP VIEW IF EXISTS meeting_llm_usage_daily;
DROP VIEW IF EXISTS meeting_llm_usage_summary;

CREATE OR REPLACE VIEW meeting_llm_usage_summary AS
SELECT
    run_id,
    task_type,
    provider,
    model_name,
    COUNT(*)::INTEGER AS total_calls,
    COUNT(*) FILTER (WHERE success)::INTEGER AS successful_calls,
    COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
    SUM(total_tokens) AS total_tokens,
    SUM(input_tokens) AS input_tokens,
    SUM(output_tokens) AS output_tokens,
    AVG(total_tokens) AS avg_tokens_per_call,
    SUM(latency_ms) AS total_latency_ms,
    AVG(latency_ms) AS avg_latency_ms,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE latency_ms IS NOT NULL) AS p50_latency_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
    SUM(estimated_energy_wh) AS total_estimated_energy_wh,
    SUM(estimated_co2e_g) AS total_estimated_co2e_g,
    COALESCE(COUNT(*) FILTER (WHERE cache_hit)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS cache_hit_rate,
    COALESCE(
        SUM(CASE WHEN retry_count > 0 OR NOT success THEN COALESCE(total_tokens, 0) ELSE 0 END)::DOUBLE PRECISION
        / NULLIF(SUM(total_tokens), 0),
        0
    ) AS retry_waste_rate
FROM llm_call_events
WHERE task_type IN (
    'synthetic_meeting_generation',
    'meeting_summary',
    'meeting_decision_extraction',
    'meeting_action_item_extraction',
    'meeting_open_question_extraction',
    'meeting_speaker_attribution',
    'meeting_intelligence_bundle'
)
GROUP BY run_id, task_type, provider, model_name;

CREATE OR REPLACE VIEW meeting_llm_usage_daily AS
SELECT
    date_trunc('day', created_at) AS usage_day,
    task_type,
    provider,
    model_name,
    COUNT(*)::INTEGER AS total_calls,
    SUM(total_tokens) AS total_tokens,
    AVG(latency_ms) AS avg_latency_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
    SUM(estimated_energy_wh) AS total_estimated_energy_wh,
    SUM(estimated_co2e_g) AS total_estimated_co2e_g,
    COALESCE(COUNT(*) FILTER (WHERE NOT success)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS failure_rate,
    COALESCE(COUNT(*) FILTER (WHERE cache_hit)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS cache_hit_rate
FROM llm_call_events
WHERE task_type IN (
    'synthetic_meeting_generation',
    'meeting_summary',
    'meeting_decision_extraction',
    'meeting_action_item_extraction',
    'meeting_open_question_extraction',
    'meeting_speaker_attribution',
    'meeting_intelligence_bundle'
)
GROUP BY date_trunc('day', created_at), task_type, provider, model_name;
