# Data Design

## Design goals
- Use PostgreSQL as the control plane for users, RBAC, document registry, meeting outputs, evaluation results, retention, lineage, and LLM usage.
- Use MinIO for source object storage.
- Use Milvus for semantic vector search and Elasticsearch for keyword/BM25 search.
- Keep document and meeting retrieval indexes separate while merging results in the RAG layer.
- Preserve export/import portability through `export_tool/` and `import_tool/`.

## Component overview
| Store | Implemented artifacts | Responsibility |
|---|---|---|
| PostgreSQL | `infra/docker/postgres/*.sql`, `src/data/relational/models.py` | Relational source of truth and analytics/evaluation storage. |
| MinIO | `MINIO_BUCKET`, `MINIO_BUCKET_MEETINGS` | Raw source documents and meeting recordings. |
| Milvus | `src/data/vector_store/milvus_adapter.py`, `meeting_milvus_adapter.py` | Vector indexes for RAG retrieval and duplicate detection. |
| Elasticsearch | `src/data/search/elasticsearch_adapter.py`, `meeting_elasticsearch_adapter.py` | BM25 indexes for document and meeting chunks; logs from Filebeat. |
| Redis | `src/services/tasks.py` | Celery broker/backend. |
| Neo4j | `docker-compose.yaml`, export/import tools | Graph store included in deployment/tooling; active RAG lineage uses PostgreSQL `asset_lineage`. |

## Data model overview
```mermaid
erDiagram
  users ||--o{ user_group_memberships : has
  groups ||--o{ user_group_memberships : contains
  collections ||--o{ documents : groups
  documents ||--o{ document_pipeline_runs : tracks
  documents ||--o{ document_events : audits
  documents ||--o| document_retention : retains
  retention_policies ||--o{ document_retention : applies
  meetings ||--o{ meeting_participants : includes
  meetings ||--o{ transcripts : has
  transcripts ||--o{ transcript_segments : contains
  meetings ||--o{ meeting_summaries : summarizes
  meetings ||--o{ action_items : extracts
```

## Core PostgreSQL domains
| Domain | Tables |
|---|---|
| RBAC | `users`, `groups`, `user_group_memberships`, `document_access`, `collection_access` |
| Documents | `collections`, `documents`, `document_pipeline_runs`, `document_events` |
| Compliance | `retention_policies`, `document_retention` |
| Meetings | `meetings`, `meeting_participants`, `transcripts`, `transcript_segments`, `meeting_summaries`, `action_items` |
| LLM observability | `llm_call_events` and views from `infra/docker/postgres/09_llm_usage_ddl.sql` |
| Lineage | `asset_lineage` |
| Evaluation | `classification_eval_*`, `meeting_eval_*`, `promptfoo_eval_*`, `chunking_eval_*`, `sample_docs_for_evaluation`, `sample_meetings_for_evaluation` |
| Speaker evaluation | `synthetic_speaker_profiles`, `synthetic_speaker_identity_eval` |

## Data flow
### Document ingestion
```mermaid
flowchart LR
  MinIO[MinIO documents] --> Extract[PDF/Excel/TXT extraction]
  Extract --> Chunk[Smart or legacy chunking]
  Chunk --> Hash[Content hash and PII scan]
  Hash --> Registry[(PostgreSQL documents)]
  Chunk --> Embed[Document embeddings]
  Embed --> DocMilvus[(Milvus document_chunks)]
  Chunk --> DocES[(Elasticsearch document_chunks)]
  Registry --> Enrich[Async enrichment]
  Enrich --> Registry
  Enrich --> Retention[(document_retention)]
```

### Meeting processing
```mermaid
flowchart LR
  Upload[Meeting upload] --> MinIO[(MinIO meetings)]
  Upload --> Meeting[(PostgreSQL meetings)]
  MinIO --> Audio[FFmpeg audio extraction]
  Audio --> ASR[faster-whisper]
  Audio --> Diarize[pyannote]
  ASR --> Merge[Merge speaker labels]
  Diarize --> Merge
  Merge --> Transcript[(transcripts, transcript_segments)]
  Merge --> MChunk[Meeting chunks]
  MChunk --> MMilvus[(Milvus meeting_transcript_chunks)]
  MChunk --> MES[(Elasticsearch meeting_chunks)]
  Merge --> Summary[(meeting_summaries, action_items)]
```

