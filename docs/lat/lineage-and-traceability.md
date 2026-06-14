# Lineage, Auditability, and Traceability

## Purpose
- Explain how source data, derived artifacts, model outputs, retrieval results, evaluations, logs, and dashboard metrics can be traced through the implemented platform.
- Document only implemented lineage/audit surfaces in code, SQL, scripts, and observability configuration.
- Identify current gaps before deployment.

## Traceability map
| Artifact | Primary identifiers | Trace locations |
|---|---|---|
| Source document object | `minio_key`, `doc_id`, `content_hash` | `documents`, `document_pipeline_runs`, `document_events`, Milvus `document_chunks`, Elasticsearch `document_chunks` |
| Document chunk | `chunk_id`, `doc_id`, `page_num`, `source` | Milvus `document_chunks`, Elasticsearch `document_chunks`, RAG citations/logs |
| Meeting recording | `meeting_id`, `minio_key` | `meetings`, MinIO `MINIO_BUCKET_MEETINGS`, worker logs |
| Transcript segment | `segment_id`, `transcript_id`, `meeting_id`, `chunk_id` | `transcripts`, `transcript_segments`, Milvus `meeting_transcript_chunks`, Elasticsearch `meeting_chunks` |
| LLM call | `run_id`, `task_type`, `document_id`, `minio_key`, `model_name` | `llm_call_events`, Prometheus LLM counters/histograms |
| RAG answer | `session_id`, `conversation_id`, source citations | JSON logs, Elasticsearch `enterprise-ai-logs-*`, `llm_call_events` |
| Evaluation run | run UUID / task id | `classification_eval_*`, `meeting_eval_*`, `promptfoo_eval_*`, `chunking_eval_*` |
| Asset lineage edge | `source_asset_type/id`, `target_asset_type/id`, `relationship_type` | `asset_lineage`, `output/knowledge_graph/knowledge_graph.json` |

## End-to-end lineage flow
```mermaid
flowchart LR
  Source[Source file or recording in MinIO] --> Pipeline[Ingestion pipeline]
  Pipeline --> Registry[(PostgreSQL registry tables)]
  Pipeline --> Chunks[Text/transcript chunks]
  Chunks --> Vectors[(Milvus collections)]
  Chunks --> BM25[(Elasticsearch indexes)]
  Registry --> LLM[LLM enrichment or analysis]
  LLM --> Outputs[(Summaries, metadata, action items)]
  Vectors --> Retrieval[RAG retrieval]
  BM25 --> Retrieval
  Retrieval --> Answer[LLM answer with citations]
  Answer --> Logs[JSON logs / llm_call_events / metrics]
  Outputs --> Eval[Evaluation tables and dashboards]
```

## Source data lineage
- **Documents**
  - Source object identity is the MinIO object key stored in `documents.minio_key`.
  - Document registry rows are created/updated by `register_document()` in `src/data/repositories/document_repository.py`.
  - Deterministic document UUIDs are generated from `title::minio_key` with UUID v5 in `register_document()`.
  - File metadata stored on `documents` includes `title`, `file_size_bytes`, `mime_type`, `language`, `content_hash`, `doc_type`, `keywords`, `entities`, `sensitivity_level`, `created_at`, and `updated_at`.
- **Meetings**
  - Upload route `POST /api/meetings/upload` stores a recording in MinIO under `meetings/{uuid}{suffix}`.
  - Meeting registry row is created in `meetings` through `meeting_repository.create_meeting()`.
  - Source metadata includes `meeting_id`, `title`, `platform`, `language`, `minio_key`, `file_size_bytes`, `status`, and timestamps.
- **Synthetic/evaluation source data**
  - Document fixtures are stored in `sample_docs_for_evaluation`.
  - Meeting fixtures are stored in `sample_meetings_for_evaluation`.
  - Asset lineage population script `scripts/populate_asset_lineage.py` reads these sample tables plus MinIO/text/transcripts.

## Document ingestion lineage
```mermaid
flowchart TD
  MinIO[MinIO object] --> Run[document_pipeline_runs row]
  MinIO --> Extract[PDF/Excel/TXT extraction]
  Extract --> Chunk[Legacy or smart chunking]
  Chunk --> Hash[content_hash]
  Chunk --> PII[PII scan]
  Hash --> Document[(documents)]
  PII --> Document
  Chunk --> Embed[embed_texts]
  Embed --> Milvus[(Milvus document_chunks)]
  Chunk --> ES[(Elasticsearch document_chunks)]
  Document --> Event[(document_events ingested)]
  Document --> Enrichment[pipeline.enrich_document]
  Enrichment --> Event2[(document_events enriched)]
```

