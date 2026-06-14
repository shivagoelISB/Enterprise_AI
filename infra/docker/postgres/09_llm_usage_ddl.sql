-- ============================================================
-- LLM Usage / ESG Observability
-- ============================================================

CREATE TABLE IF NOT EXISTS llm_call_events (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                   TEXT,
    task_type                TEXT NOT NULL,
    provider                 TEXT NOT NULL,
    model_name               TEXT NOT NULL,
    language                 TEXT,
    document_id              TEXT,
    minio_key                TEXT,
    input_tokens             INTEGER,
    output_tokens            INTEGER,
    total_tokens             INTEGER,
    latency_ms               INTEGER,
    success                  BOOLEAN NOT NULL DEFAULT true,
    retry_count              INTEGER NOT NULL DEFAULT 0,
    cache_hit                BOOLEAN NOT NULL DEFAULT false,
    error_message            TEXT,
    estimated_energy_wh      DOUBLE PRECISION,
    estimated_co2e_g         DOUBLE PRECISION,
    metadata                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_run_id
    ON llm_call_events(run_id);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_task_type
    ON llm_call_events(task_type);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_provider
    ON llm_call_events(provider);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_model_name
    ON llm_call_events(model_name);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_created_at
    ON llm_call_events(created_at);

CREATE INDEX IF NOT EXISTS idx_llm_call_events_success
    ON llm_call_events(success);

CREATE OR REPLACE VIEW llm_usage_run_summary AS
SELECT
    run_id,
    task_type,
    provider,
    model_name,
    COUNT(*)::INTEGER AS total_calls,
    COUNT(*) FILTER (WHERE success)::INTEGER AS successful_calls,
    COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
    COUNT(*) FILTER (WHERE cache_hit)::INTEGER AS cache_hits,
    COALESCE(COUNT(*) FILTER (WHERE cache_hit)::DOUBLE PRECISION / NULLIF(COUNT(*), 0), 0) AS cache_hit_rate,
    SUM(input_tokens) AS total_input_tokens,
    SUM(output_tokens) AS total_output_tokens,
    SUM(total_tokens) AS total_tokens,
    SUM(latency_ms) AS total_latency_ms,
    AVG(latency_ms) AS avg_latency_ms,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) AS p50_latency_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms,
    SUM(estimated_energy_wh) AS total_estimated_energy_wh,
    SUM(estimated_co2e_g) AS total_estimated_co2e_g
FROM llm_call_events
GROUP BY run_id, task_type, provider, model_name;

CREATE OR REPLACE VIEW llm_usage_doc_summary AS
SELECT
    run_id,
    task_type,
    document_id,
    minio_key,
    provider,
    model_name,
    SUM(total_tokens) AS total_tokens_per_doc,
    SUM(latency_ms) AS latency_ms_per_doc,
    SUM(estimated_energy_wh) AS estimated_energy_wh_per_doc,
    SUM(estimated_co2e_g) AS estimated_co2e_g_per_doc,
    COUNT(*) FILTER (WHERE NOT success)::INTEGER AS failed_calls,
    SUM(retry_count) AS retry_count
FROM llm_call_events
GROUP BY run_id, task_type, document_id, minio_key, provider, model_name;

CREATE OR REPLACE VIEW llm_usage_grafana_metrics AS
WITH grouped AS (
    SELECT
        run_id,
        task_type,
        provider,
        model_name,
        COUNT(*)::DOUBLE PRECISION AS total_calls,
        COUNT(DISTINCT COALESCE(document_id, minio_key)) FILTER (
            WHERE COALESCE(document_id, minio_key) IS NOT NULL
        )::DOUBLE PRECISION AS doc_count,
        COUNT(*) FILTER (WHERE NOT success)::DOUBLE PRECISION AS failed_calls,
        COUNT(*) FILTER (WHERE cache_hit)::DOUBLE PRECISION AS cache_hits,
        SUM(CASE WHEN retry_count > 0 OR NOT success THEN COALESCE(total_tokens, 0) ELSE 0 END)::DOUBLE PRECISION AS retry_failure_tokens,
        SUM(total_tokens)::DOUBLE PRECISION AS total_tokens,
        SUM(latency_ms)::DOUBLE PRECISION AS total_latency_ms,
        SUM(estimated_energy_wh)::DOUBLE PRECISION AS total_estimated_energy_wh,
        SUM(estimated_co2e_g)::DOUBLE PRECISION AS total_estimated_co2e_g
    FROM llm_call_events
    GROUP BY run_id, task_type, provider, model_name
)
SELECT
    run_id,
    task_type,
    provider,
    model_name,
    total_tokens / NULLIF(doc_count, 0) AS tokens_per_doc,
    total_latency_ms / NULLIF(doc_count, 0) AS latency_per_doc,
    total_estimated_energy_wh / NULLIF(doc_count, 0) AS estimated_energy_wh_per_doc,
    total_estimated_co2e_g / NULLIF(doc_count, 0) AS estimated_co2e_g_per_doc,
    failed_calls / NULLIF(total_calls, 0) AS failure_rate,
    retry_failure_tokens / NULLIF(total_tokens, 0) AS retry_waste_rate,
    cache_hits / NULLIF(total_calls, 0) AS cache_hit_rate
FROM grouped;