## Vector and search schemas
| Index / collection | Fields | Notes |
|---|---|---|
| Milvus `document_chunks` | `chunk_id`, `doc_id`, `page_num`, `source`, `text`, `embedding` | 384-dim vectors, HNSW, cosine. |
| Milvus `meeting_transcript_chunks` | `chunk_id`, `meeting_id`, `speaker_label`, `start_time_ms`, `end_time_ms`, `text`, `embedding` | 1024-dim vectors, HNSW, cosine. |
| Elasticsearch `document_chunks` | `chunk_id`, `doc_id`, `page_num`, `source`, `lang`, `text`, `keywords` | Arabic analyzer with English subfield. |
| Elasticsearch `meeting_chunks` | `chunk_id`, `meeting_id`, `speaker_label`, `start_time_ms`, `end_time_ms`, `text`, `lang` | English analyzer for `text`. |

## Service interactions
| Writer | Data written |
|---|---|
| `document_pipeline.py` | `documents`, `document_pipeline_runs`, `document_events`, Milvus `document_chunks`, Elasticsearch `document_chunks`. |
| `document_enrichment.py` | Enrichment fields on `documents`, `document_retention`, `document_events`, `llm_call_events`. |
| `meeting_pipeline.py` | `meetings.status`, `transcripts`, `transcript_segments`, Milvus `meeting_transcript_chunks`, Elasticsearch `meeting_chunks`, `meeting_summaries`, `action_items`. |
| `rag/pipeline.py` | `llm_call_events` and Prometheus/trace metrics. |
| Evaluation scripts/routes | Evaluation result tables and metrics views. |

## Failure handling
- PostgreSQL init DDL is loaded by mounting `infra/docker/postgres/` into `/docker-entrypoint-initdb.d`.
- Document ingestion writes `document_pipeline_runs.status` and `error_message`.
- Exact duplicate documents are skipped before embedding and mark a pipeline run failed with `exact_duplicate`.
- Elasticsearch bulk indexing logs warnings for partial failures.
- Milvus/Elasticsearch meeting indexing failures are warnings in the meeting pipeline.
- LLM event logging is best-effort and does not fail the caller.

## Security considerations
- `documents.sensitivity_level` is used for API-level filtering.
- Meeting access is based on `meeting_participants.user_id` except for executive users.
- Password hashes are stored in `users.password_hash` and verified with bcrypt.
- Source object stores depend on MinIO credentials from environment variables.
- Elasticsearch security is disabled in Compose and intended for internal-network use.

## Performance considerations
- PostgreSQL has targeted indexes from DDL files, including document sensitivity/type/hash, pipeline status/key, meeting status/created time, segment meeting/speaker/chunk, and evaluation lookup fields.
- Milvus uses HNSW indexes for vector retrieval.
- Elasticsearch indexes use one shard and zero replicas for local/single-node deployment.
- Document pipeline uses a `ThreadPoolExecutor` with `PIPELINE_WORKERS`.
- Meeting worker concurrency is intentionally one due to ASR/diarization memory cost.

## Maintainability considerations
- ORM model names mirror PostgreSQL table names in `src/data/relational/models.py`.
- DDL files are additive and ordered numerically in `infra/docker/postgres/`.
- Adapters isolate Milvus and Elasticsearch schema construction.
- Export/import utilities use portable parquet/ndjson/csv artifacts in `export_tool/exports/`.

## Known trade-offs
- Data is intentionally denormalized across PostgreSQL, Milvus, and Elasticsearch to support different query types.
- Chunk text is duplicated in Milvus and Elasticsearch for retrieval convenience.
- Some access-control tables are present before the route layer fully uses them.
- Evaluation and operational data share the same PostgreSQL database.

## Design observations / risks
- Document chunk `doc_id` values can be MinIO keys, titles, or UUIDs depending on index age; query code compensates by allowing all three identifiers.
- SQLAlchemy models and DDL should be kept in sync manually; there is no Alembic migration flow in the implemented startup path.
- Meeting upload creates operational data without participant rows, which affects access-control completeness.
- Neo4j is deployed and included in export/import tooling, but active RAG lineage lookup uses PostgreSQL `asset_lineage`.
- Elasticsearch meeting text uses an English analyzer while document search supports Arabic/English multi-field search.
