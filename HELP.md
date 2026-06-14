# Enterprise AI Platform — Quick Reference

## First-Time Setup

Promptfoo requires Node.js 22 or later. Install Node.js and Promptfoo manually before running evaluation targets:

```bash
node --version                    # must be v22.x or later
npm install -g promptfoo@0.121.5
```

```bash
make setup                         # Install Homebrew + Python 3.11 + venv + Python deps
source .venv/bin/activate
cp .env.example .env               # Edit credentials (replace all change_me_* values)
make dev-up PROFILES=monitoring    # Start full stack + monitoring
make upload-data                   # Upload PDFs from data/ to MinIO
make run-pipeline                  # Extract → embed → index documents
make frontend                      # Start React UI at http://localhost:3002
```

---

## Daily Developer Workflow

```bash
source .venv/bin/activate          # Activate Python environment
make dev-up                        # Start core stack (no monitoring)
make dev-up PROFILES=monitoring    # Start with monitoring tools
make dev-up PROFILES=llm           # Start with Ollama (if not running natively)
make dev-down                      # Stop all services
make dev-logs                      # Tail API + worker logs
make dev-ps                        # Show container status
```

---

## Services

| Service        | URL                        | Profile    | Purpose                        |
|----------------|----------------------------|------------|--------------------------------|
| **Frontend**   | http://localhost:3002      | local dev  | React chat UI (Vite dev server)|
| API            | http://localhost:8000/docs | always     | FastAPI — Swagger UI           |
| MinIO Console  | http://localhost:9001      | always     | Object storage browser         |
| Attu           | http://localhost:3001      | always     | Milvus vector store browser    |
| Grafana        | http://localhost:3000      | always     | Metrics + trace dashboards     |
| Prometheus     | http://localhost:9090      | always     | Metrics scraping               |
| Kibana         | http://localhost:5601      | monitoring | Elasticsearch data explorer    |
| pgAdmin        | http://localhost:5050      | monitoring | PostgreSQL web UI              |
| Tempo          | http://localhost:3200      | monitoring | Trace backend (queried by Grafana) |
| Neo4j Browser  | http://localhost:7474      | always     | Persistent knowledge graph store |

### Default Credentials

| Service  | Username         | Password                    |
|----------|------------------|-----------------------------|
| MinIO    | admin            | (set in `.env`)             |
| pgAdmin  | admin@admin.com  | (set in `.env` or "admin")  |
| Grafana  | admin            | (set in `.env`)             |
| Neo4j    | neo4j            | (set in `.env`)             |

### pgAdmin — Connect to Postgres
1. Open http://localhost:5050
2. Right-click **Servers** → **Register → Server**
3. **General**: Name = `Enterprise AI`
4. **Connection**: Host = `postgres`, Port = `5432`, DB = `enterprise_ai`, User = `aiuser`, Password = (your `POSTGRES_PASSWORD`)

### Attu — Connect to Milvus
1. Open http://localhost:3001
2. Enter `milvus:19530` as the Milvus address
3. Click **Connect** — collections available: `document_chunks` (384-dim), `meeting_transcript_chunks` (1024-dim)

### Kibana — Browse Elasticsearch
1. Open http://localhost:5601
2. Go to **Stack Management → Data Views → Create data view**
3. Index patterns available: `document_chunks`, `meeting_chunks`
4. Go to **Analytics → Discover** to browse documents

---

## Data Management

```bash
make upload-data                   # Upload files from data/ to MinIO bucket
make run-pipeline                  # Run document ingestion pipeline (incremental)
make run-pipeline CLEAN=true       # Wipe indexes and re-ingest from scratch
```

Run the pipeline against a specific MinIO folder/prefix, or limit a batch for quick tests:

```bash
python scripts/run_pipeline.py --prefix evaluation_Ar/contract
python scripts/run_pipeline.py --folder evaluation_En/policy
python scripts/run_pipeline.py --prefix evaluation_Ar/contract --limit 5
```

`--folder` is an alias for `--prefix`. MinIO/S3 folders are object-key prefixes, not real directories.

Supported document inputs: `.pdf`, `.xlsx`, `.txt`.

---

## Synthetic Evaluation Data

Generate curated synthetic text documents with Qwen through Ollama and register them in Postgres:

```bash
python scripts/generate_synthetic_evaluation_docs.py                 # default: English
python scripts/generate_synthetic_evaluation_docs.py --languages ar  # Arabic only
python scripts/generate_synthetic_evaluation_docs.py --languages en ar
```

