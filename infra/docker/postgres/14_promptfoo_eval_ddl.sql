-- ============================================================
-- Promptfoo Evaluation Metrics
-- ============================================================

CREATE TABLE IF NOT EXISTS promptfoo_eval_runs (
    run_id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline_context          JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_path               TEXT NOT NULL,
    output_path               TEXT NOT NULL,
    status                    TEXT NOT NULL DEFAULT 'running'
                              CHECK (status IN ('running','completed','failed','error')),
    total_tests               INTEGER NOT NULL DEFAULT 0,
    passed_tests              INTEGER NOT NULL DEFAULT 0,
    failed_tests              INTEGER NOT NULL DEFAULT 0,
    pass_rate                 DOUBLE PRECISION,
    average_score             DOUBLE PRECISION,
    command                   TEXT[] NOT NULL DEFAULT '{}',
    return_code               INTEGER,
    stdout_excerpt            TEXT,
    stderr_excerpt            TEXT,
    error_message             TEXT,
    started_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at              TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS promptfoo_eval_results (
    id                        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                    UUID NOT NULL REFERENCES promptfoo_eval_runs(run_id) ON DELETE CASCADE,
    test_index                INTEGER NOT NULL,
    description               TEXT,
    success                   BOOLEAN NOT NULL DEFAULT false,
    score                     DOUBLE PRECISION,
    latency_ms                INTEGER,
    question                  TEXT,
    top_k                     INTEGER,
    role                      TEXT,
    chunks_used               INTEGER,
    source_count              INTEGER,
    model_name                TEXT,
    answer_length             INTEGER,
    output                    JSONB NOT NULL DEFAULT '{}'::jsonb,
    sources                   JSONB NOT NULL DEFAULT '[]'::jsonb,
    assertions                JSONB NOT NULL DEFAULT '[]'::jsonb,
    assertion_failures        INTEGER NOT NULL DEFAULT 0,
    error_message             TEXT,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_promptfoo_eval_results_run_index UNIQUE (run_id, test_index)
);

CREATE INDEX IF NOT EXISTS idx_promptfoo_eval_runs_status
    ON promptfoo_eval_runs(status);

CREATE INDEX IF NOT EXISTS idx_promptfoo_eval_runs_started_at
    ON promptfoo_eval_runs(started_at DESC);

CREATE INDEX IF NOT EXISTS idx_promptfoo_eval_results_run_id
    ON promptfoo_eval_results(run_id);

CREATE INDEX IF NOT EXISTS idx_promptfoo_eval_results_success
    ON promptfoo_eval_results(success);

CREATE OR REPLACE VIEW promptfoo_eval_run_summary AS
SELECT
    r.run_id,
    r.status,
    r.config_path,
    r.output_path,
    r.total_tests,
    r.passed_tests,
    r.failed_tests,
    r.pass_rate,
    r.average_score,
    r.return_code,
    r.error_message,
    r.pipeline_context,
    r.started_at,
    r.completed_at,
    COALESCE(AVG(res.latency_ms), 0) AS avg_latency_ms,
    COALESCE(SUM(res.chunks_used), 0)::INTEGER AS total_chunks_used,
    COALESCE(AVG(res.source_count), 0) AS avg_source_count,
    COALESCE(SUM(res.assertion_failures), 0)::INTEGER AS total_assertion_failures
FROM promptfoo_eval_runs r
LEFT JOIN promptfoo_eval_results res ON res.run_id = r.run_id
GROUP BY r.run_id;