- Entry point: `src/services/pipeline/document_pipeline.py`.
- Async task: `pipeline.process_documents` in `src/services/pipeline/tasks.py`.
- Run tracking table: `document_pipeline_runs`.
  - Key columns: `run_id`, `doc_id`, `minio_key`, `status`, `chunks_extracted`, `chunks_indexed`, `error_message`, `started_at`, `completed_at`.
- Audit trail table: `document_events`.
  - Key columns: `event_id`, `doc_id`, `user_id`, `event_type`, `metadata`, `created_at`.
  - Implemented ingestion event types in code include `ingested`, `ingest_failed`, and `enriched`.
  - DDL comments also list planned/semantic event names such as `uploaded`, `accessed`, `downloaded`, `deleted`, `access_granted`, `access_revoked`, but not all are currently emitted by routes.
- Ingest event metadata includes `minio_key`, chunk count, language, OCR chunk count, duplicate count/IDs, PII detection categories, and sensitivity set.
- Exact duplicates are traced by `documents.content_hash`; early exact duplicate detection returns `duplicate_of`.

## Meeting ingestion lineage
```mermaid
flowchart TD
  Upload[POST /api/meetings/upload] --> MinIO[MinIO meeting object]
  Upload --> Meeting[(meetings)]
  Meeting --> Task[Celery meeting.process]
  Task --> Status1[status=processing]
  Task --> Audio[Temporary WAV]
  Audio --> ASR[faster-whisper segments]
  Audio --> Diarization[pyannote turns]
  ASR --> Merge[Merged speaker segments]
  Diarization --> Merge
  Merge --> Transcript[(transcripts)]
  Merge --> Segments[(transcript_segments)]
  Merge --> Chunks[meeting transcript chunks]
  Chunks --> MMilvus[(Milvus meeting_transcript_chunks)]
  Chunks --> MES[(Elasticsearch meeting_chunks)]
  Merge --> LLM[Meeting LLM analysis]
  LLM --> Summary[(meeting_summaries)]
  LLM --> Actions[(action_items)]
  Task --> Status2[status=completed or failed]
```

- Upload route: `src/api/routes/meetings.py`.
- Processing task: `src/workers/meeting_pipeline.py`.
- Original recording lineage:
  - `meetings.minio_key` points to the MinIO object.
  - `meetings.file_size_bytes` stores upload size.
- Processing status:
  - `meetings.status` changes `pending` -> `processing` -> `completed` or `failed`.
  - `actual_start`, `actual_end`, and `duration_seconds` are set by `set_meeting_status()`.
- Transcript lineage:
  - `transcripts.meeting_id` links full transcript text to the source meeting.
  - `transcripts.transcription_model` records the Whisper model path/name from `WHISPER_MODEL`.
  - `transcripts.confidence_avg` stores average merged segment confidence when available.
- Segment lineage:
  - `transcript_segments.transcript_id` links segment to transcript.
  - `transcript_segments.meeting_id` denormalizes meeting lookup.
  - `transcript_segments.speaker_label`, `start_time_ms`, `end_time_ms`, `text`, `confidence`, `chunk_id` trace speaker/time alignment.

## OCR / transcription / diarization lineage
- **Document OCR/text extraction**
  - PDF extraction path: `src/multimodal/documents/pdf_extractor.py`.
  - Excel extraction path: `src/multimodal/documents/excel_extractor.py`.
  - Chunk source is carried as `source` (`text` or `ocr`) in chunk records and citations.
  - `document_events.metadata.ocr_chunks` counts OCR chunks for a completed ingestion.
- **Transcription**
  - Implemented in `src/services/meeting_intelligence/transcriber.py`.
  - Uses `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE`, `WHISPER_BEAM_SIZE`, and language input.
  - Filters high `no_speech_prob` segments before merge.
  - Persisted trace is at transcript/segment level, not raw Whisper segment JSON.