Defaults:
- 80 documents per language (`4` document types × `4` sensitivity levels × `5` docs)
- MinIO prefixes: `evaluation_En/` and `evaluation_Ar/`
- Metadata table: `sample_docs_for_evaluation`
- Raw documents are UTF-8 `.txt` files

Useful options:

```bash
python scripts/generate_synthetic_evaluation_docs.py --dry-run --seed 42
python scripts/generate_synthetic_evaluation_docs.py --model qwen2.5:7b --languages en ar
```

The Ollama model is unloaded at the end of the script to free GPU memory.

---

## Classification Evaluation

Create the evaluation tables/views:

```bash
make db-migrate
```

Run the existing document classifier against synthetic evaluation documents:

```bash
python scripts/run_classification_evaluation.py --model qwen2.5:3b --languages ar --limit 10
```

Run another model for comparison:

```bash
python scripts/run_classification_evaluation.py --model llama3.1:8b --languages ar --limit 10
```

Results are stored in:
- `classification_eval_runs`
- `classification_eval_results`
- `classification_eval_run_summary` view
- `classification_eval_language_summary` view

Notes:
- One result row is stored per document per model per run.
- Actual labels from `sample_docs_for_evaluation` are stored beside predictions.
- Per-document failures are recorded in result rows and do not stop the full run.
- Ollama unloads the model at the end unless `--no-unload` is passed.

---

## Meeting Intelligence

Upload a meeting recording and let the pipeline process it asynchronously:

```bash
# Via curl
curl -X POST http://localhost:8000/api/meetings/upload \
  -F "file=@recording.mp4" \
  -F "title=Sprint Review" \
  -F "platform=zoom" \
  -F "language=en"

# Check status
curl http://localhost:8000/api/meetings/{meeting_id}

# Get transcript, summary, action items
curl http://localhost:8000/api/meetings/{meeting_id}/transcript
curl http://localhost:8000/api/meetings/{meeting_id}/summary
curl http://localhost:8000/api/meetings/{meeting_id}/action-items
```

Supported formats: MP4, MKV, MOV, MP3, WAV, M4A, WEBM

Pipeline stages: audio extraction → transcription (Whisper) → speaker diarization (pyannote) → merge → chunking → Milvus embeddings → Elasticsearch indexing → LLM summary + action items

---

## Document Pipeline Flow

```
data/ or MinIO evaluation prefixes (.pdf, .xlsx, .txt)
  → MinIO (enterprise-ai-docs bucket)
  → PDF / Excel / text extraction
  → OCR on embedded images (tesseract ara+eng)
  → Embeddings (paraphrase-multilingual-MiniLM-L12-v2, 384-dim)
  → Milvus  — vector embeddings for semantic search
  → Elasticsearch — keywords + BM25 full-text search
  → Postgres — document registry, pipeline run status, audit events
```

---

## RAG

```bash
make query Q="your question"       # Ask a question via the RAG pipeline
make query                         # Interactive query session
```

---

## Living Documentation Pipeline

```bash
make collect-all                   # Run all data collectors
make assemble                      # Merge outputs → docs_data/platform_docs.md
make pptx                          # Generate output/platform_overview.pptx
make docx                          # Generate output/platform_docs.docx
make docs                          # Full pipeline: collect → assemble → docx
make all-docs                      # Full pipeline: collect → assemble → pptx + docx
```

Individual collectors:
```bash
make collect-schema        # Introspect Postgres schema
make collect-services      # Collect service metadata
make collect-api           # Fetch OpenAPI endpoints from running API
make collect-models        # List Ollama models
make collect-health        # Snapshot document/vector/index counts
```

---

## Knowledge Graph

The knowledge graph builder writes HTML and JSON outputs by default, and can also persist the graph to Neo4j when the Neo4j service is running.

```bash
docker compose --env-file .env up -d neo4j
python scripts/knowledge_graph_builder.py data/ --recursive --export-neo4j
python scripts/knowledge_graph_builder.py --from-minio --prefix evaluation_En --limit 5 --export-neo4j
```

Neo4j connection defaults:
- Browser: http://localhost:7474
- Bolt URI: `bolt://localhost:7687`
- User: `neo4j`
- Password: `NEO4J_PASSWORD` from `.env`

Use `--neo4j-clear` to replace the existing `Entity` graph before exporting.

---

## RBAC

Access control is managed in Postgres. Users can access documents directly or via group membership.

| Table                    | Purpose                                      |
|--------------------------|----------------------------------------------|
| `users`                  | Platform users                               |
| `groups`                 | Department groups                            |
| `user_group_memberships` | User → group assignments                     |
| `documents`              | Document registry (linked to MinIO)          |
| `collections`            | Logical grouping of documents                |
| `document_access`        | Direct user/group → document grants          |
| `collection_access`      | User/group → collection grants               |
| `user_effective_doc_ids` | Materialized view — fast access check        |
| `document_pipeline_runs` | Pipeline execution status per document       |
| `document_events`        | Immutable audit trail                        |

