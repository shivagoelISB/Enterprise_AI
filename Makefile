# ============================================================
# Enterprise AI Platform — Makefile
# ============================================================

COMPOSE      := docker compose
COMPOSE_DEV  := $(COMPOSE) -f docker-compose.yaml -f docker-compose.dev.yaml --env-file .env
COMPOSE_GPU  := $(COMPOSE) -f docker-compose.yaml -f docker-compose.nvidia_gpu.yaml --env-file .env
PROFILES     ?=
# Always include every profile on teardown so no containers are left orphaned.
ALL_PROFILES := --profile monitoring --profile llm --profile frontend
comma        := ,

# Build profile flags if PROFILES is set (e.g. make dev-up PROFILES=llm,monitoring)
ifdef PROFILES
  PROFILE_FLAGS := $(foreach p,$(subst $(comma), ,$(PROFILES)),--profile $(p))
else
  PROFILE_FLAGS :=
endif

.PHONY: help setup dev-up dev-up-eval dev-up-all dev-down dev-restart dev-logs dev-ps dev-shell-api dev-shell-worker \
        full-up full-up-gpu full-down full-restart full-restart-gpu full-logs full-ps \
        build build-no-cache dev-rebuild dev-rebuild-clean dev-reset dev-check clean-images prune \
        run-all upload-data run-pipeline query frontend frontend-install \
        db-migrate \
        eval eval-view \
        collect-schema collect-services collect-api collect-models collect-health collect-all \
        run-ingestion-workflow assemble pptx docx docs all-docs

