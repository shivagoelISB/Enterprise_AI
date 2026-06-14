-- ============================================================
-- E-Library enhancements — Phase 1
-- Adds classification, summarization, keyword extraction,
-- duplicate detection, and compliance fields to documents.
-- ============================================================

-- 1. New columns on documents table
ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS doc_type          TEXT,
    ADD COLUMN IF NOT EXISTS brief_summary     TEXT,
    ADD COLUMN IF NOT EXISTS keywords          TEXT[]  DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS entities          TEXT[]  DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS content_hash      TEXT,
    ADD COLUMN IF NOT EXISTS sensitivity_level TEXT    DEFAULT 'internal',
    ADD COLUMN IF NOT EXISTS retention_expiry_date DATE;

-- 2. Constraint on sensitivity_level
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_doc_sensitivity'
    ) THEN
        ALTER TABLE documents
            ADD CONSTRAINT chk_doc_sensitivity
            CHECK (sensitivity_level IN ('public', 'internal', 'confidential', 'restricted'));
    END IF;
END$$;

-- 3. Index for fast filtering by doc_type and sensitivity
CREATE INDEX IF NOT EXISTS idx_documents_doc_type
    ON documents (doc_type);

CREATE INDEX IF NOT EXISTS idx_documents_sensitivity
    ON documents (sensitivity_level);

CREATE INDEX IF NOT EXISTS idx_documents_content_hash
    ON documents (content_hash)
    WHERE content_hash IS NOT NULL;
