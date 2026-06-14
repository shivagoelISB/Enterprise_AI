# Platform Design

## Design goals
- Run an on-premise Enterprise AI stack with local storage, local retrieval, and Ollama-backed LLM calls.
- Keep the API as the orchestration layer for authentication, RBAC, RAG, E-Library, Meeting Intelligence, evaluations, and metrics.
- Separate online user flows from heavier asynchronous pipelines using Celery workers.
- Provide operational visibility through Prometheus, OpenTelemetry/Tempo, Grafana, and Elasticsearch/Filebeat logs.

## Component overview
| Component | Implementation | Responsibility |
|---|---|---|
| React frontend | `frontend/src/App.tsx`, `frontend/src/pages/*` | Authenticated SPA for chat, E-Library, meeting fixtures, and model performance dashboards. |
| API service | `src/api/main.py` | FastAPI app, route mounting, CORS, rate limiting, health, Prometheus endpoint. |
| Auth/RBAC | `src/api/routes/auth.py`, `src/api/middleware/auth.py` | JWT login, role derivation, sensitivity-level access mapping. |
| Document pipeline | `src/services/pipeline/document_pipeline.py`, `src/services/pipeline/tasks.py` | MinIO document ingestion, chunking, embeddings, search indexes, audit records. |
| Meeting pipeline | `src/workers/meeting_pipeline.py` | Recording processing, ASR, diarization, transcript indexing, summaries, action items. |
| LLM adapter | `src/services/llm/ollama_adapter.py` | OpenAI-compatible client pointed at local Ollama. |
| Relational store | `src/data/relational/models.py`, `infra/docker/postgres/*.sql` | Users, documents, meetings, evaluation results, LLM usage, retention, lineage. |
| Vector store | `src/data/vector_store/*` | Milvus collections for document and meeting embeddings. |
| Search store | `src/data/search/*` | Elasticsearch BM25 indexes for document and meeting chunks. |
| Observability | `src/observability/*`, `infra/docker/*` | Metrics, traces, JSON logs, LLM usage estimates, dashboards. |

```mermaid
flowchart LR
  User[User browser] --> Frontend[React SPA / nginx]
  Frontend --> API[FastAPI api]
  API --> Postgres[(PostgreSQL)]
  API --> Milvus[(Milvus)]
  API --> Elasticsearch[(Elasticsearch)]
  API --> Ollama[Ollama]
  API --> Redis[(Redis)]
  Redis --> Worker[Celery worker]
  Redis --> MeetingWorker[Celery worker-meeting]
  Worker --> MinIO[(MinIO)]
  Worker --> Postgres
  Worker --> Milvus
  Worker --> Elasticsearch
  Worker --> Ollama
  MeetingWorker --> MinIO
  MeetingWorker --> Postgres
  MeetingWorker --> Milvus
  MeetingWorker --> Elasticsearch
  MeetingWorker --> Ollama
  API --> Prometheus[Prometheus scrape /metrics]
  API --> OTel[OpenTelemetry Collector]
  OTel --> Tempo[Tempo]
  Prometheus --> Grafana[Grafana]
```

## Data flow
- Login starts at `POST /api/auth/login`, validates `users.password_hash`, derives a role from `groups`, then returns a JWT.
- Frontend stores token, username, and role in `localStorage` and sends the token through `Authorization: Bearer ...`.
- RAG requests flow through `/api/query/` or `/api/query/stream`, then into retrieval, prompt construction, Ollama generation, PII redaction, and citation response.
- Document ingestion is queued through `/api/pipeline/run`, processed by Celery, and writes to PostgreSQL, Milvus, and Elasticsearch.
- Meeting recordings are uploaded through `/api/meetings/upload`, stored in MinIO, and processed asynchronously by the dedicated meeting worker.
- Evaluation and model-performance screens read stored metrics from `/api/evals/*` and `/api/metrics/*`.

## User flow
```mermaid
flowchart TD
  Login[Login page] --> AuthAPI[POST /api/auth/login]
  AuthAPI --> Token[JWT stored in localStorage]
  Token --> Shell[App shell with sidebar]
  Shell --> Chat[Chat / RAG]
  Shell --> Library[E-Library]
  Shell --> Meetings[Meeting Intelligence fixtures]
  Shell --> Performance[Model Performance]
```