help:
	@echo ""
	@echo "  Enterprise AI Platform"
	@echo ""
	@echo "  First-time setup:"
	@echo "    make setup                   Install Homebrew + Python 3.11, create venv, install deps"
	@echo ""
	@echo "  Developer (laptop) targets:"
	@echo "    make dev-up                          Core stack (Search + E-Library)"
	@echo "                                         api, worker, postgres, redis,"
	@echo "                                         milvus, elasticsearch, minio"
	@echo "    make dev-up PROFILES=llm             + Ollama LLM server"
	@echo "    make dev-up PROFILES=monitoring      + Observability stack"
	@echo "    make dev-up PROFILES=frontend        + React frontend"
	@echo "    make dev-up-all                      Everything available on laptop"
	@echo "    make dev-down                        Stop dev stack"
	@echo "    make dev-restart                     Restart dev stack"
	@echo "    make dev-reset                       Teardown + rebuild + start"
	@echo "    make dev-rebuild                     Rebuild api + worker (dev)"
	@echo "    make dev-rebuild-clean               Clean rebuild api + worker (no cache)"
	@echo "    make dev-logs                        Tail API + worker logs"
	@echo "    make dev-ps                          Show container status"
	@echo "    make dev-check                       Verify worker env vars"
	@echo "    make dev-shell-api                   Shell into API container"
	@echo "    make dev-shell-worker                Shell into worker container"
	@echo ""
	@echo "  NOTE: Meeting Intelligence does not run on dev laptops."
	@echo "        Use production compose on your Ubuntu MLOps box:"
	@echo "        docker compose up -d"
	@echo "    make dev-up                          Core stack (Search + E-Library)"
	@echo "                                         api, worker, postgres, redis,"
	@echo "                                         milvus, elasticsearch, minio"
	@echo "    make dev-up PROFILES=llm             + Ollama LLM server"
	@echo "    make dev-up PROFILES=monitoring      + Observability stack"
	@echo "    make dev-up PROFILES=frontend        + React frontend"
	@echo "    make dev-up-all                      Everything available on laptop"
	@echo "    make dev-down                        Stop dev stack"
	@echo "    make dev-restart                     Restart dev stack"
	@echo "    make dev-reset                       Teardown + rebuild + start"
	@echo "    make dev-rebuild                     Rebuild api + worker (dev)"
	@echo "    make dev-rebuild-clean               Clean rebuild api + worker (no cache)"
	@echo "    make dev-logs                        Tail API + worker logs"
	@echo "    make dev-ps                          Show container status"
	@echo "    make dev-check                       Verify worker env vars"
	@echo "    make dev-shell-api                   Shell into API container"
	@echo "    make dev-shell-worker                Shell into worker container"
	@echo ""
	@echo "  NOTE: Meeting Intelligence does not run on dev laptops."
	@echo "        Use production compose on your Ubuntu MLOps box:"
	@echo "        docker compose up -d"
	@echo ""
	@echo "  Production / full-stack targets:"
	@echo "    make full-up                 Start full production stack"
	@echo "    make full-up-gpu             Start full stack with NVIDIA GPU overrides"
	@echo "    make full-down               Stop full stack"
	@echo "    make full-restart            Restart full stack"
	@echo "    make full-restart-gpu        Restart full stack with NVIDIA GPU overrides"
	@echo "    make full-logs               Tail API + worker logs (prod)"
	@echo "    make full-ps                 Show container status (prod)"
	@echo ""
	@echo "  Data management:"
	@echo "    make db-migrate             Apply Postgres DDL updates to an existing DB volume"
	@echo "    make run-all                 Upload data + run pipeline in one step"
	@echo "    make upload-data             Upload files from data/ to MinIO"
	@echo "    make run-pipeline            Run document ingestion pipeline (extract → embed → index)"
	@echo "    make run-pipeline CLEAN=true Wipe indexes then re-ingest"
	@echo ""
	@echo "  RAG:"
	@echo "    make query Q=\"your question\"  Ask a question via the RAG pipeline"
	@echo "    make query                   Start interactive query session"
	@echo "    make frontend-install        Install Node dependencies in frontend/ (run once)"
	@echo "    make frontend                Launch React dev server at http://localhost:3002"
	@echo ""
	@echo "  Evals (promptfoo):"
	@echo "    make eval                    Run promptfoo evals against the live API"
	@echo "    make eval-view               Open promptfoo results UI in browser"
	@echo "    make dev-up-eval             Start dev stack then auto-run evals"
	@echo ""
	@echo "  Living documentation pipeline:"
	@echo "    make collect-services        Collect service metadata (no services needed)"
	@echo "    make collect-schema          Introspect Postgres schema"
	@echo "    make collect-api             Fetch OpenAPI endpoints from running API"
	@echo "    make collect-models          List Ollama models"
	@echo "    make collect-health          Snapshot document/vector/index counts"
	@echo "    make collect-all             Run all five collectors"
	@echo "    make run-ingestion-workflow  Exercise ingestion pipeline end-to-end"
	@echo "    make assemble                Merge collector outputs into platform_docs.md"
	@echo "    make pptx                    Generate output/platform_overview.pptx"
	@echo "    make docx                    Generate output/platform_docs.docx"
	@echo "    make docs                    Full pipeline: collect → assemble → pptx (alias: all-docs)"
	@echo "    make all-docs                Full pipeline: collect → assemble → pptx + docx"
	@echo ""
	@echo "  Build targets:"
	@echo "    make build                           Build all images (production, cached)"
	@echo "    make build-no-cache                  Full clean rebuild (production)"
	@echo "    make dev-rebuild                     Rebuild api + worker images (dev compose)"
	@echo "    make dev-rebuild-clean               Clean rebuild api + worker (dev, no cache)"
	@echo "    make clean-images                    Remove api + worker images"
	@echo "    make prune                           Remove stopped containers + dangling images"
	@echo "    make build                           Build all images (production, cached)"
	@echo "    make build-no-cache                  Full clean rebuild (production)"
	@echo "    make dev-rebuild                     Rebuild api + worker images (dev compose)"
	@echo "    make dev-rebuild-clean               Clean rebuild api + worker (dev, no cache)"
	@echo "    make clean-images                    Remove api + worker images"
	@echo "    make prune                           Remove stopped containers + dangling images"
	@echo ""

# ------ First-time setup ---------------------------------------------

setup:
	@bash scripts/setup.sh

# ------ Developer stack -----------------------------------------------

dev-up:
	$(COMPOSE_DEV) $(PROFILE_FLAGS) up -d
	@bash scripts/dev-healthcheck.sh

dev-up-eval: dev-up
	@echo "Waiting for API to be healthy..."
	@sleep 10
	@echo "Running promptfoo evals..."
	cd evals && npx promptfoo@latest eval

dev-down:
	$(COMPOSE_DEV) $(ALL_PROFILES) down

dev-restart:
	$(COMPOSE_DEV) $(ALL_PROFILES) down && $(COMPOSE_DEV) up -d

dev-logs:
	$(COMPOSE_DEV) logs -f api worker

dev-ps:
	$(COMPOSE_DEV) ps

dev-shell-api:
	docker exec -it enterprise_ai_api bash

dev-shell-worker:
	docker exec -it enterprise_ai_worker bash

dev-up-all:
	$(COMPOSE_DEV) --profile llm --profile monitoring --profile frontend up -d

