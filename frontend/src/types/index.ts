export interface SourceCitation {
  doc_id: string
  page_num: number
  source: 'text' | 'ocr' | 'transcript'
  combined_score: number
  excerpt: string
  source_type: 'document' | 'meeting'
  meeting_id: string | null
  speaker_label: string | null
  start_time_ms: number | null
  end_time_ms: number | null
}

export interface LineageEdge {
  source_asset_type: string
  source_asset_id: string
  source_title: string
  target_asset_type: string
  target_asset_id: string
  target_title: string
  relationship_type: string
  composite_relationship_score: number | null
  evidence_confidence_score: number | null
  semantic_similarity_score: number | null
  cooccurrence_score: number | null
  relationship_type_weight: number | null
  context_match_score: number | null
  evidence_text: string | null
}

export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  sources?: SourceCitation[]
  lineage?: LineageEdge[]
  searchMode?: 'hybrid' | 'lineage'
  model?: string
  loading?: boolean
}

export interface Document {
  doc_id: string
  title: string
  minio_key: string | null
  language: string | null
  mime_type: string | null
  file_size_bytes: number | null
  is_active: boolean
  // E-Library enrichment
  doc_type: string | null
  brief_summary: string | null
  keywords: string[]
  entities: string[]
  sensitivity_level: string | null
  content_hash: string | null
}

export interface RetentionPolicy {
  policy_id: string
  policy_name: string
  description: string | null
  retention_days: number
  applicable_types: string[]
  sensitivity_levels: string[]
  auto_apply: boolean
}

export interface DocumentRetention {
  id: string
  doc_id: string
  policy_id: string
  policy_name: string
  retention_days: number
  applied_at: string
  expiry_date: string | null
  disposal_date: string | null
}

export interface DuplicateMatch {
  doc_id: string
  title: string
  match_type: string
  similarity: number
}

export interface ClassificationModelInfo {
  model_name: string
  latest_run_id: string | null
  latest_status: string | null
  latest_run_name: string | null
  latest_started_at: string | null
  latest_completed_at: string | null
  total_results: number
}

export interface ClassificationRunSummary {
  run_id: string
  run_name: string | null
  dataset_name: string | null
  model_name: string
  prompt_version: string | null
  pipeline_version: string | null
  config: Record<string, unknown> | null
  status: string | null
  started_at: string | null
  completed_at: string | null
  error_message: string | null
}

export interface ClassMetric {
  precision: number
  recall: number
  f1: number
  support: number
}

export interface ClassificationInsight {
  precision: number
  recall: number
  f1: number
  text: string
}

export interface ClassificationModelMetrics {
  model_name: string
  run_id: string | null
  run_name: string | null
  run_status: string | null
  run_started_at: string | null
  run_completed_at: string | null
  dataset_name: string | null
  total_docs: number
  accuracy: number
  precision: number
  recall: number
  f1: number
  latency_p50_ms: number | null
  latency_p95_ms: number | null
  invalid_json_rate: number
  error_rate: number
  doc_type: {
    accuracy: number
    per_class: Record<string, ClassMetric>
    confusion_matrix: Record<string, Record<string, number>>
  }
  sensitivity: {
    accuracy: number
    per_class: Record<string, ClassMetric>
    confusion_matrix: Record<string, Record<string, number>>
  }
  entity_recognition?: {
    precision: number | null
    recall: number | null
    f1: number | null
  }
  keyword_extraction?: {
    precision_at_k: number | null
    recall_at_k: number | null
    f1_at_k: number | null
    jaccard: number | null
    k: number | null
  }
  summarization?: {
    overall_score: number | null
    coverage_score: number | null
    no_hallucination_score: number | null
    sensitivity_compliance_score: number | null
    clarity_conciseness_score: number | null
    obligations_score: number | null
  }
  insights: Record<string, ClassificationInsight>
}

export interface MeetingIntelligenceRunSummary {
  eval_run_id: string
  run_name: string | null
  model_name: string
  provider: string
  dataset_run_id: string | null
  status: string | null
  started_at: string | null
  completed_at: string | null
  total_meetings: number
  languages: string[]
  meeting_types: string[]
  noise_levels: string[]
  summary_present_rate: number | null
  avg_summary_words: number | null
  decision_precision: number | null
  decision_recall: number | null
  decision_f1: number | null
  action_item_precision: number | null
  action_item_recall: number | null
  action_item_f1: number | null
  open_question_precision: number | null
  open_question_recall: number | null
  open_question_f1: number | null
  speaker_attribution_accuracy: number | null
  source_quote_support_rate: number | null
  invalid_json_rate: number | null
  error_rate: number | null
  avg_latency_ms: number | null
}

export interface MeetingIntelligenceBreakdown {
  eval_run_id?: string
  language?: string | null
  meeting_type?: string | null
  noise_level?: string | null
  group?: string
  total_meetings: number
  summary_present_rate: number | null
  decision_f1: number | null
  action_item_f1: number | null
  open_question_f1: number | null
  speaker_attribution_accuracy: number | null
  source_quote_support_rate: number | null
  invalid_json_rate: number | null
  error_rate: number | null
}

export interface MeetingIntelligenceBreakdownsResponse {
  breakdowns: MeetingIntelligenceBreakdown[]
  by_language: MeetingIntelligenceBreakdown[]
  by_meeting_type: MeetingIntelligenceBreakdown[]
  by_noise_level: MeetingIntelligenceBreakdown[]
}

export interface MeetingIntelligenceExample {
  meeting_title: string | null
  language: string | null
  meeting_type: string | null
  noise_level: string | null
  task_with_failure: string | null
  gold_action_items: unknown[] | null
  action_items_pred: unknown[] | null
  gold_decisions: unknown[] | null
  decisions_pred: unknown[] | null
  error_message: string | null
  parse_error: string | null
  minio_key: string | null
}

