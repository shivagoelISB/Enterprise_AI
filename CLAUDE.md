# Enterprise AI Platform — Project Guide

## Overview
This project implements an on-premise Enterprise AI Platform with multimodal input processing, agentic orchestration, RAG pipelines, a Meeting Intelligence module, and enterprise-grade observability. No external API calls at runtime — all models and services run inside an isolated Docker network.

Architecture reference: [Project_Files/High Level design Diagram.png](Project_Files/High%20Level%20design%20Diagram.png)

---

## Architecture Layers

### 1. Client & Consumer Layer
- Multiple user roles and API consumer types connect to the platform
- Interfaces include end users, developers, and enterprise application clients
- Supports REST/API-based access patterns and a React chat UI

### 2. Multimodal Input Processing
- Documents: PDF, DOCX, XLSX ingestion with OCR (Arabic + English)
- Audio/Video: MP4/MKV/MOV/MP3/WAV/WEBM recordings for Meeting Intelligence
- Pipeline includes ingestion, format conversion, and preprocessing stages

### 3. Core AI Orchestration Layer
- Central hub for routing requests to AI agents and services
- Agent management: creation, lifecycle, and task coordination
- Supports multi-agent workflows and chaining
- Includes prompt management and context handling

### 4. AI Services & Tools
- RAG pipeline: hybrid semantic + keyword search (Milvus + Elasticsearch)
- Meeting Intelligence: 8-stage pipeline (audio extraction → transcription → diarization → merge → chunking → vector indexing → text indexing → LLM analysis)
- LLM integration via on-premise Ollama (Qwen2.5, Llama3.1, etc.)
- Embeddings: `paraphrase-multilingual-MiniLM-L12-v2` (384-dim, documents) and `BAAI/bge-large-en-v1.5` (1024-dim, meetings)

### 5. Data & Storage Layer
- **Milvus**: vector store — two collections: `document_chunks` (384-dim) and `meeting_transcript_chunks` (1024-dim)
- **Elasticsearch**: keyword/BM25 search — two indexes: `document_chunks` and `meeting_chunks`
- **PostgreSQL**: relational store — RBAC, document registry, meeting intelligence tables
- **MinIO**: object storage — two buckets: `enterprise-ai-docs` (documents) and `enterprise-ai-meetings` (recordings)
- **Redis**: cache + Celery broker

### 6. Observability & Governance
- Structured JSON logging (structlog) shipped to Elasticsearch via Filebeat
- Distributed tracing via OpenTelemetry → Tempo → Grafana
- Prometheus metrics exposed at `/metrics`; Grafana dashboards provisioned automatically
- RBAC enforced at query time via `user_effective_doc_ids` materialized view

---

## Key Design Principles
- **Modularity**: Each layer is independently deployable and replaceable
- **Multimodality**: First-class support for text, audio, image, and video inputs
- **Agentic**: Supports autonomous multi-step agent workflows
- **Enterprise-grade**: Security, observability, and governance built in
- **Provider-agnostic**: AI model layer abstracts underlying LLM providers
- **Air-gapped ready**: All models can be pre-downloaded; no runtime internet access required

---

## Module Development Environment Requirements

| Module                  | Dev Laptop | Notes                                    |
|-------------------------|------------|------------------------------------------|
| AI Search Intelligence  | ✅ Yes     | Core stack only — `make dev-up`          |
| AI E-Library            | ✅ Yes     | Core stack only — `make dev-up`          |
| Meeting Intelligence    | ❌ No      | Requires dedicated machine or cloud GPU  |

### Meeting Intelligence Development
Meeting Intelligence requires ~4GB RAM for ML models (Whisper + pyannote + BGE-large embeddings) plus Ollama for LLM summarization. This exceeds what a typical 16GB developer laptop can run alongside the core stack.

**Where to develop and test Meeting Intelligence:**
- Ubuntu MLOps box: `docker compose up -d` (production compose, everything starts)
- Colab A100: use the validation notebook at `notebooks/meeting_intelligence_pipeline.ipynb`
- Nebula HPC (production): deploys automatically via production compose

**Schema is always present everywhere:**
Meeting Intelligence PostgreSQL tables (`meetings`, `transcripts`, `transcript_segments`, `meeting_summaries`, `action_items`) exist on all environments including dev laptops. Alembic migrations always run the full schema. Tables are simply empty on dev. Same applies to the Milvus `meeting_transcript_chunks` collection and ES `meeting_chunks` index — both are auto-created on first use by their respective adapters.

---

