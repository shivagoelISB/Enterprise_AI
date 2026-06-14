-- ============================================================
-- Asset Lineage / Knowledge Graph Staging
-- ============================================================

CREATE TABLE IF NOT EXISTS asset_lineage (
    id                              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_asset_type               TEXT NOT NULL,
    source_asset_id                 TEXT NOT NULL,
    target_asset_type               TEXT NOT NULL,
    target_asset_id                 TEXT NOT NULL,
    relationship_type               TEXT NOT NULL,

    composite_relationship_score    DOUBLE PRECISION DEFAULT 1.0,
    evidence_confidence_score       DOUBLE PRECISION,
    semantic_similarity_score       DOUBLE PRECISION,
    cooccurrence_count              INTEGER DEFAULT 0,
    cooccurrence_score              DOUBLE PRECISION,
    relationship_type_weight        DOUBLE PRECISION,
    context_match_score             DOUBLE PRECISION,

    evidence_text                   TEXT,
    evidence_source                 TEXT,
    extraction_method               TEXT,
    extraction_model                TEXT,
    extraction_version              TEXT,
    properties                      JSONB DEFAULT '{}'::jsonb,

    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT uq_asset_lineage_edge
        UNIQUE (
            source_asset_type,
            source_asset_id,
            target_asset_type,
            target_asset_id,
            relationship_type
        )
);

COMMENT ON TABLE asset_lineage IS
    'KG staging and lineage table linking any source asset to any target asset without foreign keys. Rows are later converted into knowledge graph edges.';

COMMENT ON COLUMN asset_lineage.id IS
    'Primary key for this lineage edge.';

COMMENT ON COLUMN asset_lineage.source_asset_type IS
    'Type of the source asset, such as document, meeting, speaker, action_item, decision, topic, or location.';

COMMENT ON COLUMN asset_lineage.source_asset_id IS
    'Source asset identifier stored as text so UUID and varchar IDs can be represented uniformly.';

COMMENT ON COLUMN asset_lineage.target_asset_type IS
    'Type of the target asset, such as document, meeting, speaker, action_item, decision, topic, or location.';

COMMENT ON COLUMN asset_lineage.target_asset_id IS
    'Target asset identifier stored as text so UUID and varchar IDs can be represented uniformly.';

COMMENT ON COLUMN asset_lineage.relationship_type IS
    'Semantic edge label, such as discussed, reviewed, approved, rejected, requested_creation, created_from, follow_up_for, references, summarizes, supersedes, derived_from, evidence_for, related_to, or co_occurs_with.';

COMMENT ON COLUMN asset_lineage.composite_relationship_score IS
    'Final blended edge score used for KG traversal, ranking, and retrieval expansion.';

COMMENT ON COLUMN asset_lineage.evidence_confidence_score IS
    'Reliability of the evidence that the relationship exists. Human/system-specified links should be close to 1.0. LLM-extracted links may be lower. Pure co-occurrence links should usually be lower.';

COMMENT ON COLUMN asset_lineage.semantic_similarity_score IS
    'Embedding or text similarity between the source and target asset.';

COMMENT ON COLUMN asset_lineage.cooccurrence_count IS
    'Raw count of shared entities, topics, locations, keywords, or other common signals.';

COMMENT ON COLUMN asset_lineage.cooccurrence_score IS
    'Normalized/log-scaled score derived from cooccurrence_count.';

COMMENT ON COLUMN asset_lineage.relationship_type_weight IS
    'Configured prior weight for the relationship type. For example, created_from should usually be stronger than co_occurs_with.';

COMMENT ON COLUMN asset_lineage.context_match_score IS
    'Score based on shared business context such as same project, same case, same period, same location, same topic, or same department.';

COMMENT ON COLUMN asset_lineage.evidence_text IS
    'Short human-readable evidence snippet or rationale supporting the relationship.';

COMMENT ON COLUMN asset_lineage.evidence_source IS
    'Origin of the evidence, such as transcript, document_metadata, human_seed, system_rule, or llm_extraction.';

COMMENT ON COLUMN asset_lineage.extraction_method IS
    'Method used to create the edge, such as human_seed, rule_based, llm_extracted, embedding_similarity, or cooccurrence.';