**Check access in code:**
```python
from src.data.repositories.document_repository import user_can_access
if not user_can_access(db, user_id=user.user_id, doc_id=doc.doc_id):
    raise HTTPException(403)
```

---

## Meeting Intelligence Database Tables

| Table                  | Purpose                                    |
|------------------------|--------------------------------------------|
| `meetings`             | Meeting registry + processing status       |
| `meeting_participants` | Participant roster per meeting             |
| `transcripts`          | Full transcript text + metadata            |
| `transcript_segments`  | Per-segment speaker + timing data          |
| `meeting_summaries`    | AI-generated summaries (brief/detailed)    |
| `action_items`         | Extracted action items with assignee/due   |

---

## React Frontend

The React frontend lives in [frontend/](frontend/) — built with Vite + TypeScript + Tailwind CSS.

### Local development (recommended)
```bash
make frontend-install    # first time only — installs npm deps
make frontend            # starts Vite dev server at http://localhost:3002
```
The Vite dev server proxies `/api/*` to `http://localhost:8000`, so the FastAPI backend must be running.

### Docker (production build)
The frontend Docker service (`enterprise_ai_frontend`) requires the `frontend` profile:
```bash
docker compose --profile frontend up -d frontend
```
In production mode the React app is compiled to static assets and served by nginx on port 3010.

After frontend code changes:
```bash
docker compose up -d --build frontend
```

After API route changes:
```bash
docker compose restart api
```

### Features
- Streaming responses via SSE (`POST /api/query/stream`)
- Arabic RTL auto-detection (>30% Arabic Unicode characters → RTL layout)
- Source citation cards with document name, page number, and relevance score
- Document browser sidebar listing indexed documents
- Top-K slider to control number of retrieved context chunks
- E-Library dashboard reads current classifications from the `documents` table
- Model Performance page reads classification evaluation data from `/api/evals/classification/*`
- Model Performance shows latest run per model, run timestamp, metric cards, confusion matrices, insights, and model comparison

---

## Build Targets

```bash
make build                         # Build Docker images (cached)
make build-no-cache                # Full clean rebuild
make clean-images                  # Remove api + worker images
make prune                         # Remove stopped containers + dangling images
```

---

## Troubleshooting

**Port already in use** — stop all services first:
```bash
make dev-down
```

**Monitoring services still running after `make dev-down`** — the Makefile passes `--profile monitoring` on all teardown targets, so this should not happen. If it does:
```bash
docker compose --profile monitoring down
```

**Milvus shows no data in Attu** — collection must be loaded first:
```bash
# In Attu UI: select collection → Load button (top right)
```

**Pipeline fails to connect to Postgres** — ensure dev stack is up with ports exposed:
```bash
make dev-up  # docker-compose.dev.yaml exposes port 5432
```

**Meeting processing stuck at "processing"** — check worker logs:
```bash
make dev-logs
# or: docker logs enterprise_ai_worker
```

**Wrong Python version in venv** — setup script auto-detects and recreates:
```bash
make setup   # will recreate .venv if Python version is wrong
```

**Frontend won't start — missing node_modules**:
```bash
make frontend-install
```

**Promptfoo fails with Node/runtime errors** — install Node.js 22 or later and Promptfoo manually:
```bash
node --version
npm install -g promptfoo@0.121.5
```

**Frontend API requests fail (CORS / 502)** — ensure the API is running:
```bash
make dev-up             # start the backend first
make frontend           # then start the frontend
```

**`GET /api/evals/classification/models` returns 404** — the running API has not loaded the latest routes:
```bash
docker compose restart api
# if still 404:
docker compose up -d --build api
```

**Model Performance shows "Failed to fetch classification models"** — check API route, DB migration, and data:
```bash
curl http://localhost:8000/api/evals/classification/models
make db-migrate
python scripts/run_classification_evaluation.py --model qwen2.5:3b --languages ar --limit 10
```

**Model Performance model list is empty** — run at least one classification evaluation:
```bash
python scripts/run_classification_evaluation.py --model qwen2.5:3b --limit 10
```

**E-Library classifications look stale** — the dashboard reads current rows from `documents`, not directly from the latest pipeline run table. Re-run the document pipeline for the relevant MinIO prefix to update `documents`:
```bash
python scripts/run_pipeline.py --prefix evaluation_Ar/contract --limit 5
```
