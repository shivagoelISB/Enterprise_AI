# Platform Specification

## Purpose
- Provide an on-premise Enterprise AI platform for authenticated document search, E-Library metadata, Meeting Intelligence, evaluation dashboards, and observability.
- Expose a FastAPI backend (`src/api/main.py`) and React frontend (`frontend/src/App.tsx`) backed by PostgreSQL, Redis/Celery, MinIO, Milvus, Elasticsearch, Ollama, and optional observability services.

## Users
| User / role | Implemented access behavior |
|---|---|
| `executive` | Superuser role; can see all document sensitivity levels and all meetings. |
| `analyst` | Can see `public`, `internal`, `confidential` documents. |
| `compliance` | Can see `public`, `internal`, `confidential` documents. |
| `it_admin` | Can see `public`, `internal`, `confidential` documents. |
| `general` | Can see `public`, `internal` documents. |

Role derivation is implemented in `src/api/middleware/auth.py` from `users`, `groups`, and `user_group_memberships`.

## Current capabilities
- JWT login and current-user profile via:
  - `POST /api/auth/login`
  - `GET /api/auth/me`
- Role-based sensitivity filtering for document list and RAG retrieval.
- Meeting access filtering by meeting participant or executive role.
- FastAPI application with CORS, rate limiting, OpenAPI docs, health, and Prometheus metrics:
  - `/docs`, `/redoc`, `/health`, `/metrics`
- React SPA with authenticated views:
  - Chat / RAG: `frontend/src/pages/Chat.tsx`
  - E-Library: `frontend/src/pages/ELibrary.tsx`
  - Meeting Intelligence fixtures: `frontend/src/pages/MeetingIntelligence.tsx`
  - Model performance: `frontend/src/pages/ModelPerformance.tsx`
- Background task processing via Celery (`src/services/tasks.py`).
- On-prem LLM calls through Ollama OpenAI-compatible API (`src/services/llm/ollama_adapter.py`).
- Observability:
  - Prometheus metrics from `/metrics`
  - JSON logging setup in `src/observability/logging`
  - LLM usage persisted to `llm_call_events`
  - OTel/Tempo/Grafana services in Docker Compose
- Data import/export tooling:
  - `export_tool/`
  - `import_tool/`

## Inputs
- User credentials submitted to `/api/auth/login`.
- RAG and translation requests from frontend/API clients.
- Documents placed in MinIO bucket `enterprise-ai-docs`.
- Meeting recordings uploaded to `/api/meetings/upload`.
- Evaluation datasets under `evals/` and seeded evaluation tables.
- Configuration from `.env` and `.env.example`.

## Outputs
- JWT access tokens and authenticated user profile responses.
- RAG answers, citations, lineage edges, and SSE streamed tokens.
- Document metadata, retention records, duplicate matches, translations.
- Meeting records, transcripts, summaries, action items, and evaluation fixture views.
- Prometheus metrics, Elasticsearch logs, Tempo traces, and PostgreSQL LLM usage records.

## Core workflows
- **Authentication**
  - Client calls `POST /api/auth/login`.
  - API validates bcrypt password from `users.password_hash`.
  - API signs JWT with `JWT_SECRET_KEY` and includes derived role.
  - Frontend stores token in `localStorage`.
- **Document ingestion**
  - Client/admin triggers `POST /api/pipeline/run`.
  - Celery task `pipeline.process_documents` runs `src/services/pipeline/document_pipeline.py`.
  - Pipeline reads MinIO documents, extracts text, embeds chunks, writes PostgreSQL/Milvus/Elasticsearch, and queues enrichment.
- **Search**
  - Frontend sends `/api/query/stream`.
  - API applies safety checks, RBAC filters, hybrid retrieval, prompt construction, Ollama generation, and PII redaction.
- **Meeting processing**
  - Upload API stores recording in MinIO and queues Celery task `meeting.process`.
  - Dedicated `worker-meeting` runs ASR, diarization, chunk indexing, summary, and action-item extraction.
- **Frontend delivery**
  - Production frontend is served by nginx (`frontend/nginx.conf`) and proxies `/api/` to `api:8000`.

