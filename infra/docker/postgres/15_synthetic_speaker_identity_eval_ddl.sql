-- ============================================================
-- Synthetic Speaker Identity Evaluation
-- ============================================================

CREATE TABLE IF NOT EXISTS synthetic_speaker_profiles (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    speaker_code            TEXT UNIQUE NOT NULL,
    english_name            TEXT NOT NULL,
    arabic_name             TEXT,
    canonical_profile_text  TEXT NOT NULL,
    embedding               JSONB,
    embedding_model         TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS synthetic_speaker_identity_eval (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id              UUID REFERENCES sample_meetings_for_evaluation(id),
    local_speaker_id        TEXT NOT NULL,
    local_speaker_name      TEXT,
    predicted_speaker_code  TEXT,
    expected_speaker_code   TEXT,
    similarity_score        FLOAT,
    embedding_model         TEXT,
    match_status            TEXT NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_synthetic_speaker_identity_eval_status
        CHECK (match_status IN ('correct', 'incorrect', 'unknown'))
);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_profiles_speaker_code
    ON synthetic_speaker_profiles(speaker_code);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_identity_eval_meeting_id
    ON synthetic_speaker_identity_eval(meeting_id);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_identity_eval_predicted
    ON synthetic_speaker_identity_eval(predicted_speaker_code);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_identity_eval_expected
    ON synthetic_speaker_identity_eval(expected_speaker_code);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_identity_eval_status
    ON synthetic_speaker_identity_eval(match_status);

CREATE INDEX IF NOT EXISTS idx_synthetic_speaker_identity_eval_created_at
    ON synthetic_speaker_identity_eval(created_at);