- **Diarization**
  - Implemented in `src/services/meeting_intelligence/diarizer.py`.
  - Uses `PYANNOTE_MODEL`, `PYANNOTE_DEVICE`, and optional HuggingFace token/local model path.
  - Persisted trace is the merged `speaker_label` on `transcript_segments`, not raw pyannote turn objects.
- **Merge**
  - Implemented in `src/services/meeting_intelligence/merger.py`.
  - Output is persisted as `transcript_segments` with timing, speaker label, and confidence.

## Embedding lineage
| Corpus | Embedding path | Stored lineage |
|---|---|---|
| Documents | `src/services/embeddings/embedder.py` -> `src/data/vector_store/milvus_adapter.py` | Milvus `document_chunks`: `chunk_id`, `doc_id`, `page_num`, `source`, `text`, 384-dim `embedding`. |
| Meetings | `src/workers/meeting_pipeline.py` -> `src/data/vector_store/meeting_milvus_adapter.py` | Milvus `meeting_transcript_chunks`: `chunk_id`, `meeting_id`, `speaker_label`, `start_time_ms`, `end_time_ms`, `text`, 1024-dim `embedding`. |

- Document embedding model is controlled by `EMBEDDING_MODEL`.
- Document embedding cache keys include model name and SHA-256 of text in Redis (`emb:<sha256(model:text)>`).
- Meeting embedding model is controlled by `MEETING_EMBEDDING_MODEL`.
- Elasticsearch mirrors chunk lineage for keyword retrieval:
  - `document_chunks` index: `chunk_id`, `doc_id`, `page_num`, `source`, `lang`, `text`, `keywords`.
  - `meeting_chunks` index: `chunk_id`, `meeting_id`, `speaker_label`, `start_time_ms`, `end_time_ms`, `text`, `lang`.

## LLM output lineage
### RAG answers
- `src/services/rag/pipeline.py` logs RAG LLM usage through `log_llm_call()`.
- `llm_call_events` stores:
  - `run_id` from `conversation_id` or `session_id`.
  - `task_type` (`rag_query` or `rag_query_stream`).
  - `provider`, `model_name`, language, token counts, latency, success, error, energy estimates, and metadata.
  - Metadata includes role, prompt fingerprint, search mode, question length, prompt chars, answer chars, chunk counts, top scores, retrieval latency, lineage edge count, and source type counts.
- RAG structured logs in `src/services/rag/pipeline.py` include `session_id`, `conversation_id`, `role`, `detected_language`, `prompt_fingerprint`, `question`, `system_prompt`, retrieved doc IDs/pages/scores, `chunks_used`, `lineage_edges`, `answer`, and latency values.

### Document enrichment outputs
- Async task: `src/workers/document_enrichment.py`.
- Output fields are written back to `documents`:
  - `doc_type`, `brief_summary`, `keywords`, `entities`, `sensitivity_level`.
- Enrichment event is written to `document_events` with metadata including `doc_type`, sensitivity, keyword count, and summary character count.
- `src/services/elibrary/analyser.py` logs classification and summarization LLM calls into `llm_call_events` with `task_type`, document/minio identifiers, strategy metadata, and success/failure.

### Meeting LLM outputs
- Implemented in `src/services/meeting_intelligence/analyser.py`.
- Summary outputs are persisted to `meeting_summaries`:
  - `summary_id`, `meeting_id`, `summary_type`, `content`, `key_topics`, `decisions_made`, `open_questions`, `model_name`, `generated_at`.
- Action-item outputs are persisted to `action_items`:
  - `action_id`, `meeting_id`, `title`, `description`, `assigned_to`, `assigned_name`, `due_date`, `priority`, `status`, `source_quote`, `created_by_ai`, timestamps.
- Meeting analyzer parses JSON and skips invalid parsed outputs.
- Current detailed SQL LLM call lineage for meeting production summaries/actions is limited; these calls use `ollama_adapter.complete()` directly and do not call `log_llm_call()`.

## Search / retrieval traceability
```mermaid
flowchart LR
  Query[Question] --> Safety[Safety checks]
  Query --> Retriever[retrieve()]
  Retriever --> DVec[Milvus document_chunks]
  Retriever --> DES[Elasticsearch document_chunks]
  Retriever --> MVec[Milvus meeting_transcript_chunks]
  Retriever --> MES[Elasticsearch meeting_chunks]
  DVec --> Merge[score normalization and merge]
  DES --> Merge
  MVec --> Merge
  MES --> Merge
  Merge --> Citations[Source citations]
  Citations --> Logs[RAG JSON logs]
  Citations --> Response[API response / SSE sources event]
```