# ------ Full / production stack ---------------------------------------

full-up:
	$(COMPOSE) up -d

full-up-gpu:
	$(COMPOSE_GPU) up -d

full-down:
	$(COMPOSE) $(ALL_PROFILES) down

full-restart:
	$(COMPOSE) $(ALL_PROFILES) down && $(COMPOSE) up -d

full-restart-gpu:
	$(COMPOSE_GPU) $(ALL_PROFILES) down && $(COMPOSE_GPU) up -d

full-logs:
	$(COMPOSE) logs -f api worker

full-ps:
	$(COMPOSE) ps

# ------ Build ---------------------------------------------------------

build:
	$(COMPOSE) build

build-no-cache:
	$(COMPOSE) build --no-cache

# ── Dev builds (use dev compose files + .env) ──────────────
dev-rebuild:
	$(COMPOSE_DEV) build api worker

dev-rebuild-clean:
	$(COMPOSE_DEV) build --no-cache api worker

dev-reset: dev-down dev-rebuild
	$(COMPOSE_DEV) up -d
	@bash scripts/dev-healthcheck.sh

dev-check:
	@echo "=== Running containers ==="
	@$(COMPOSE_DEV) ps
	@echo ""
	@echo "=== Worker env ==="
	@docker exec enterprise_ai_worker env \
	  | grep -E "WHISPER|PYANNOTE|MEETING|APP_ENV|MODELS_DIR" | sort

clean-images:
	docker rmi enterprise-ai/api:latest enterprise-ai/worker:latest 2>/dev/null || true

prune:
	docker container prune -f
	docker image prune -f

# ------ Data management ----------------------------------------------

db-migrate:
	@echo "Applying Postgres schema migrations..."
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/04_tracking_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/05_meeting_intelligence_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/06_elibrary_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/07_compliance_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/08_classification_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/09_llm_usage_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/10_sample_docs_noise_metadata.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/11_sample_meetings_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/12_meeting_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/13_meeting_eval_summary_views.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/14_promptfoo_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/15_synthetic_speaker_identity_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/16_asset_lineage_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/17_chunking_eval_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/18_auth_ddl.sql
	docker exec -i enterprise_ai_postgres psql -U aiuser -d enterprise_ai < infra/docker/postgres/19_speaker_users.sql
	@echo "Migrations complete."

run-all: upload-data run-pipeline

upload-data:
	@echo "Uploading data files to MinIO..."
	python scripts/minio_upload.py data/ --recursive --bucket enterprise-ai-docs

run-pipeline:
	@echo "Running document ingestion pipeline..."
	set -a && source .env && set +a && python scripts/run_pipeline.py $(if $(CLEAN),--clean,)

Q ?=
query:
	@echo "Starting RAG query..."
	python scripts/query.py $(if $(Q),--question "$(Q)",--interactive)

# ------ Evals -----------------------------------------------

eval:
	@echo "Running promptfoo summarization evals..."
	mkdir -p evals/results/promptfoo
	cd evals && npx promptfoo@0.121.5 eval --config promptfoo/summarization.yaml --output results/promptfoo/output.json

eval-view:
	@echo "Opening promptfoo results UI..."
	cd evals && npx promptfoo@0.121.5 view

# ------ Frontend --------------------------------------------

frontend-install:
	@echo "Installing Node dependencies in frontend/..."
	cd frontend && npm install

frontend:
	@echo "Starting React dev server at http://localhost:3002 ..."
	cd frontend && npm run dev

# ------ Living Documentation Pipeline ----------------------------

collect-schema:
	python scripts/collectors/collect_schema.py

collect-services:
	python scripts/collectors/collect_services.py

collect-api:
	python scripts/collectors/collect_api.py

collect-models:
	python scripts/collectors/collect_models.py

collect-health:
	python scripts/collectors/collect_health.py

collect-all: collect-schema collect-services collect-api collect-models collect-health

run-ingestion-workflow:
	python scripts/collectors/runners/runner_ingestion.py

assemble:
	python scripts/assemble.py

pptx:
	python scripts/render_pptx.py

docx:
	python scripts/render_docx.py

docs: collect-all run-ingestion-workflow assemble docx
	@echo "Documentation pipeline complete. Output: output/platform_overview.docx"

all-docs: collect-all run-ingestion-workflow assemble pptx docx
	@echo "Documentation pipeline complete."
	@echo "  Presentation: output/platform_overview.pptx"
	@echo "  Document:     output/platform_docs.docx"