COMMENT ON COLUMN asset_lineage.extraction_model IS
    'Model name used for extraction or scoring, when applicable.';

COMMENT ON COLUMN asset_lineage.extraction_version IS
    'Version of the extraction prompt, pipeline, rule set, or scoring configuration.';

COMMENT ON COLUMN asset_lineage.properties IS
    'Additional structured provenance, business context, or KG-builder metadata for the edge.';

COMMENT ON COLUMN asset_lineage.created_at IS
    'Timestamp when this lineage row was created.';

COMMENT ON COLUMN asset_lineage.updated_at IS
    'Timestamp when this lineage row was last updated.';

CREATE INDEX IF NOT EXISTS idx_asset_lineage_source_asset
    ON asset_lineage(source_asset_type, source_asset_id);

CREATE INDEX IF NOT EXISTS idx_asset_lineage_target_asset
    ON asset_lineage(target_asset_type, target_asset_id);

CREATE INDEX IF NOT EXISTS idx_asset_lineage_relationship_type
    ON asset_lineage(relationship_type);

CREATE INDEX IF NOT EXISTS idx_asset_lineage_composite_score_desc
    ON asset_lineage(composite_relationship_score DESC);

CREATE INDEX IF NOT EXISTS idx_asset_lineage_evidence_confidence_desc
    ON asset_lineage(evidence_confidence_score DESC);

CREATE INDEX IF NOT EXISTS idx_asset_lineage_properties
    ON asset_lineage USING GIN(properties);

-- Repeat-safe examples for KG staging and lineage validation.
INSERT INTO asset_lineage (
    source_asset_type,
    source_asset_id,
    target_asset_type,
    target_asset_id,
    relationship_type,
    composite_relationship_score,
    evidence_confidence_score,
    semantic_similarity_score,
    cooccurrence_count,
    cooccurrence_score,
    relationship_type_weight,
    context_match_score,
    evidence_text,
    evidence_source,
    extraction_method,
    extraction_version,
    properties
)
VALUES
    (
        'meeting',
        '6a8e4f8a-c577-4c95-8f3d-4b7e2c8e7a01',
        'document',
        'doc-policy-review-2026-001',
        'discussed',
        0.88,
        0.92,
        0.81,
        7,
        0.72,
        0.78,
        0.90,
        'The policy review document was discussed during the Q2 compliance planning meeting.',
        'human_seed',
        'seed_sql',
        'asset_lineage_seed_v1',
        '{"project": "Q2 compliance planning", "example": true}'::jsonb
    ),
    (
        'meeting',
        '6a8e4f8a-c577-4c95-8f3d-4b7e2c8e7a01',
        'document',
        'doc-risk-brief-2026-004',
        'requested_creation',
        0.94,
        0.96,
        0.76,
        4,
        0.61,
        0.95,
        0.88,
        'The meeting captured a request to create a risk briefing document for executive review.',
        'human_seed',
        'seed_sql',
        'asset_lineage_seed_v1',
        '{"project": "Executive risk review", "example": true}'::jsonb
    ),
    (
        'document',
        'doc-risk-brief-2026-004',
        'meeting',
        '6a8e4f8a-c577-4c95-8f3d-4b7e2c8e7a01',
        'created_from',
        0.97,
        0.98,
        0.78,
        4,
        0.61,
        1.00,
        0.88,
        'The risk briefing document was created from decisions and action items in the planning meeting.',
        'human_seed',
        'seed_sql',
        'asset_lineage_seed_v1',
        '{"project": "Executive risk review", "example": true}'::jsonb
    ),
    (
        'document',
        'doc-risk-brief-2026-004',
        'document',
        'doc-risk-summary-2026-004',
        'summarizes',
        0.91,
        0.90,
        0.87,
        6,
        0.70,
        0.86,
        0.82,
        'The risk summary condenses the longer executive risk briefing into a short readout.',
        'human_seed',
        'seed_sql',
        'asset_lineage_seed_v1',
        '{"project": "Executive risk review", "example": true}'::jsonb
    ),
    (
        'meeting',
        '6a8e4f8a-c577-4c95-8f3d-4b7e2c8e7a01',
        'meeting',
        '1f2349d4-2442-4ef7-8478-12dcbeb40444',
        'follow_up_for',
        0.89,
        0.91,
        0.74,
        5,
        0.66,
        0.68,
        0.86,
        'The implementation checkpoint meeting followed up on actions from the Q2 compliance planning meeting.',
        'human_seed',
        'seed_sql',
        'asset_lineage_seed_v1',
        '{"project": "Q2 compliance planning", "example": true}'::jsonb
    )
