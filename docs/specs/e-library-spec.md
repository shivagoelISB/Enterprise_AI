# E-Library Specification

## Purpose
- Provide a searchable, role-filtered document catalog with AI-generated metadata, summaries, keywords/entities, sensitivity levels, duplicate detection, translation, and retention policy visibility.
- Back the RAG system with a document registry and ingestion pipeline.

## Users
| User / role | Implemented behavior |
|---|---|
| `executive` | Can view all sensitivity levels. |
| `analyst`, `compliance`, `it_admin` | Can view `public`, `internal`, `confidential`. |
| `general` | Can view `public`, `internal`. |

The frontend mirrors these levels in `frontend/src/pages/ELibrary.tsx`; the backend enforces them in `src/api/routes/documents.py`.

## Current capabilities
- List active documents with optional `doc_type` and `sensitivity_level` filters:
  - `GET /api/documents/`
- Retrieve one document by UUID:
  - `GET /api/documents/{doc_id}`
- Detect duplicate matches:
  - `GET /api/documents/{doc_id}/duplicates`
- Translate summary/text to Arabic or English using Ollama:
  - `POST /api/documents/translate`
- List retention policies:
  - `GET /api/compliance/retention/policies`
- List retention records, optionally expiring soon:
  - `GET /api/compliance/retention/documents?expiring_within_days=365`
- Get a document retention record:
  - `GET /api/compliance/retention/documents/{doc_id}`
- Backfill retention records:
  - `POST /api/compliance/retention/backfill`
- Ingest documents from MinIO:
  - `POST /api/pipeline/run`
  - `POST /api/pipeline/webhook/minio`
- Frontend E-Library page includes counts, filters, document cards, detail drawer, translation, duplicate check, and retention details.

## Inputs
| Input | Source | Notes |
|---|---|---|
| PDF files | MinIO `enterprise-ai-docs` | Extracted by `src/multimodal/documents/pdf_extractor.py`. |
| Excel files | MinIO `enterprise-ai-docs` | Extracted by `src/multimodal/documents/excel_extractor.py`. |
| TXT files | MinIO `enterprise-ai-docs` | Handled directly in document pipeline. |
| Pipeline trigger | `/api/pipeline/run` | `bucket`, `clean`; bucket must be in `ALLOWED_PIPELINE_BUCKETS`. |
| MinIO webhook | `/api/pipeline/webhook/minio` | Queues ingestion on `s3:ObjectCreated:*`. |
| Translation request | `/api/documents/translate` | `text`, `target_language` (`arabic` or `english`). |

## Outputs
| Output | Destination |
|---|---|
| Document registry row | PostgreSQL `documents` |
| Pipeline tracking | PostgreSQL `document_pipeline_runs`, `document_events` |
| Enriched metadata | `documents.doc_type`, `brief_summary`, `keywords`, `entities`, `sensitivity_level`, `content_hash` |
| Retention assignment | PostgreSQL `document_retention` |
| Chunk vectors | Milvus `document_chunks` |
| BM25 index docs | Elasticsearch `document_chunks` |
| Duplicate matches | API response, not persisted except source data in `documents`/Milvus |

## Core workflows
- **Document ingestion**
  - Admin/client triggers `/api/pipeline/run`.
  - `process_documents_task` runs document ingestion through `src/services/pipeline/document_pipeline.py`.
  - Pipeline scans supported files in MinIO.
  - Text is extracted and chunked with `CHUNKING_MODE`:
    - `smart`: content-aware chunking via `src/services/chunking/`
    - `legacy`: word-window chunking
  - Pipeline computes content hash and rejects exact duplicates before embedding.
  - PII scanner sets initial sensitivity to at least `confidential` when PII is found.
  - Chunks are embedded and indexed into Milvus and Elasticsearch.
  - Registry and audit records are written to PostgreSQL.
  - Async enrichment task `pipeline.enrich_document` is queued.
- **Async enrichment**
  - `src/workers/document_enrichment.py` calls `src/services/elibrary/analyser.py`.
  - Analyzer classifies `doc_type` and `sensitivity_level`.
  - Analyzer summarizes short docs with a single prompt and longer docs with refine summarization.
  - Enrichment updates the `documents` row and calls retention tagging.
- **Retention tagging**
  - `src/services/elibrary/compliance_tagger.py` selects an auto-apply policy by doc type and sensitivity.
  - Writes one `document_retention` row per document unless already present.
- **Duplicate detection**
  - Exact duplicate: `documents.content_hash` match.
  - Near duplicate: average source document vectors from Milvus and compare by cosine score with `SEMANTIC_DUP_THRESHOLD`.
