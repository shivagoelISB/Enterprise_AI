# AI Search Specification

## Purpose
- Answer user questions over indexed enterprise documents and meeting transcripts using hybrid semantic and keyword retrieval plus an on-prem Ollama LLM.
- Provide grounded citations, optional lineage evidence, streaming responses, role-aware access filtering, and safety checks.

## Users
| User / role | Search behavior |
|---|---|
| `executive` | Can retrieve all document sensitivity levels and all meetings. |
| `analyst`, `compliance`, `it_admin` | Can retrieve `public`, `internal`, `confidential` documents and accessible meetings. |
| `general` | Can retrieve `public`, `internal` documents and accessible meetings. |

## Current capabilities
- Sync RAG query endpoint: `POST /api/query/`
- SSE streaming RAG endpoint: `POST /api/query/stream`
- Model discovery endpoint: `GET /api/models/`
- Hybrid retrieval from:
  - Milvus `document_chunks`
  - Elasticsearch `document_chunks`
  - Milvus `meeting_transcript_chunks`
  - Elasticsearch `meeting_chunks`
- Weighted score merge with `SEMANTIC_WEIGHT` from `src/services/rag/retriever.py`.
- Source citations for document and meeting chunks.
- Optional lineage mode via `search_mode: "lineage"` using `src/services/rag/lineage.py` and `asset_lineage`.
- Language-sensitive answers for English and Arabic.
- Prompt role framing via `src/services/rag/prompt_builder.py`.
- Query safety gate for harmful terms and PII.
- Output PII redaction before returning or streaming text.
- Observability:
  - Retrieval/LLM metrics in `src/observability/metrics`
  - LLM call persistence through `src/observability/llm_usage.py`
  - tracing spans in `src/services/rag/pipeline.py`

## Inputs
| Input | Source | Notes |
|---|---|---|
| `question` | `QueryRequest` | Required text question. Current schema contains duplicate field declarations; effective runtime field is unrestricted `str`. |
| `top_k` | `QueryRequest` | Number of chunks returned to prompt; frontend slider uses 1-15. |
| `session_id` | `QueryRequest` | Used for observability grouping. |
| `conversation_id` | `QueryRequest` | Used for observability grouping. |
| `model` | `QueryRequest` | Optional Ollama model id. |
| `search_mode` | `QueryRequest` | `hybrid` or `lineage`; anything except `lineage` is normalized to `hybrid`. |
| JWT token | Authorization header | Optional for sync route but used for RBAC when present; streaming route uses same dependency. |

## Outputs
| Output | Description |
|---|---|
| `answer` | LLM answer grounded in retrieved context, or a no-context refusal. |
| `sources` | Document/meeting citations with `doc_id`, `page_num`, `source`, score, excerpt, and meeting timing fields when applicable. |
| `lineage` | Optional lineage edges in lineage mode. |
| `chunks_used` | Count of retrieved chunks included by the RAG pipeline. |
| `model` | Requested or active Ollama model id. |
| SSE events | `sources`, `lineage`, `token`, `error`, `done`. |

## Core workflows
- **Streaming chat**
  - Frontend `frontend/src/pages/Chat.tsx` calls `queryRagStream()` in `frontend/src/api/client.ts`.
  - API route `/api/query/stream` validates query safety.
  - Route derives allowed document identifiers from `documents.doc_id`, `documents.minio_key`, and `documents.title`.
  - Route derives allowed meetings from `meeting_participants` unless role is `executive`.
  - Retriever embeds query and searches Milvus/Elasticsearch document and meeting indexes.
  - API emits source events, then buffers LLM tokens, redacts PII, and re-streams clean text.
- **Sync query**
  - `/api/query/` performs the same safety, RBAC, retrieval, LLM, and PII-redaction flow.
  - Response is returned as `QueryResponse`.
- **Hybrid retrieval**
  - `src/services/rag/retriever.py` gets semantic hits and BM25 hits.
  - Semantic and keyword scores are normalized.
  - Combined score is `SEMANTIC_WEIGHT * semantic + (1 - SEMANTIC_WEIGHT) * keyword`.
  - Results are deduplicated by `source_type::chunk_id`.
