# Schema Skill

## Purpose
- Help future coding agents inspect, document, and safely reason about the repository's data schema.
- Cover PostgreSQL tables/views, SQLAlchemy models, Milvus collections, Elasticsearch indexes, MinIO object references, and export/import artifacts.
- Agents must not invent features or rewrite architecture unless explicitly asked.

## When to use this skill
- Creating schema documentation, data dictionaries, ER diagrams, migration notes, or traceability docs.
- Checking whether a route/service uses a table or field.
- Updating docs after schema or model changes.
- Comparing ORM models to SQL DDL.
- Investigating data lineage across documents, meetings, LLM calls, evaluations, and metrics.

## Inputs required
- Target output path and requested schema scope.
- Whether the user wants implemented schema only or also known gaps.
- Any specific table, route, service, or data flow to inspect.

## Step-by-step workflow
1. Start from the database DDL files under `infra/docker/postgres/`.
2. Cross-check SQLAlchemy models in `src/data/relational/models.py`.
3. Inspect repository helpers:
   - `src/data/repositories/document_repository.py`
   - `src/data/repositories/meeting_repository.py`
4. Inspect route/service usage for the tables under discussion.
5. Inspect non-PostgreSQL schema:
   - Milvus adapters in `src/data/vector_store/`
   - Elasticsearch adapters in `src/data/search/`
   - MinIO key usage in pipeline/meeting routes.
6. For evaluation/metrics schema, inspect:
   - `src/api/routes/evals.py`
   - `src/api/routes/metrics.py`
   - `src/services/evaluation/`
7. Identify implemented joins, foreign keys, denormalized fields, and weak links with no database constraint.
8. Write schema docs with exact table/column/index names and current usage.
9. Add "Current gaps" when tables exist but are not fully used by route code.

## Files/folders to inspect
| Area | Paths |
|---|---|
| PostgreSQL DDL | `infra/docker/postgres/01_init.sql` through `infra/docker/postgres/19_speaker_users.sql` |
| ORM | `src/data/relational/models.py`, `src/data/relational/database.py` |
| Repositories | `src/data/repositories/document_repository.py`, `src/data/repositories/meeting_repository.py` |
| Vector schema | `src/data/vector_store/milvus_adapter.py`, `src/data/vector_store/meeting_milvus_adapter.py` |
| Search schema | `src/data/search/elasticsearch_adapter.py`, `src/data/search/meeting_elasticsearch_adapter.py` |
| Pipelines | `src/services/pipeline/document_pipeline.py`, `src/workers/meeting_pipeline.py` |
| LLM/metrics | `src/observability/llm_usage.py`, `src/api/routes/metrics.py` |
| Export/import | `export_tool/`, `import_tool/`, `export_tool/exports/manifest.json` |

## Commands to run, if safe
```bash
rg -n "CREATE TABLE|CREATE OR REPLACE VIEW|CREATE INDEX|ALTER TABLE|INSERT INTO" infra/docker/postgres
rg -n "__tablename__|mapped_column|ForeignKey|CheckConstraint|UniqueConstraint|Index" src/data/relational/models.py
rg -n "Collection\\(|FieldSchema|INDEX_NAME|_INDEX_MAPPING|CREATE TABLE" src/data src infra/docker/postgres
rg -n "document_events|document_pipeline_runs|llm_call_events|asset_lineage|meeting_eval|classification_eval|promptfoo_eval|chunking_eval" src infra/docker/postgres
git status --short
```

## Validation checklist
- Table names, column names, views, indexes, and constraints match the actual DDL.
- ORM documentation notes differences or incomplete coverage if found.
- Milvus dimensions and collection names match adapter constants.
- Elasticsearch fields and analyzers match adapter mappings.
- Document and meeting lineage identifiers are explicit (`doc_id`, `minio_key`, `meeting_id`, `chunk_id`).
- Evaluation tables and dashboard views are identified separately from operational tables.
- Current gaps are documented without proposing unrequested redesign.

## Things not to do
- Do not create or alter database migrations unless explicitly asked.
- Do not run destructive database commands.
- Do not infer foreign keys where only text references exist.
- Do not assume exported parquet/ndjson data is live database state.
- Do not include secrets from `.env` or database dumps.
- Do not claim row-level security exists unless implemented.

## Expected output format
- Markdown with tables for schemas and data flows.
- Include Mermaid ER diagrams when useful.
- Include "Operational tables", "Evaluation tables", "Indexes/search stores", and "Known gaps" where relevant.
- Reference exact files that define each schema.