export interface EvaluationMeetingSpeaker {
  speaker_id?: string
  id?: string
  name?: string
  display_name?: string
  speaker_name?: string
  role?: string
  designation?: string
  title?: string
}

export interface EvaluationMeetingTranscriptSegment {
  speaker_id?: string
  speaker_name?: string
  start_time_ms?: number
  end_time_ms?: number
  text: string
}

export interface EvaluationMeeting {
  id: string
  run_id: string
  minio_bucket: string
  minio_key: string
  file_name: string
  meeting_title: string
  meeting_type: string
  language: string
  duration_minutes: number
  speaker_count: number
  speakers: EvaluationMeetingSpeaker[]
  transcript_segments: EvaluationMeetingTranscriptSegment[]
  full_transcript: string
  gold_summary: string | null
  gold_decisions: unknown[]
  gold_action_items: unknown[]
  gold_open_questions: unknown[]
  noise_level: string | null
  noise_profile: Record<string, unknown> | null
  model_name: string
  prompt_version: string | null
  file_size_bytes: number
  created_at: string
  uploaded_at: string
}

export interface MeetingLlmUsageAggregate {
  run_id: string | null
  task_type: string
  provider: string
  model_name: string
  total_calls: number
  successful_calls: number
  failed_calls: number
  total_tokens: number | null
  total_latency_ms: number | null
  avg_latency_ms: number | null
}

export interface LlmEsgSummary {
  total_calls: number
  successful_calls: number
  failed_calls: number
  total_input_tokens: number
  total_output_tokens: number
  total_tokens: number
  total_estimated_energy_wh: number
  total_estimated_co2e_g: number
  avg_latency_ms: number | null
  p50_latency_ms: number | null
  p95_latency_ms: number | null
  failure_rate: number
  document_count: number
  tokens_per_document: number
  energy_wh_per_document: number
  first_seen_at: string | null
  last_seen_at: string | null
}

export interface LlmEsgBreakdown {
  task_type: string
  provider: string
  model_name: string
  total_calls: number
  successful_calls: number
  failed_calls: number
  total_input_tokens: number
  total_output_tokens: number
  total_tokens: number
  total_estimated_energy_wh: number
  total_estimated_co2e_g: number
  avg_latency_ms: number | null
  p95_latency_ms: number | null
  failure_rate: number
}

export interface LlmEsgRunUsage extends LlmEsgBreakdown {
  run_id: string | null
  first_seen_at: string | null
  last_seen_at: string | null
}

export interface LlmEsgDocumentUsage {
  run_id: string | null
  task_type: string
  document_id: string | null
  minio_key: string | null
  provider: string
  model_name: string
  total_calls: number
  total_tokens: number
  total_latency_ms: number
  estimated_energy_wh: number
  estimated_co2e_g: number
  failed_calls: number
  first_seen_at: string | null
  last_seen_at: string | null
}

export interface PromptfooRunSummary {
  run_id: string
  status: string
  config_path: string
  output_path: string
  total_tests: number
  passed_tests: number
  failed_tests: number
  pass_rate: number | null
  average_score: number | null
  return_code: number | null
  error_message: string | null
  pipeline_context: Record<string, unknown>
  started_at: string | null
  completed_at: string | null
  avg_latency_ms: number | null
  total_chunks_used: number
  avg_source_count: number | null
  total_assertion_failures: number
  stdout_excerpt: string | null
  stderr_excerpt: string | null
}

export interface PromptfooBreakdownRow {
  group: string
  total_tests: number
  passed_tests: number
  failed_tests: number
  pass_rate: number
  average_score: number | null
  avg_latency_ms: number | null
  assertion_failures: number
}

export interface PromptfooBreakdownsResponse {
  by_category: PromptfooBreakdownRow[]
  by_role: PromptfooBreakdownRow[]
  by_model: PromptfooBreakdownRow[]
}

export interface PromptfooFailureRow {
  test_index: number
  description: string | null
  category: string | null
  success: boolean
  score: number | null
  latency_ms: number | null
  role: string | null
  chunks_used: number | null
  source_count: number | null
  model_name: string | null
  assertion_failures: number
  error_message: string | null
  question: string | null
  answer_length: number | null
}

export interface ChunkingRunSummary {
  comparison_run_id: string
  run_name: string | null
  data_dir: string | null
  document_count: number
  status: string
  config_json: Record<string, unknown>
  notes: string | null
  started_at: string | null
  completed_at: string | null
  error_message: string | null
  strategy_count: number
  best_overall_score: number | null
  winning_strategy: string | null
  total_chunks_generated: number
}

export interface ChunkingStrategySummary {
  comparison_run_id: string
  run_name: string | null
  data_dir: string | null
  document_count: number
  status: string
  started_at: string | null
  completed_at: string | null
  strategy_name: string
  strategy_version: string
  chunker_name: string | null
  overall_score: number
  structural_score: number
  rag_score: number
  governance_score: number
  operational_score: number
  total_chunks: number
  avg_tokens_per_chunk: number | null
  avg_processing_time_ms_per_doc: number | null
  storage_estimate_chars: number | null
  estimated_embedding_calls: number | null
  metrics_json: Record<string, number>
}

export interface ChunkingMetricComparisonRow {
  comparison_run_id: string
  strategy_name: string
  metric_name: string
  metric_category: string
  metric_value: number
}

export interface ChunkingDocumentResult {
  id: string
  comparison_run_id: string
  file_name: string
  doc_type: string | null
  language: string | null
  text_chars: number | null
  legacy_chunks: number | null
  smart_chunks: number | null
  smart_strategy: string | null
  smart_valid: boolean | null
  created_at: string | null
  chunk_delta: number
}
