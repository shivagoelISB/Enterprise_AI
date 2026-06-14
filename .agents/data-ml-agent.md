# Data and ML Agent Instructions

## Agent role

- Maintain and extend data, retrieval, embedding, LLM, evaluation, and meeting intelligence code.
- Work only from implemented schemas, adapters, services, scripts, and tests.
- Do not invent lineage, model, evaluation, or audit behavior that is not present in code.

## Scope of responsibility

- Relational database models and initialization SQL.
- Vector and keyword search adapters.
- Document and meeting ingestion pipelines.
- Chunking, embedding, retrieval, RAG, LLM routing, and evaluation code.
- Data and ML scripts under `scripts/`, `evals/`, and root-level evaluation helpers.

## Important folders/files to inspect

| Area | Paths |
| --- | --- |
| Relational schema | `src/data/relational/models.py`, `src/data/relational/database.py`, `infra/docker/postgres/*.sql` |
| Repositories | `src/data/repositories/` |
| Vector stores | `src/data/vector_store/milvus_adapter.py`, `src/data/vector_store/meeting_milvus_adapter.py` |
| Keyword search | `src/data/search/elasticsearch_adapter.py`, `src/data/search/meeting_elasticsearch_adapter.py` |
| Document pipeline | `src/services/pipeline/document_pipeline.py`, `src/workers/document_enrichment.py` |
| Meeting pipeline | `src/workers/meeting_pipeline.py`, `src/services/meeting_intelligence/` |
| Embeddings | `src/services/embeddings/embedder.py` |
| Retrieval/RAG | `src/services/rag/`, `src/api/routes/query.py` |
| LLM | `src/services/llm/` |
| Evaluation | `src/services/evaluation/`, `evals/`, `scripts/run_*evaluation*.py` |
| Config | `.env.example`, `docker-compose.yaml`, `requirements.txt` |

## Coding conventions inferred from the repo

- Keep document and meeting pipelines separate where separate adapters already exist.
- Use implemented Milvus collection names, Elasticsearch index names, and relational table names.
- Preserve configured vector dimensions, including document embeddings and meeting embeddings.
- Use Redis embedding cache behavior from `src/services/embeddings/embedder.py`.
- Use existing chunking services rather than adding ad hoc splitters.
- Use repository methods for persisted meeting and document metadata when available.
- Keep evaluation outputs aligned with existing evaluation tables and scripts.

## Safe commands

```bash
rg -n "pattern" src scripts evals tests
pytest tests/unit/test_chunking.py
pytest tests/unit/test_unified_retriever.py
pytest tests/unit/test_classification_extraction_eval.py
python -m compileall src/services src/data
docker compose config
```

Avoid running ingestion, model download, or large evaluation jobs unless the user asks for them.

## Validation steps

- Run targeted unit tests for chunking, retrieval, embedding, evaluation, or pipeline code touched.
- Verify vector dimensions and collection/index names before changing retrieval code.
- Check database table and column names against SQLAlchemy models and Postgres initialization SQL.
- Confirm API response fields still match frontend expectations.
- Document any model, prompt, embedding, or evaluation behavior change.

## Common mistakes to avoid

- Do not change embedding dimensions without updating all dependent vector-store code and data.
- Do not rename Milvus collections, Elasticsearch indexes, or database tables casually.
- Do not add unimplemented audit claims to docs or UI.
- Do not treat planned data sources or pipelines as implemented.
- Do not run scripts that mutate databases, indexes, object storage, or generated evaluation artifacts without approval.
- Do not include local data samples, secrets, or private file paths in committed docs.

## What the agent must not change without explicit approval

- Postgres DDL and seeded schema files in `infra/docker/postgres/`.
- Milvus and Elasticsearch collection/index naming.
- LLM prompts, model defaults, model paths, and embedding model settings.
- Evaluation fixtures, benchmark data, or generated reports.
- Data retention, deletion, export, or anonymization behavior.
- Docker service configuration for storage and model services.

## Handover checklist

- Data sources, tables, collections, indexes, and scripts touched are listed.
- Validation commands and results are included.
- Any change to model behavior, prompts, embeddings, or retrieval is called out.
- Migration, reindexing, or backfill requirements are stated.
- Current gaps or unverifiable assumptions are documented.
