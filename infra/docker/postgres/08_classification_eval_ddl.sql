-- ============================================================
-- Classification Evaluation
-- ============================================================

CREATE TABLE IF NOT EXISTS classification_eval_runs (
    run_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_name         TEXT,
    dataset_name     TEXT NOT NULL DEFAULT 'sample_docs_for_evaluation',
    model_name       TEXT NOT NULL,
    prompt_version   TEXT,
    pipeline_version TEXT,
    config           JSONB NOT NULL DEFAULT '{}'::jsonb,
    status           TEXT NOT NULL DEFAULT 'running',
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at     TIMESTAMPTZ,
    error_message    TEXT
);

CREATE TABLE IF NOT EXISTS classification_eval_results (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                  UUID NOT NULL REFERENCES classification_eval_runs(run_id) ON DELETE CASCADE,
    doc_id                  TEXT,
    minio_bucket            TEXT,
    minio_key               TEXT,
    file_name               TEXT,
    language                TEXT,
    source_generator_model  TEXT,
    classifier_model_name   TEXT NOT NULL,
    document_length_chars   INTEGER,
    page_count              INTEGER,
    file_size_bytes         BIGINT,

    doc_type_pred           TEXT,
    doc_type_actual         TEXT,
    doc_type_correct        BOOLEAN,
    sensitivity_pred        TEXT,
    sensitivity_actual      TEXT,
    sensitivity_correct     BOOLEAN,

    entities_pred           JSONB,
    entities_actual         JSONB,
    entity_precision        DOUBLE PRECISION,
    entity_recall           DOUBLE PRECISION,
    entity_f1               DOUBLE PRECISION,
    entity_matches          JSONB,

    keywords_pred           JSONB,
    keywords_actual         JSONB,
    keyword_k               INTEGER,
    keyword_precision_at_k  DOUBLE PRECISION,
    keyword_recall_at_k     DOUBLE PRECISION,
    keyword_f1_at_k         DOUBLE PRECISION,
    keyword_jaccard         DOUBLE PRECISION,
    keyword_matches         JSONB,

    summary_pred            TEXT,
    summary_actual          TEXT,
    summary_eval            JSONB,
    summary_overall_score   DOUBLE PRECISION,
    summary_coverage_score  DOUBLE PRECISION,
    summary_no_hallucination_score DOUBLE PRECISION,
    summary_sensitivity_compliance_score DOUBLE PRECISION,
    summary_clarity_conciseness_score DOUBLE PRECISION,
    summary_obligations_score DOUBLE PRECISION,

    extraction_latency_ms   INTEGER,
    summary_latency_ms      INTEGER,

    raw_response            JSONB,
    parsed_response         JSONB,
    is_valid_json           BOOLEAN,
    parse_error             TEXT,
    error_message           TEXT,
    latency_ms              INTEGER,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_classification_eval_results_run_id
    ON classification_eval_results(run_id);

CREATE INDEX IF NOT EXISTS idx_classification_eval_results_language
    ON classification_eval_results(language);

CREATE INDEX IF NOT EXISTS idx_classification_eval_results_classifier_model
    ON classification_eval_results(classifier_model_name);

CREATE INDEX IF NOT EXISTS idx_classification_eval_results_doc_type_pair
    ON classification_eval_results(doc_type_actual, doc_type_pred);

CREATE INDEX IF NOT EXISTS idx_classification_eval_results_sensitivity_pair
    ON classification_eval_results(sensitivity_actual, sensitivity_pred);

DROP VIEW IF EXISTS classification_eval_language_summary;
DROP VIEW IF EXISTS classification_eval_run_summary;

CREATE OR REPLACE VIEW classification_eval_run_summary AS
SELECT
    r.run_id,
    r.run_name,
    r.model_name,
    r.dataset_name,
    r.status,
    r.started_at,
    r.completed_at,
    COUNT(res.id)::INTEGER AS total_docs,
    AVG(CASE WHEN res.doc_type_correct IS TRUE THEN 1.0 WHEN res.doc_type_correct IS FALSE THEN 0.0 END) AS doc_type_accuracy,
    AVG(CASE WHEN res.sensitivity_correct IS TRUE THEN 1.0 WHEN res.sensitivity_correct IS FALSE THEN 0.0 END) AS sensitivity_accuracy,
    AVG(res.entity_precision) AS entity_precision,
    AVG(res.entity_recall) AS entity_recall,
    AVG(res.entity_f1) AS entity_f1,
    AVG(res.keyword_precision_at_k) AS keyword_precision_at_k,
    AVG(res.keyword_recall_at_k) AS keyword_recall_at_k,
    AVG(res.keyword_f1_at_k) AS keyword_f1_at_k,
    AVG(res.keyword_jaccard) AS keyword_jaccard,
    AVG(res.summary_overall_score) AS summary_overall_score,
    AVG(res.summary_coverage_score) AS summary_coverage_score,
    AVG(res.summary_no_hallucination_score) AS summary_no_hallucination_score,
    AVG(res.summary_sensitivity_compliance_score) AS summary_sensitivity_compliance_score,
    AVG(res.summary_clarity_conciseness_score) AS summary_clarity_conciseness_score,
    AVG(res.summary_obligations_score) AS summary_obligations_score,
    AVG(CASE WHEN res.is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN res.error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY res.latency_ms) AS latency_p50_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY res.latency_ms) AS latency_p95_ms
FROM classification_eval_runs r
LEFT JOIN classification_eval_results res ON res.run_id = r.run_id
GROUP BY r.run_id, r.run_name, r.model_name, r.dataset_name, r.status, r.started_at, r.completed_at;

CREATE OR REPLACE VIEW classification_eval_language_summary AS
SELECT
    run_id,
    language,
    COUNT(id)::INTEGER AS total_docs,
    AVG(CASE WHEN doc_type_correct IS TRUE THEN 1.0 WHEN doc_type_correct IS FALSE THEN 0.0 END) AS doc_type_accuracy,
    AVG(CASE WHEN sensitivity_correct IS TRUE THEN 1.0 WHEN sensitivity_correct IS FALSE THEN 0.0 END) AS sensitivity_accuracy,
    AVG(entity_f1) AS entity_f1,
    AVG(keyword_f1_at_k) AS keyword_f1_at_k,
    AVG(keyword_jaccard) AS keyword_jaccard,
    AVG(summary_overall_score) AS summary_overall_score,
    AVG(CASE WHEN is_valid_json IS FALSE THEN 1.0 ELSE 0.0 END) AS invalid_json_rate,
    AVG(CASE WHEN error_message IS NOT NULL THEN 1.0 ELSE 0.0 END) AS error_rate
FROM classification_eval_results
GROUP BY run_id, language;
