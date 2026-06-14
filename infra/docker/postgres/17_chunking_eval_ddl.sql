-- ============================================================
-- Chunking Evaluation Metrics
-- ============================================================

CREATE TABLE IF NOT EXISTS chunking_eval_runs (
    comparison_run_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_name                 TEXT,
    data_dir                 TEXT,
    document_count           INTEGER NOT NULL DEFAULT 0,
    status                   TEXT NOT NULL DEFAULT 'running'
                             CHECK (status IN ('running','completed','failed','error')),
    config_json              JSONB NOT NULL DEFAULT '{}'::jsonb,
    notes                    TEXT,
    started_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at             TIMESTAMPTZ,
    error_message            TEXT
);

CREATE TABLE IF NOT EXISTS chunking_eval_strategy_results (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    comparison_run_id        UUID NOT NULL REFERENCES chunking_eval_runs(comparison_run_id) ON DELETE CASCADE,
    strategy_name            TEXT NOT NULL,
    strategy_version         TEXT NOT NULL DEFAULT '1.0',
    chunker_name             TEXT,
    overall_score            DOUBLE PRECISION NOT NULL,
    structural_score         DOUBLE PRECISION NOT NULL,
    rag_score                DOUBLE PRECISION NOT NULL,
    governance_score         DOUBLE PRECISION NOT NULL,
    operational_score        DOUBLE PRECISION NOT NULL,
    total_chunks             INTEGER NOT NULL DEFAULT 0,
    avg_tokens_per_chunk     DOUBLE PRECISION,
    avg_processing_time_ms_per_doc DOUBLE PRECISION,
    storage_estimate_chars   BIGINT,
    estimated_embedding_calls INTEGER,
    metrics_json             JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_chunking_eval_strategy UNIQUE (comparison_run_id, strategy_name)
);

CREATE TABLE IF NOT EXISTS chunking_eval_document_results (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    comparison_run_id        UUID NOT NULL REFERENCES chunking_eval_runs(comparison_run_id) ON DELETE CASCADE,
    file_name                TEXT NOT NULL,
    doc_type                 TEXT,
    language                 TEXT,
    text_chars               INTEGER,
    legacy_chunks            INTEGER,
    smart_chunks             INTEGER,
    smart_strategy           TEXT,
    smart_valid              BOOLEAN,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_chunking_eval_doc UNIQUE (comparison_run_id, file_name)
);

CREATE INDEX IF NOT EXISTS idx_chunking_eval_runs_started_at
    ON chunking_eval_runs(started_at DESC);

CREATE INDEX IF NOT EXISTS idx_chunking_eval_strategy_run
    ON chunking_eval_strategy_results(comparison_run_id);

CREATE INDEX IF NOT EXISTS idx_chunking_eval_document_run
    ON chunking_eval_document_results(comparison_run_id);

CREATE OR REPLACE VIEW chunking_eval_run_summary AS
SELECT
    r.comparison_run_id,
    r.run_name,
    r.data_dir,
    r.document_count,
    r.status,
    r.config_json,
    r.notes,
    r.started_at,
    r.completed_at,
    r.error_message,
    COUNT(s.id)::INTEGER AS strategy_count,
    MAX(s.overall_score) AS best_overall_score,
    (
        SELECT s2.strategy_name
        FROM chunking_eval_strategy_results s2
        WHERE s2.comparison_run_id = r.comparison_run_id
        ORDER BY s2.overall_score DESC NULLS LAST, s2.strategy_name
        LIMIT 1
    ) AS winning_strategy,
    COALESCE(SUM(s.total_chunks), 0)::INTEGER AS total_chunks_generated
FROM chunking_eval_runs r
LEFT JOIN chunking_eval_strategy_results s
    ON s.comparison_run_id = r.comparison_run_id
GROUP BY r.comparison_run_id;

CREATE OR REPLACE VIEW chunking_eval_strategy_summary AS
SELECT
    r.comparison_run_id,
    r.run_name,
    r.data_dir,
    r.document_count,
    r.status,
    r.started_at,
    r.completed_at,
    s.strategy_name,
    s.strategy_version,
    s.chunker_name,
    s.overall_score,
    s.structural_score,
    s.rag_score,
    s.governance_score,
    s.operational_score,
    s.total_chunks,
    s.avg_tokens_per_chunk,
    s.avg_processing_time_ms_per_doc,
    s.storage_estimate_chars,
    s.estimated_embedding_calls,
    s.metrics_json
FROM chunking_eval_runs r
JOIN chunking_eval_strategy_results s
    ON s.comparison_run_id = r.comparison_run_id;

CREATE OR REPLACE VIEW chunking_eval_metric_comparison AS
SELECT
    s.comparison_run_id,
    s.strategy_name,
    metric.key AS metric_name,
    CASE
        WHEN metric.key IN (
            'chunk_count_per_doc',
            'avg_tokens_per_chunk',
            'pct_small_chunks',
            'pct_large_chunks',
            'pct_sentence_breaks',
            'pct_clause_breaks',
            'pct_missing_metadata'
        ) THEN 'structural'
        WHEN metric.key IN (
            'citation_traceability_score',
            'context_completeness_score',
            'chunk_self_containment_score'
        ) THEN 'rag'
        WHEN metric.key IN (
            'pct_chunks_with_doc_trace',
            'pct_chunks_with_page_or_time_ref',
            'pct_chunks_with_required_acl_inheritance_placeholder',
            'pct_chunks_with_section_or_speaker_context'
        ) THEN 'governance'
        WHEN metric.key IN (
            'total_chunks_generated',
            'average_processing_time_ms_per_doc',
            'storage_estimate_chars',
            'estimated_embedding_calls'
        ) THEN 'operational'
        ELSE 'other'
    END AS metric_category,
    (metric.value #>> '{}')::DOUBLE PRECISION AS metric_value
FROM chunking_eval_strategy_results s
CROSS JOIN LATERAL jsonb_each(s.metrics_json) AS metric(key, value);

CREATE OR REPLACE VIEW chunking_eval_document_summary AS
SELECT
    d.*,
    (COALESCE(d.smart_chunks, 0) - COALESCE(d.legacy_chunks, 0)) AS chunk_delta
FROM chunking_eval_document_results d;