## Service interactions
| Interaction | Path / service | Notes |
|---|---|---|
| Frontend to API | `frontend/src/api/client.ts` | Uses relative `/api/*`; nginx proxies to `api:8000`. |
| API to PostgreSQL | `src/data/relational/database.py` | SQLAlchemy sessions for route and repository code. |
| API to Ollama | `src/services/llm/ollama_adapter.py` | OpenAI SDK with `LLM_BASE_URL + /v1`. |
| Celery broker/backend | `src/services/tasks.py` | Redis URL from `REDIS_URL`. |
| Worker queues | `celery`, `enrichment`, `meeting` | `worker-meeting` listens to `-Q meeting`; enrichment task routes to `enrichment`. |
| Logs to Elasticsearch | `infra/docker/filebeat/filebeat.yml` | Filebeat reads Docker logs and sends them to Elasticsearch. |

## Failure handling
- API health is exposed at `/health`; Prometheus metrics at `/metrics`.
- Rate limiting returns HTTP 429 in `src/api/middleware/rate_limiter.py`.
- RAG returns an unavailable-model answer or SSE error when Ollama is unavailable.
- Document pipeline records failed runs through `fail_pipeline_run()` and writes `document_events`.
- Meeting pipeline marks meeting status `failed` and retries with Celery `max_retries=2`.
- Meeting indexing failures to Milvus/Elasticsearch are logged as warnings and do not necessarily stop transcript persistence.
- LLM usage logging is best-effort and swallows database logging failures.

## Security considerations
- JWT auth uses HS256 with `JWT_SECRET_KEY`; tokens expire after `JWT_EXPIRE_HOURS`, default 8.
- Role-to-sensitivity mapping is implemented in `src/api/middleware/auth.py`.
- CORS origins are controlled by `ALLOWED_ORIGINS`.
- API rate limiting is per client IP and exempts health/docs/metrics.
- Meeting upload validates extension, file size, and magic bytes.
- RAG input safety checks block selected harmful terms and PII-containing queries.
- RAG output is scanned and redacted for PII before returning to the client.
- Docker Compose comments describe on-prem deployment, but `ai_internal` and `ai_observability` are currently `internal: false`.

## Performance considerations
- API runs Uvicorn with `--workers 4` in `Dockerfile`.
- `worker` has concurrency 2; `worker-meeting` has concurrency 1 to reduce memory contention.
- RAG retrieval fetches candidates from Milvus and Elasticsearch, then merges scores in process.
- Document pipeline parallelism is controlled by `PIPELINE_WORKERS`.
- Ollama is configured with `OLLAMA_NUM_PARALLEL=1` and `OLLAMA_MAX_LOADED_MODELS=1`.
- Meeting and document embedding models are cached as module-level singletons.
- Frontend uses local component state and fetches data directly; no client cache library is implemented.

## Maintainability considerations
- Routes are grouped by domain under `src/api/routes/`.
- Data access is split between ORM models and repository helpers under `src/data/repositories/`.
- Search and vector adapters isolate Elasticsearch and Milvus code.
- Prompt and LLM logic is centralized in `src/services/rag/`, `src/services/elibrary/`, `src/services/meeting_intelligence/`, and `src/services/llm/`.
- Docker init DDL files are ordered by numeric prefixes under `infra/docker/postgres/`.

## Known trade-offs
- The platform uses several specialized stores: PostgreSQL, MinIO, Milvus, Elasticsearch, Redis, and optionally Neo4j. This improves fit for each workload but increases operations burden.
- RBAC is enforced in application queries instead of database row-level security.
- Local Ollama avoids external LLM dependencies but constrains throughput and model size.
- In-memory rate limiting is simple but per-process and not shared across API workers.

## Design observations / risks
- `.env.example` defines `SECRET_KEY`, while auth code reads `JWT_SECRET_KEY`; deployments should set `JWT_SECRET_KEY` explicitly.
- `document_access` and `collection_access` exist, but the active document filtering path primarily uses sensitivity levels.
- Meeting upload does not require authentication and does not attach `organizer_id` or `meeting_participants`, so operational meeting access can be incomplete for non-executive users.
- The frontend Meeting Intelligence page reads synthetic evaluation samples, not the operational meeting list/upload workflow.
- Docker Compose comments say external egress can be blocked, but the networks are currently not marked internal.
