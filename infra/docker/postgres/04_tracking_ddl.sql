-- ============================================================
-- Document Tracking Schema — DDL
-- Enterprise AI Platform
--
-- Adds:
--   1. minio_key column on documents (links registry → MinIO object)
--   2. document_pipeline_runs — per-document ingestion status
--   3. document_events        — full audit trail
-- ============================================================

-- Link documents table to MinIO object names
ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS minio_key TEXT UNIQUE,
    ADD COLUMN IF NOT EXISTS file_size_bytes BIGINT,
    ADD COLUMN IF NOT EXISTS mime_type       TEXT,
    ADD COLUMN IF NOT EXISTS language        TEXT DEFAULT 'en',
    ADD COLUMN IF NOT EXISTS updated_at      TIMESTAMPTZ DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_doc_minio_key ON documents(minio_key) WHERE minio_key IS NOT NULL;

-- ============================================================
-- document_pipeline_runs
-- One row per pipeline execution attempt per document.
-- status: pending → processing → completed | failed
-- ============================================================
CREATE TABLE IF NOT EXISTS document_pipeline_runs (
    run_id            UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    doc_id            UUID        REFERENCES documents(doc_id) ON DELETE SET NULL,
    minio_key         TEXT        NOT NULL,
    status            TEXT        NOT NULL DEFAULT 'pending'
                                  CHECK (status IN ('pending','processing','completed','failed')),
    chunks_extracted  INTEGER,
    chunks_indexed    INTEGER,
    error_message     TEXT,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_doc    ON document_pipeline_runs(doc_id);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_status ON document_pipeline_runs(status);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_key    ON document_pipeline_runs(minio_key);

-- ============================================================
-- document_events
-- Immutable audit trail — never update or delete rows here.
-- event_type values:
--   uploaded   — file added to MinIO
--   ingested   — pipeline completed successfully
--   ingest_failed — pipeline failed
--   accessed   — user read/searched a document
--   downloaded — user retrieved the raw file
--   deleted    — document removed
--   access_granted  — access rule added
--   access_revoked  — access rule removed
-- ============================================================
CREATE TABLE IF NOT EXISTS document_events (
    event_id    UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    doc_id      UUID        REFERENCES documents(doc_id) ON DELETE SET NULL,
    user_id     UUID        REFERENCES users(user_id)    ON DELETE SET NULL,
    event_type  TEXT        NOT NULL,
    metadata    JSONB       NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_events_doc       ON document_events(doc_id);
CREATE INDEX IF NOT EXISTS idx_events_user      ON document_events(user_id);
CREATE INDEX IF NOT EXISTS idx_events_type      ON document_events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_created   ON document_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_metadata  ON document_events USING GIN(metadata);
