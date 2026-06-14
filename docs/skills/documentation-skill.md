# Documentation Skill

## Purpose
- Help future coding agents update repository documentation from implemented code, configuration, schemas, scripts, and Docker setup.
- Keep generated docs accurate for technical handover, sponsor review, and maintenance.
- Agents must not invent features or rewrite architecture unless explicitly asked.

## When to use this skill
- Creating or updating files under `docs/`.
- Summarizing implemented backend routes, frontend screens, data stores, pipelines, evaluations, or observability.
- Producing specs, design docs, lineage/audit docs, handover notes, or module reports.
- Reconciling docs with current code after implementation changes.

## Inputs required
- Target documentation path and requested filenames.
- Requested audience and depth, if provided.
- Any required section headings from the user.
- Current repository state from local files only unless the user explicitly asks for external research.

## Step-by-step workflow
1. Read the user request carefully and identify the exact output files.
2. Inspect existing documentation for terminology and current claims:
   - `README.md`
   - `docs/specs/`
   - `docs/designs/`
   - `docs/lat/`
   - existing module reports under `docs/*.md`
3. Inspect implementation before writing:
   - API entrypoint and routes under `src/api/`
   - services under `src/services/`
   - workers under `src/workers/`
   - data models and repositories under `src/data/`
   - frontend pages under `frontend/src/`
   - Docker and environment examples.
4. Note implemented behavior, planned-but-not-implemented behavior, and gaps separately.
5. Create or update only requested documentation files.
6. Prefer concise bullets, tables, and Mermaid diagrams for flow-heavy topics.
7. Validate file paths, route names, table names, service names, and env var names against the repo.
8. Run a quick formatting and status check.

## Files/folders to inspect
| Area | Paths |
|---|---|
| API | `src/api/main.py`, `src/api/routes/`, `src/api/schemas/`, `src/api/middleware/` |
| Backend services | `src/services/`, `src/workers/`, `src/multimodal/` |
| Data | `src/data/relational/models.py`, `src/data/repositories/`, `src/data/search/`, `src/data/vector_store/` |
| SQL schema | `infra/docker/postgres/*.sql` |
| Frontend | `frontend/src/App.tsx`, `frontend/src/pages/`, `frontend/src/api/client.ts`, `frontend/src/types/` |
| Deployment | `Dockerfile`, `docker-compose.yaml`, `docker-compose.dev.yaml`, `docker-compose.nvidia_gpu.yaml`, `.env.example` |
| Evaluation | `evals/`, `src/services/evaluation/`, `scripts/run_*evaluation*.py` |
| Existing docs | `docs/`, `reports/`, `templates/` |

## Commands to run, if safe
```bash
rg --files
find docs -maxdepth 3 -type f
rg -n "APIRouter|include_router|CREATE TABLE|CREATE INDEX|@router|celery_app.task" src infra/docker/postgres
rg -n "TODO|Planned|Not implemented|pass|raise NotImplemented" src frontend docs
rg -n "[^\\x00-\\x7F]" docs/<target-file>.md
git status --short docs
```

## Validation checklist
- Every documented feature maps to an actual file, route, table, command, or service.
- Planned or missing behavior is labeled as a gap or "Planned / Not currently implemented".
- No credentials, secrets, host-specific private values, or `.env` contents are copied.
- Mermaid diagrams are syntactically simple and use real component names.
- Documentation changes are confined to requested output paths.
- File paths and route names are exact.
- The document does not claim production guarantees not implemented in code.

## Things not to do
- Do not invent features, routes, workflows, security controls, dashboards, or automations.
- Do not rewrite architecture or recommend major redesign unless explicitly asked.
- Do not modify application code while performing a documentation-only task.
- Do not treat README claims as authoritative when code contradicts them.
- Do not include secrets from `.env` or local machine-specific values.
- Do not delete or overwrite unrelated docs.

## Expected output format
- Markdown file(s) at the requested path.
- Use clear sections matching the user request.
- Include practical tables and bullets.
- Include Mermaid diagrams only where they clarify flow or architecture.
- End with concise known limitations or risks when inconsistencies are found.