- **Frontend browsing**
  - `frontend/src/pages/ELibrary.tsx` loads documents and expiring retentions.
  - User can filter by search text, doc type, and sensitivity.
  - Detail drawer displays summary, keywords, entities, retention, file info, translation, and duplicate detection.

## Data dependencies
| Table / collection | Purpose |
|---|---|
| `documents` | Canonical document metadata and enrichment fields. |
| `collections` | Optional collection metadata. |
| `document_pipeline_runs` | Per-object ingestion run status. |
| `document_events` | Audit-style ingest/enrichment events. |
| `retention_policies` | Policy definitions seeded by `infra/docker/postgres/07_compliance_ddl.sql`. |
| `document_retention` | Applied retention policy per document. |
| Milvus `document_chunks` | 384-dim chunk embeddings. |
| Elasticsearch `document_chunks` | BM25 text, keywords, language, page/source metadata. |

## API dependencies
| Route | File | Purpose |
|---|---|---|
| `GET /api/documents/` | `src/api/routes/documents.py` | List visible active documents. |
| `GET /api/documents/{doc_id}` | `src/api/routes/documents.py` | Fetch one visible document. |
| `GET /api/documents/{doc_id}/duplicates` | `src/api/routes/documents.py` | Run duplicate detection. |
| `POST /api/documents/translate` | `src/api/routes/documents.py` | Translate text via Ollama. |
| `POST /api/pipeline/run` | `src/api/routes/pipeline.py` | Queue document ingestion. |
| `GET /api/pipeline/status/{task_id}` | `src/api/routes/pipeline.py` | Fetch Celery task status. |
| `POST /api/pipeline/webhook/minio` | `src/api/routes/pipeline.py` | Queue ingestion from MinIO event. |
| `/api/compliance/retention/*` | `src/api/routes/compliance.py` | Retention policy/record APIs. |

## Storage dependencies
| Store | Use |
|---|---|
| MinIO | Reads source files from `MINIO_BUCKET`, default `enterprise-ai-docs`. |
| PostgreSQL | Document registry, pipeline runs, events, retention data. |
| Redis | Celery broker/backend. |
| Milvus | Vector index for document chunks and semantic duplicate checks. |
| Elasticsearch | Keyword index for document chunks. |
| Ollama | Classification, summarization, translation. |

## Constraints
- Supported ingestion extensions in current pipeline: `.pdf`, `.xlsx`, `.txt`.
- MIME map is defined only for PDF, XLSX, and TXT in `document_pipeline.py`.
- `ALLOWED_PIPELINE_BUCKETS` defaults to `enterprise-ai-docs,enterprise-ai-meetings`.
- Exact duplicates are skipped before embedding and mark the pipeline run as failed with `exact_duplicate`.
- Enrichment queue is rate-limited to `1/m` in `src/workers/document_enrichment.py`.
- `ENRICHMENT_ENABLED=false` skips enrichment.
- `DOC_ANALYSIS_ENABLED=false` returns safe default enrichment values from `analyse_document()`.

## Known limitations
- No upload endpoint for documents is implemented; documents must already be in MinIO or uploaded by scripts/tools outside the E-Library route.
- No document delete/archive route is implemented.
- No UI route to manually edit metadata, sensitivity, or retention policies.
- Document access tables exist, but E-Library list/detail filtering is implemented by role sensitivity only.
- Duplicate semantic detection depends on Milvus containing embeddings for the current document.
- Translation uses a general LLM prompt and does not persist translated text.

## Deployment notes
- Required services in Compose: `api`, `worker`, `postgres`, `redis`, `minio`, `milvus`, `elasticsearch`, `ollama`.
- Optional admin UIs: `pgadmin`, `attu`, `kibana`.
- Important env vars:
  - `MINIO_BUCKET`, `MINIO_ENDPOINT`, `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`
  - `CHUNKING_MODE`, `PIPELINE_WORKERS`
  - `EMBEDDING_MODEL`
  - `DOC_LLM_MODEL`, `DOC_LLM_TEMPERATURE`
  - `ENRICHMENT_ENABLED`
  - `SEMANTIC_DUP_THRESHOLD`
  - `STUFF_MAX_CHARS`, `REFINE_SECTION_CHARS`, `REFINE_MAX_STEPS`
- PostgreSQL DDL files:
  - `infra/docker/postgres/02_rbac_ddl.sql`
  - `infra/docker/postgres/04_tracking_ddl.sql`
  - `infra/docker/postgres/06_elibrary_ddl.sql`
  - `infra/docker/postgres/07_compliance_ddl.sql`