- Retrieval code: `src/services/rag/retriever.py`.
- Query routes: `src/api/routes/query.py`.
- Sync response includes `sources`, `lineage`, `chunks_used`, and `model`.
- Streaming response emits:
  - `sources` event with `doc_id`, `page_num`, source type, score, excerpt, meeting speaker/time metadata.
  - `lineage` event when lineage mode is used.
  - `token`, `error`, and `done` events.
- RAG logs are emitted as JSON and also sent directly to Elasticsearch by `_ElasticsearchHandler` for messages `rag_query` and `rag_query_stream`.
- Retrieval metrics:
  - `enterprise_ai_rag_retrieval_score`
  - `enterprise_ai_rag_retrieval_score_by_role`
  - `enterprise_ai_rag_chunks_returned`
  - `enterprise_ai_rag_no_results_total`
  - `enterprise_ai_query_requests_total`

## Asset lineage and knowledge graph traceability
- Staging table: `asset_lineage`.
- Key edge columns:
  - `source_asset_type`, `source_asset_id`
  - `target_asset_type`, `target_asset_id`
  - `relationship_type`
  - `composite_relationship_score`, `evidence_confidence_score`, `semantic_similarity_score`, `cooccurrence_count`, `cooccurrence_score`, `relationship_type_weight`, `context_match_score`
  - `evidence_text`, `evidence_source`, `extraction_method`, `extraction_model`, `extraction_version`, `properties`, timestamps
- Lookup helpers: `src/services/rag/lineage.py`.
- Population script: `scripts/populate_asset_lineage.py`.
  - Reads `sample_docs_for_evaluation`, `sample_meetings_for_evaluation`, MinIO document text, and meeting transcripts.
  - Uses embeddings, GLiNER entities, heuristic relationship inference, and optional local LLM classification.
  - Writes upserted edges to `asset_lineage`.
- Relationship labels/weights: `scripts/asset_lineage_relationships.py`.
- Additional graph artifact: `output/knowledge_graph/knowledge_graph.json`.
- RAG lineage mode reads both `asset_lineage` and `output/knowledge_graph/knowledge_graph.json`.

## Evaluation traceability
| Evaluation area | Tables / files | Trace fields |
|---|---|---|
| Promptfoo RAG evals | `promptfoo_eval_runs`, `promptfoo_eval_results`, `evals/datasets/rag_tests.yaml`, `evals/promptfooconfig.yaml` | `run_id`, `pipeline_context`, `config_path`, `output_path`, command, pass/fail, question, top_k, role, chunks/sources, model, assertions, output. |
| Classification evals | `classification_eval_runs`, `classification_eval_results` | Run config, model, prompt/pipeline version, source document metadata, predictions, actual labels, entities, keywords, summaries, raw/parsed response, JSON validity, latency/errors. |
| Meeting evals | `meeting_eval_runs`, `meeting_eval_results` | Dataset/model/provider, meeting id/key, language/type/noise, predicted summary/decisions/actions/questions/speaker attribution, gold values, raw/parsed response, JSON validity, latency/errors. |
| Chunking evals | `chunking_eval_runs`, `chunking_eval_strategy_results`, `chunking_eval_document_results` | Run config, data dir, strategy, scores, total chunks, processing time, embedding call estimates, per-document smart/legacy chunk counts. |
| Speaker identity evals | `synthetic_speaker_profiles`, `synthetic_speaker_identity_eval` | Speaker/profile identity evaluation data and result status. |

- Promptfoo execution is managed by `run_evals_task()` in `src/services/pipeline/tasks.py`.
- Eval APIs are exposed in `src/api/routes/evals.py`.
- Metrics dashboards read summarized views through `src/api/routes/metrics.py`.
- Evaluation result tables preserve raw responses and parse errors where implemented.

