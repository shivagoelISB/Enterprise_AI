-- ============================================================
-- E-Library Phase 2 — Compliance & Retention
-- ============================================================

-- 1. Retention policy definitions
CREATE TABLE IF NOT EXISTS retention_policies (
    policy_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_name     TEXT NOT NULL UNIQUE,
    description     TEXT,
    retention_days  INTEGER NOT NULL,            -- 0 = keep forever
    applicable_types TEXT[] DEFAULT '{}',        -- doc_type values this applies to
    sensitivity_levels TEXT[] DEFAULT '{}',      -- sensitivity_level values
    auto_apply      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 2. Link documents to their active retention policy
CREATE TABLE IF NOT EXISTS document_retention (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    doc_id          UUID NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    policy_id       UUID NOT NULL REFERENCES retention_policies(policy_id) ON DELETE RESTRICT,
    applied_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expiry_date     DATE,                        -- computed: applied_at + retention_days
    disposal_date   DATE,                        -- set when document is marked for disposal
    UNIQUE(doc_id)
);

CREATE INDEX IF NOT EXISTS idx_doc_retention_expiry ON document_retention(expiry_date)
    WHERE expiry_date IS NOT NULL;

-- 3. Seed default retention policies (configurable, not hardcoded)
INSERT INTO retention_policies (policy_name, description, retention_days, applicable_types, sensitivity_levels, auto_apply)
VALUES
    ('standard_internal',  'Standard internal documents — keep 3 years',      1095, ARRAY['report','memo','other'],       ARRAY['internal'],                   TRUE),
    ('policy_framework',   'Policies and frameworks — keep 7 years',           2555, ARRAY['policy'],                      ARRAY['internal','confidential'],     TRUE),
    ('contract_legal',     'Contracts and legal docs — keep 10 years',         3650, ARRAY['contract'],                    ARRAY['confidential','restricted'],   TRUE),
    ('public_content',     'Publicly available content — keep 5 years',        1825, ARRAY['report','other'],              ARRAY['public'],                      TRUE),
    ('financial_data',     'Financial spreadsheets — keep 7 years',            2555, ARRAY['spreadsheet'],                 ARRAY['internal','confidential'],     TRUE),
    ('restricted_content', 'Restricted/sensitive — keep 10 years',             3650, ARRAY['policy','contract','report'],  ARRAY['restricted'],                  TRUE),
    ('permanent',          'Permanent retention — never dispose',              0,    ARRAY[]::TEXT[],                       ARRAY[]::TEXT[],                      FALSE)
ON CONFLICT (policy_name) DO NOTHING;
