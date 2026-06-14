-- ============================================================
-- Synthetic Evaluation Document Metadata
-- ============================================================

DO $$
BEGIN
    IF to_regclass('public.sample_docs_for_evaluation') IS NOT NULL THEN
        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS run_id TEXT;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS noise_level TEXT;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS english_mix_ratio DOUBLE PRECISION;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS noise_profile JSONB;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS gold_entities JSONB NOT NULL DEFAULT '[]'::jsonb;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS gold_keywords JSONB NOT NULL DEFAULT '[]'::jsonb;

        ALTER TABLE sample_docs_for_evaluation
            ADD COLUMN IF NOT EXISTS gold_summary TEXT;

        CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_run_id
            ON sample_docs_for_evaluation(run_id);

        CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_noise_level
            ON sample_docs_for_evaluation(noise_level);

        CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_gold_entities
            ON sample_docs_for_evaluation USING GIN(gold_entities);

        CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_gold_keywords
            ON sample_docs_for_evaluation USING GIN(gold_keywords);
    END IF;
END $$;