## Dashboard metric traceability
- Frontend dashboard code: `frontend/src/pages/ModelPerformance.tsx`.
- API client functions: `frontend/src/api/client.ts`.
- Metrics API routes: `src/api/routes/metrics.py`.
- Dashboard sources:
  - Meeting Intelligence metrics from `meeting_eval_run_summary`, `meeting_eval_breakdown_summary`, and `meeting_eval_results`.
  - LLM ESG metrics from `llm_call_events` and aggregate queries/views such as `llm_usage_run_summary`, `llm_usage_doc_summary`, and `llm_usage_grafana_metrics`.
  - Promptfoo metrics from `promptfoo_eval_run_summary`, `promptfoo_eval_results`.
  - Chunking metrics from `chunking_eval_run_summary`, `chunking_eval_strategy_summary`, `chunking_eval_metric_comparison`, and `chunking_eval_document_results`.
  - Classification metrics from `classification_eval_runs`, `classification_eval_results`, and summary helpers in `src/services/evaluation/classification_metrics.py`.
- Grafana dashboards:
  - Provisioning: `infra/docker/grafana/provisioning/`.
  - Dashboard JSON: `infra/docker/grafana/provisioning/dashboards/enterprise_ai.json`.
  - Datasources: Prometheus, Tempo, and PostgreSQL YAML files under `infra/docker/grafana/provisioning/datasources/`.

## Logs and observability
| Surface | Implementation | Trace value |
|---|---|---|
| JSON stdout logs | `src/observability/logging/__init__.py` | All application logs as JSON to stdout. |
| Direct RAG logs to Elasticsearch | `_ElasticsearchHandler` | `rag_query` and `rag_query_stream` records indexed into `enterprise-ai-logs-YYYY.MM.DD`. |
| Filebeat logs | `infra/docker/filebeat/filebeat.yml`, `docker-compose.yaml` | Ships Docker logs to Elasticsearch. |
| Prometheus metrics | `src/observability/metrics/__init__.py`, `/metrics` | LLM, safety, retrieval, prompt, answer length, embedding-cache metrics. |
| Tracing | `src/observability/tracing`, `infra/docker/otel/config.yaml`, Tempo | RAG pipeline spans such as `handle_query`, `rag_retrieve`, `build_prompt`, `llm_complete`, `llm_stream`. |
| LLM SQL logs | `llm_call_events` | Token/latency/success/energy estimates and run/document/task metadata. |
| Batch metrics | `src/observability/batch_metrics.py` | Best-effort batch LLM metrics integration. |

## Human verification points
- E-Library detail drawer (`frontend/src/pages/ELibrary.tsx`) allows humans to inspect document summary, keywords, entities, retention, file metadata, and duplicate matches.
- Chat UI shows source citations and lineage output when enabled, allowing humans to inspect evidence behind an answer.
- Meeting Intelligence fixture browser (`frontend/src/pages/MeetingIntelligence.tsx`) shows gold summaries, speakers, decisions, action items, and open questions for synthetic/evaluation samples.
- Model Performance dashboard (`frontend/src/pages/ModelPerformance.tsx`) exposes failed/error examples and metric breakdowns for evaluations.
- Promptfoo eval selection/status endpoints allow operators to run selected RAG tests and inspect pass/fail output.
- Current code does not implement a formal human approval workflow for summaries, metadata, action items, lineage edges, or access changes.

## Known gaps before deployment
- No complete human audit workflow is implemented for reviewing and approving AI outputs.
- `document_events` DDL lists events such as `accessed`, `downloaded`, `deleted`, and access grant/revoke, but current route code does not consistently emit these events.
- Meeting upload is unauthenticated and does not populate `organizer_id` or `meeting_participants`, limiting traceability from uploader to meeting.
- Raw OCR output, raw Whisper segments, and raw pyannote diarization turns are not persisted; only processed chunks/merged segments are retained.
- Production meeting summary/action LLM calls do not currently write detailed `llm_call_events`.
- Embedding model version/name is not stored with each Milvus vector row; it is available from environment/config and cache key design for documents, but not persisted per vector.
- Elasticsearch and Milvus indexes store derived chunks but do not have database-enforced foreign keys to PostgreSQL records.
- RAG responses are logged with question/answer and source metadata, but there is no first-class `query_runs` table.
- RAG streaming buffers the full LLM answer for PII redaction before re-streaming, so token timing in UI is not a raw provider stream trace.
- Asset lineage population is script-driven and depends on sample/evaluation tables; operational meeting/document lineage generation is not automatically run by ingestion pipelines.
- Neo4j is deployed and exportable/importable, but active RAG lineage lookup is implemented against `asset_lineage` and JSON graph artifacts.
- Network isolation is not strict in current `docker-compose.yaml` because networks are configured with `internal: false`.
