-- ============================================================
-- Meeting Intelligence Evaluation
-- ============================================================

CREATE TABLE IF NOT EXISTS meeting_eval_runs (
    run_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_name         TEXT,
    dataset_run_id   TEXT,
    dataset_name     TEXT NOT NULL DEFAULT 'sample_meetings_for_evaluation',
    model_name       TEXT NOT NULL,
    provider         TEXT NOT NULL DEFAULT 'ollama',
    prompt_version   TEXT,
    config           JSONB NOT NULL DEFAULT '{}'::jsonb,
    status           TEXT NOT NULL DEFAULT 'running',
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at     TIMESTAMPTZ,
    error_message    TEXT
);

CREATE TABLE IF NOT EXISTS meeting_eval_results (
    id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    eval_run_id                 UUID NOT NULL REFERENCES meeting_eval_runs(run_id) ON DELETE CASCADE,
    meeting_id                  TEXT NOT NULL,
    source_run_id               TEXT,
    minio_key                   TEXT,
    language                    TEXT,
    meeting_type                TEXT,
    noise_level                 TEXT,
    model_name                  TEXT NOT NULL,
    provider                    TEXT NOT NULL,

    summary_pred                TEXT,
    decisions_pred              JSONB,
    action_items_pred           JSONB,
    open_questions_pred         JSONB,
    speaker_attribution_pred    JSONB,

    gold_summary                TEXT,
    gold_decisions              JSONB,
    gold_action_items           JSONB,
    gold_open_questions         JSONB,
    speakers                    JSONB,

    raw_response                JSONB,
    parsed_response             JSONB,
    is_valid_json               BOOLEAN,
    parse_error                 TEXT,
    latency_ms                  INTEGER,
    error_message               TEXT,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_eval_run_id
    ON meeting_eval_results(eval_run_id);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_meeting_id
    ON meeting_eval_results(meeting_id);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_language
    ON meeting_eval_results(language);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_meeting_type
    ON meeting_eval_results(meeting_type);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_noise_level
    ON meeting_eval_results(noise_level);

CREATE INDEX IF NOT EXISTS idx_meeting_eval_results_model_name
    ON meeting_eval_results(model_name);