## Data dependencies
| Area | Tables / indexes / collections |
|---|---|
| Auth/RBAC | `users`, `groups`, `user_group_memberships`, `document_access`, `collection_access` |
| Documents | `collections`, `documents`, `document_pipeline_runs`, `document_events` |
| Compliance | `retention_policies`, `document_retention` |
| Meetings | `meetings`, `meeting_participants`, `transcripts`, `transcript_segments`, `meeting_summaries`, `action_items` |
| RAG lineage | `asset_lineage` |
| LLM observability | `llm_call_events` |
| Evaluation | `classification_eval_*`, `meeting_eval_*`, `promptfoo_eval_*`, `chunking_eval_*`, `sample_*` tables |
| Vector search | Milvus `document_chunks`, `meeting_transcript_chunks` |
| Keyword search | Elasticsearch `document_chunks`, `meeting_chunks`, log indexes |

## API dependencies
- FastAPI route modules mounted in `src/api/main.py`:
  - `src/api/routes/auth.py`
  - `src/api/routes/query.py`
  - `src/api/routes/documents.py`
  - `src/api/routes/pipeline.py`
  - `src/api/routes/meetings.py`
  - `src/api/routes/compliance.py`
  - `src/api/routes/evals.py`
  - `src/api/routes/models.py`
  - `src/api/routes/metrics.py`
- Ollama-compatible LLM endpoint:
  - `LLM_BASE_URL`, default container URL `http://ollama:11434`
- Local model discovery:
  - `GET /api/models/`

## Storage dependencies
| Service | Use |
|---|---|
| PostgreSQL | Relational registry, auth, RBAC, meeting outputs, compliance, eval, LLM usage. |
| Redis | Celery broker/backend. |
| MinIO | Source document and meeting recording object storage. |
| Milvus | Semantic vector indexes. |
| Elasticsearch | BM25 keyword indexes and log storage. |
| Neo4j | Included in Docker setup and import/export tooling; core API code primarily uses PostgreSQL `asset_lineage` for lineage query mode. |

## Constraints
- Runtime is intended to be on-premise; Docker Compose comments state no external API egress is required when images/models are local.
- Rate limiter is in-memory per API process (`RATE_LIMIT_REQUESTS`, `RATE_LIMIT_WINDOW_SECONDS`).
- JWT default secret fallback exists for development and must be overridden in production.
- Document sensitivity is enforced through API query filters, not database row-level security.
- Backend container runs Uvicorn with `--workers 4`; in-memory rate limits are per worker.

## Known limitations
- `document_access` and `collection_access` tables exist, but the implemented document list/RAG filtering primarily uses role-to-sensitivity levels.
- `SECRET_KEY` appears in `.env.example`, while auth middleware reads `JWT_SECRET_KEY`; production configuration should set `JWT_SECRET_KEY`.
- Meeting upload creates a meeting without organizer/participants, so non-executive access depends on participant rows being added elsewhere.
- The frontend Meeting Intelligence page currently displays evaluation fixtures from `/api/meetings/evaluation-samples`, not the uploaded-meeting operational list.
- Some README claims are broader than current code; this spec reflects implemented files and routes.

## Deployment notes
- Main production compose file: `docker-compose.yaml`.
- Development compose override: `docker-compose.dev.yaml`.
- GPU compose file: `docker-compose.nvidia_gpu.yaml`.
- Backend image: `Dockerfile`; frontend image: `frontend/Dockerfile`.
- PostgreSQL schema bootstrap files are mounted from `infra/docker/postgres/`.
- Key service names in Compose:
  - `api`, `frontend`, `worker`, `worker-meeting`
  - `postgres`, `redis`, `minio`, `milvus`, `etcd`, `elasticsearch`, `ollama`
  - `neo4j`, `kibana`, `filebeat`, `otel-collector`, `prometheus`, `pushgateway`, `tempo`, `grafana`, `pgadmin`, `attu`
- Default exposed ports include API `8000`, frontend `3010`, PostgreSQL `5432`, MinIO `9000/9001`, Elasticsearch `9200`, Milvus `19530/9091`, Ollama `11434`, Grafana `3000`, Prometheus `9090`.
