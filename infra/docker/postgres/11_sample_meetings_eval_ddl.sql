-- ============================================================
-- Synthetic Meeting Evaluation Data
-- ============================================================

CREATE TABLE IF NOT EXISTS sample_meetings_for_evaluation (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                  TEXT NOT NULL,
    minio_bucket            TEXT NOT NULL,
    minio_key               TEXT NOT NULL,
    file_name               TEXT NOT NULL,
    meeting_title           TEXT NOT NULL,
    meeting_type            TEXT NOT NULL,
    language                TEXT NOT NULL,
    duration_minutes        INTEGER NOT NULL,
    speaker_count           INTEGER NOT NULL,
    speakers                JSONB NOT NULL,
    transcript_segments     JSONB NOT NULL,
    full_transcript         TEXT NOT NULL,
    gold_summary            TEXT,
    gold_decisions          JSONB NOT NULL DEFAULT '[]'::jsonb,
    gold_action_items       JSONB NOT NULL DEFAULT '[]'::jsonb,
    gold_open_questions     JSONB NOT NULL DEFAULT '[]'::jsonb,
    noise_level             TEXT,
    noise_profile           JSONB NOT NULL DEFAULT '{}'::jsonb,
    model_name              TEXT NOT NULL,
    prompt_version          TEXT,
    file_size_bytes         BIGINT NOT NULL,
    content_sha256          TEXT NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    uploaded_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_active               BOOLEAN NOT NULL DEFAULT true,
    CONSTRAINT uq_sample_meetings_for_evaluation_minio_key UNIQUE (minio_key)
);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_run_id
    ON sample_meetings_for_evaluation(run_id);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_language
    ON sample_meetings_for_evaluation(language);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_meeting_type
    ON sample_meetings_for_evaluation(meeting_type);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_noise_level
    ON sample_meetings_for_evaluation(noise_level);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_model_name
    ON sample_meetings_for_evaluation(model_name);

CREATE INDEX IF NOT EXISTS idx_sample_meetings_eval_created_at
    ON sample_meetings_for_evaluation(created_at);