- **Generation**
  - `src/services/rag/pipeline.py` builds context under `RAG_MAX_CONTEXT_CHARS`.
  - If top score is below `RAG_MIN_RELEVANCE_SCORE` and no lineage context exists, the pipeline returns a no-context answer.
  - Ollama call is made through `src/services/llm/ollama_adapter.py`.

## Data dependencies
| Data | Location |
|---|---|
| Document chunks | Milvus `document_chunks`, Elasticsearch `document_chunks` |
| Meeting chunks | Milvus `meeting_transcript_chunks`, Elasticsearch `meeting_chunks` |
| Document RBAC metadata | PostgreSQL `documents` |
| Meeting access metadata | PostgreSQL `meetings`, `meeting_participants` |
| Lineage records | PostgreSQL `asset_lineage` |
| LLM logs | PostgreSQL `llm_call_events` |

## API dependencies
| Route | File | Purpose |
|---|---|---|
| `POST /api/query/` | `src/api/routes/query.py` | Full RAG response. |
| `POST /api/query/stream` | `src/api/routes/query.py` | SSE streaming RAG response. |
| `GET /api/models/` | `src/api/routes/models.py` | List pulled Ollama models. |
| `GET /api/auth/me` | `src/api/routes/auth.py` | Frontend role/profile context. |

## Storage dependencies
| Store | Required objects |
|---|---|
| PostgreSQL | `documents`, `meeting_participants`, `meetings`, `asset_lineage`, `llm_call_events`. |
| Milvus | `document_chunks` dim 384, `meeting_transcript_chunks` dim 1024. |
| Elasticsearch | `document_chunks`, `meeting_chunks`. |
| Ollama | Model ids returned by `/v1/models`. |

## Constraints
- Document embedding model dimension is fixed at 384 for `document_chunks`.
- Meeting embedding model dimension is fixed at 1024 for `meeting_transcript_chunks`.
- Default search candidate count is `RAG_CANDIDATE_K=20`; default returned chunks is `RAG_TOP_K=5`.
- Context is capped by `RAG_MAX_CONTEXT_CHARS`, default `6000`.
- Minimum relevance default is `RAG_MIN_RELEVANCE_SCORE=0.55`.
- Safety filter blocks hard-coded harmful terms and PII-containing queries.
- Streaming response is buffered before final token delivery so output PII redaction can be applied.

## Known limitations
- No cross-encoder reranker is implemented.
- Search filters are limited to role/sensitivity and meeting access; arbitrary metadata filters are not exposed in `/api/query`.
- Query schema in `src/api/schemas/query.py` declares `question`, `top_k`, and role-related fields twice.
- Meeting keyword search uses English analyzer only in `meeting_elasticsearch_adapter.py`.
- If Milvus or Elasticsearch indexes are empty/missing, retrieval can return no results; meeting search fails soft for missing meeting indexes.
- Lineage mode depends on populated `asset_lineage`; no lineage generation occurs in the query path.

## Deployment notes
- Search services in `docker-compose.yaml`:
  - `milvus`, `etcd`, `minio`
  - `elasticsearch`
  - `ollama`
  - `api`
- Relevant env vars:
  - `LLM_BASE_URL`, `LLM_MODEL`, `LLM_TIMEOUT`, `LLM_MAX_TOKENS`
  - `SEMANTIC_WEIGHT`
  - `RAG_TOP_K`, `RAG_CANDIDATE_K`, `RAG_MAX_CONTEXT_CHARS`, `RAG_MIN_RELEVANCE_SCORE`
  - `MILVUS_HOST`, `MILVUS_PORT`, `ELASTICSEARCH_URL`
  - `MEETING_EMBEDDING_MODEL`
- Document indexes are populated by `src/services/pipeline/document_pipeline.py`.
- Meeting indexes are populated by `src/workers/meeting_pipeline.py`.