## Project Structure
```
Enterprise_AI/
├── CLAUDE.md                        # This file
├── Dockerfile                       # Multi-stage Python 3.11 image (dev + prod)
├── docker-compose.yaml              # Full on-premise stack
├── docker-compose.dev.yaml          # Developer laptop override (slim, memory-capped)
├── requirements.txt                 # Full Python deps (includes PyTorch, ML libs)
├── requirements.dev.txt             # Slim deps for dev image (no PyTorch/CV)
├── .env.example                     # Environment variable template (dev/prod guidance inline)
├── .gitignore
├── Project_Files/                   # Architecture diagrams and design docs
├── src/
│   ├── api/
│   │   ├── main.py                  # FastAPI entrypoint — registers all routers
│   │   ├── routes/
│   │   │   ├── query.py             # POST /api/query, GET /api/query/stream
│   │   │   ├── documents.py         # Document management endpoints
│   │   │   ├── pipeline.py          # Pipeline trigger endpoints
│   │   │   └── meetings.py          # Meeting Intelligence endpoints (upload/list/detail)
│   │   ├── middleware/              # Auth, logging, rate-limit middleware
│   │   └── schemas/                 # Pydantic request/response models
│   ├── agents/
│   │   ├── orchestrator/            # Multi-agent routing and lifecycle
│   │   ├── tools/                   # Registered agent tools
│   │   └── memory/                  # Agent context/memory management
│   ├── multimodal/
│   │   ├── audio/
│   │   │   └── extractor.py         # FFmpeg WAV extraction from MinIO recordings
│   │   ├── video/                   # Frame extraction (OpenCV)
│   │   ├── documents/               # PDF/DOCX/XLSX ingestion + OCR
│   │   └── images/                  # Image processing (Pillow, OCR)
│   ├── services/
│   │   ├── llm/                     # LLM abstraction (Ollama adapter)
│   │   ├── rag/                     # RAG pipeline (hybrid search + rerank)
│   │   ├── embeddings/              # Embedding model interface
│   │   ├── moderation/              # Content safety filtering
│   │   ├── meeting_intelligence/
│   │   │   ├── transcriber.py       # faster-whisper transcription (Stage 2)
│   │   │   ├── diarizer.py          # pyannote speaker diarization (Stage 3)
│   │   │   ├── merger.py            # Transcript + speaker label merge (Stage 4)
│   │   │   ├── chunker.py           # Sliding-window chunking (Stage 5)
│   │   │   └── analyser.py          # LLM summary + action item extraction (Stage 8)
│   │   └── tasks.py                 # Celery app entry point
│   ├── workers/
│   │   └── meeting_pipeline.py      # Celery task — Meeting Intelligence Stages 1–8
│   ├── data/
│   │   ├── vector_store/
│   │   │   ├── milvus_adapter.py           # document_chunks collection (384-dim)
│   │   │   └── meeting_milvus_adapter.py   # meeting_transcript_chunks (1024-dim)
│   │   ├── search/
│   │   │   ├── elasticsearch_adapter.py       # document_chunks index
│   │   │   └── meeting_elasticsearch_adapter.py  # meeting_chunks index
│   │   ├── relational/              # SQLAlchemy models + Alembic migrations
│   │   ├── cache/                   # Redis cache adapter
│   │   └── repositories/
│   │       ├── document_repository.py
│   │       └── meeting_repository.py
│   └── observability/
│       ├── logging/                 # structlog configuration
│       ├── tracing/                 # OpenTelemetry tracing setup
│       └── metrics/                 # Prometheus metrics
├── infra/
│   └── docker/
│       ├── postgres/                # DB init scripts (schema DDL, extensions)
│       ├── otel/config.yaml         # OTel collector pipeline config
│       ├── prometheus/prometheus.yml
│       ├── grafana/provisioning/    # Dashboard + datasource provisioning
│       ├── filebeat/                # Filebeat log shipping config
│       └── tempo/                   # Grafana Tempo trace backend config
├── scripts/
│   ├── collectors/                  # Living-documentation data collectors
│   │   └── runners/                 # Pipeline exercise runners
│   ├── assemble.py                  # Merges collector output → platform_docs.md
│   ├── render_pptx.py               # Generates output/platform_overview.pptx
│   └── render_docx.py               # Generates output/platform_docs.docx
├── templates/                       # Jinja2 templates for documentation rendering
└── tests/
    ├── unit/
    ├── integration/
    └── e2e/
```

---

## Container Services

| Service         | Port(s)       | Profile      | Purpose                                  |
|-----------------|---------------|--------------|------------------------------------------|
| api             | 8000          | always       | FastAPI application                      |
| worker          | —             | always       | Celery async task worker (meetings + docs) |
| postgres        | 5432          | always       | Relational store (RBAC + meeting tables) |
| redis           | 6379          | always       | Cache + Celery broker                    |
| etcd            | 2379          | always       | Milvus metadata store                    |
| milvus          | 19530, 9091   | always       | Vector store — semantic search           |
| elasticsearch   | 9200          | always       | Keyword / full-text search               |
| attu            | 3001          | always       | Milvus admin UI                          |
| minio           | 9000, 9001    | always       | Object storage (documents + recordings)  |
| ollama          | 11434         | always       | On-premise LLM inference (GPU-enabled)   |
| otel-collector  | 4317, 4318    | always       | Telemetry collection                     |
| prometheus      | 9090          | always       | Metrics scraping                         |
| grafana         | 3000          | always       | Dashboards (metrics + traces)            |
| pgadmin         | 5050          | monitoring   | PostgreSQL web UI                        |
| kibana          | 5601          | monitoring   | Elasticsearch data explorer              |
| filebeat        | —             | monitoring   | Log shipping (Docker → Elasticsearch)    |
| tempo           | 3200          | monitoring   | Distributed trace backend                |
| frontend        | 3010          | frontend     | React + nginx (production build)         |

---

## Running Locally

```bash
# 1. Create virtual environment
python3.11 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env   # then fill in change_me_* values

# 4. Start full stack
docker compose up --build -d

# 5. Pull an LLM model
docker exec enterprise_ai_ollama ollama pull qwen2.5:3b

# 6. API docs at http://localhost:8000/docs
```

---

## Development Notes
- Architecture diagram should be consulted before designing any new component
- All new services must integrate with the observability layer (logging, metrics, tracing)
- Agent tools must be registered through the central tool registry
- Data access must go through the defined storage adapter interfaces
- The worker container runs both document pipeline tasks and meeting intelligence tasks
- Two separate Milvus collections and Elasticsearch indexes exist — do not mix document and meeting data
- pyannote models can be served from a local directory (set `PYANNOTE_MODEL=/models/...`); no runtime HuggingFace access needed
- Meeting Intelligence env vars have dev overrides (see `.env.example` comments) for lighter models on laptops

---

## References
- [High Level Design Diagram](Project_Files/High%20Level%20design%20Diagram.png)
