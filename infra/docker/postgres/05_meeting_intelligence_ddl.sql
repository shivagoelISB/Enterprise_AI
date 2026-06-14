-- ============================================================
-- Meeting Intelligence Schema — DDL
-- Enterprise AI Platform
--
-- Tables:
--   meetings               — meeting metadata + recording reference
--   meeting_participants   — attendees per meeting
--   transcripts            — full transcript per meeting
--   transcript_segments    — speaker-diarised segments linked to Milvus chunks
--   meeting_summaries      — AI-generated summaries (brief/detailed/bullet)
--   action_items           — extracted action items with assignments
-- ============================================================

-- ============================================================
-- meetings
-- ============================================================
CREATE TABLE IF NOT EXISTS meetings (
    meeting_id       UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    title            TEXT         NOT NULL,
    organizer_id     UUID         REFERENCES users(user_id) ON DELETE SET NULL,
    platform         VARCHAR(50),                          -- zoom / teams / meet / other
    scheduled_start  TIMESTAMPTZ,
    scheduled_end    TIMESTAMPTZ,
    actual_start     TIMESTAMPTZ,
    actual_end       TIMESTAMPTZ,
    duration_seconds INTEGER,
    status           VARCHAR(50)  NOT NULL DEFAULT 'pending'
                                  CHECK (status IN ('pending','processing','completed','failed')),
    language         CHAR(10)     NOT NULL DEFAULT 'en',
    minio_key        TEXT,                                 -- path to original recording in MinIO
    file_size_bytes  BIGINT,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_meetings_organizer ON meetings(organizer_id);
CREATE INDEX IF NOT EXISTS idx_meetings_status    ON meetings(status);
CREATE INDEX IF NOT EXISTS idx_meetings_created   ON meetings(created_at DESC);

-- ============================================================
-- meeting_participants
-- ============================================================
CREATE TABLE IF NOT EXISTS meeting_participants (
    participant_id UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id     UUID        NOT NULL REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    user_id        UUID        REFERENCES users(user_id) ON DELETE SET NULL,  -- null for external
    display_name   TEXT        NOT NULL,
    role           VARCHAR(50) NOT NULL DEFAULT 'attendee'
                               CHECK (role IN ('organizer','presenter','attendee')),
    joined_at      TIMESTAMPTZ,
    left_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_participants_meeting ON meeting_participants(meeting_id);
CREATE INDEX IF NOT EXISTS idx_participants_user    ON meeting_participants(user_id);

-- ============================================================
-- transcripts
-- ============================================================
CREATE TABLE IF NOT EXISTS transcripts (
    transcript_id       UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id          UUID         NOT NULL REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    full_text           TEXT         NOT NULL,
    word_count          INTEGER,
    transcription_model VARCHAR(100) NOT NULL,
    language            CHAR(10)     NOT NULL DEFAULT 'en',
    confidence_avg      FLOAT,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_transcripts_meeting ON transcripts(meeting_id);

-- ============================================================
-- transcript_segments
-- Denormalized meeting_id for query performance (avoid join through transcripts).
-- chunk_id is a reference to the corresponding Milvus chunk in meeting_transcript_chunks.
-- ============================================================
CREATE TABLE IF NOT EXISTS transcript_segments (
    segment_id      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    transcript_id   UUID         NOT NULL REFERENCES transcripts(transcript_id) ON DELETE CASCADE,
    meeting_id      UUID         NOT NULL REFERENCES meetings(meeting_id)       ON DELETE CASCADE,
    speaker_label   VARCHAR(100) NOT NULL,               -- SPEAKER_00, SPEAKER_01, etc.
    speaker_user_id UUID         REFERENCES users(user_id) ON DELETE SET NULL,  -- resolved if known
    start_time_ms   INTEGER      NOT NULL,
    end_time_ms     INTEGER      NOT NULL,
    text            TEXT         NOT NULL,
    confidence      FLOAT,
    chunk_id        VARCHAR(255)                         -- reference to Milvus meeting_transcript_chunks
);

CREATE INDEX IF NOT EXISTS idx_segments_transcript ON transcript_segments(transcript_id);
CREATE INDEX IF NOT EXISTS idx_segments_meeting    ON transcript_segments(meeting_id);
CREATE INDEX IF NOT EXISTS idx_segments_speaker    ON transcript_segments(speaker_label);
CREATE INDEX IF NOT EXISTS idx_segments_chunk      ON transcript_segments(chunk_id) WHERE chunk_id IS NOT NULL;

-- ============================================================
-- meeting_summaries
-- ============================================================
CREATE TABLE IF NOT EXISTS meeting_summaries (
    summary_id      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id      UUID         NOT NULL REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    summary_type    VARCHAR(50)  NOT NULL CHECK (summary_type IN ('brief','detailed','bullet')),
    content         TEXT         NOT NULL,
    key_topics      TEXT[]       NOT NULL DEFAULT '{}',
    decisions_made  TEXT[]       NOT NULL DEFAULT '{}',
    open_questions  TEXT[]       NOT NULL DEFAULT '{}',
    model_name      VARCHAR(100) NOT NULL,
    generated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_summaries_meeting ON meeting_summaries(meeting_id);
CREATE INDEX IF NOT EXISTS idx_summaries_type    ON meeting_summaries(meeting_id, summary_type);

-- ============================================================
-- action_items
-- ============================================================
CREATE TABLE IF NOT EXISTS action_items (
    action_id      UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id     UUID        NOT NULL REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    title          TEXT        NOT NULL,
    description    TEXT,
    assigned_to    UUID        REFERENCES users(user_id) ON DELETE SET NULL,
    assigned_name  TEXT,                                 -- fallback for external/unresolved users
    due_date       DATE,
    priority       VARCHAR(20) NOT NULL DEFAULT 'medium'
                               CHECK (priority IN ('low','medium','high','critical')),
    status         VARCHAR(50) NOT NULL DEFAULT 'open'
                               CHECK (status IN ('open','in_progress','completed','cancelled')),
    source_quote   TEXT,
    created_by_ai  BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_actions_meeting     ON action_items(meeting_id);
CREATE INDEX IF NOT EXISTS idx_actions_assigned_to ON action_items(assigned_to);
CREATE INDEX IF NOT EXISTS idx_actions_status      ON action_items(status);
CREATE INDEX IF NOT EXISTS idx_actions_due_date    ON action_items(due_date) WHERE due_date IS NOT NULL;