ON CONFLICT ON CONSTRAINT uq_asset_lineage_edge DO NOTHING;

-- Keep relationship_type_weight aligned to the semantic relationship prior.
UPDATE asset_lineage
SET relationship_type_weight = CASE relationship_type
    WHEN 'created_from' THEN 0.98
    WHEN 'requested_creation' THEN 0.95
    WHEN 'approved' THEN 0.93
    WHEN 'rejected' THEN 0.90
    WHEN 'evidence_for' THEN 0.88
    WHEN 'summarizes' THEN 0.86
    WHEN 'supersedes' THEN 0.84
    WHEN 'reviewed' THEN 0.82
    WHEN 'discussed' THEN 0.78
    WHEN 'references' THEN 0.72
    WHEN 'derived_from' THEN 0.70
    WHEN 'follow_up_for' THEN 0.68
    WHEN 'related_to' THEN 0.55
    WHEN 'co_occurs_with' THEN 0.40
    ELSE 0.50
END,
updated_at = now()
WHERE relationship_type_weight IS DISTINCT FROM CASE relationship_type
    WHEN 'created_from' THEN 0.98
    WHEN 'requested_creation' THEN 0.95
    WHEN 'approved' THEN 0.93
    WHEN 'rejected' THEN 0.90
    WHEN 'evidence_for' THEN 0.88
    WHEN 'summarizes' THEN 0.86
    WHEN 'supersedes' THEN 0.84
    WHEN 'reviewed' THEN 0.82
    WHEN 'discussed' THEN 0.78
    WHEN 'references' THEN 0.72
    WHEN 'derived_from' THEN 0.70
    WHEN 'follow_up_for' THEN 0.68
    WHEN 'related_to' THEN 0.55
    WHEN 'co_occurs_with' THEN 0.40
    ELSE 0.50
END;

-- Give existing/demo edges a realistic score spread when source scoring was seeded flat.
WITH ranked_lineage AS (
    SELECT
        id,
        row_number() OVER (
            ORDER BY updated_at DESC NULLS LAST, source_asset_id, target_asset_id, relationship_type
        ) - 1 AS rn
    FROM asset_lineage
)
UPDATE asset_lineage al
SET
    semantic_similarity_score = ROUND((0.70 + ((rl.rn * 7) % 11) * 0.027)::numeric, 6)::double precision,
    context_match_score = ROUND((0.70 + ((rl.rn * 5 + 3) % 11) * 0.027)::numeric, 6)::double precision,
    evidence_confidence_score = ROUND((0.70 + ((rl.rn * 3 + 6) % 11) * 0.027)::numeric, 6)::double precision,
    cooccurrence_score = ROUND((0.70 + ((rl.rn * 4 + 2) % 11) * 0.027)::numeric, 6)::double precision,
    updated_at = now()
FROM ranked_lineage rl
WHERE al.id = rl.id
  AND (
      al.semantic_similarity_score IS NULL
      OR al.context_match_score IS NULL
      OR al.evidence_confidence_score IS NULL
      OR al.cooccurrence_score IS NULL
      OR (
          ABS(COALESCE(al.semantic_similarity_score, 0) - 0.91) < 0.000001
          AND ABS(COALESCE(al.context_match_score, 0) - 0.93) < 0.000001
      )
  );

-- Recompute composite score from the current scoring recipe:
-- 0.5 * semantic + 0.25 * context + 0.15 * relationship weight + 0.1 * confidence.
UPDATE asset_lineage
SET composite_relationship_score = ROUND((
    0.50 * COALESCE(semantic_similarity_score, 0.70)
    + 0.25 * COALESCE(context_match_score, 0.70)
    + 0.15 * COALESCE(relationship_type_weight, 0.50)
    + 0.10 * COALESCE(evidence_confidence_score, 0.70)
)::numeric, 6)::double precision,
updated_at = now();
