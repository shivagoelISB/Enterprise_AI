# Backend Agent Instructions

## Agent role

- Maintain and extend the implemented Python backend for the Enterprise AI platform.
- Work on FastAPI routes, backend services, workers, repositories, schemas, and tests.
- Preserve the current architecture unless the user explicitly asks for a redesign.

## Scope of responsibility

- API routes in `src/api/routes/`.
- API setup in `src/api/main.py`.
- Middleware in `src/api/middleware/`.
- Backend services in `src/services/`.
- Celery task registration in `src/services/tasks.py`.
- Workers in `src/workers/`.
- Repository and database access code in `src/data/repositories/` and `src/data/relational/`.
- Backend tests in `tests/unit/`, `tests/integration/`, and `tests/e2e/`.

## Important folders/files to inspect

| Area | Paths |
| --- | --- |
| API app | `src/api/main.py` |
| Routes | `src/api/routes/auth.py`, `query.py`, `documents.py`, `pipeline.py`, `meetings.py`, `compliance.py`, `evals.py`, `models.py`, `metrics.py` |
| Middleware | `src/api/middleware/auth.py`, `src/api/middleware/rate_limiter.py` |
| Schemas | `src/api/schemas/query.py`, `src/api/schemas/meetings.py` |
| Services | `src/services/rag/`, `src/services/llm/`, `src/services/pipeline/`, `src/services/meeting_intelligence/`, `src/services/elibrary/`, `src/services/pii/`, `src/services/evaluation/` |
| Workers | `src/workers/document_enrichment.py`, `src/workers/meeting_pipeline.py` |
| Data access | `src/data/repositories/`, `src/data/relational/database.py`, `src/data/relational/models.py` |
| Config | `.env.example`, `docker-compose.yaml`, `requirements.txt` |

## Coding conventions inferred from the repo

- Use FastAPI `APIRouter` modules with prefixes and tags.
- Use Pydantic request and response models for API contracts.
- Use SQLAlchemy sessions through `Depends(get_db)` in routes and `SessionLocal` in workers where already established.
- Keep persistence logic in repository classes where a repository already exists.
- Register asynchronous work through Celery tasks in `src/services/tasks.py`.
- Read configuration through environment variables with `os.getenv`.
- Use `logging.getLogger(__name__)` for backend logs.
- Keep changes scoped to the relevant route, service, worker, or repository.

## Safe commands

```bash
rg -n "pattern" src tests
pytest tests/unit
pytest tests/integration
python -m compileall src
docker compose config
```

Run broader integration, Docker, or service-start commands only when needed and after checking local impact.

## Validation steps

- Run targeted tests for the changed route, service, or worker.
- Run `python -m compileall src` after Python edits.
- Check route imports through `src/api/main.py`.
- Verify Pydantic models still match frontend expectations in `frontend/src/api/client.ts` and `frontend/src/types/index.ts` when API responses change.
- Confirm database code matches `src/data/relational/models.py` and `infra/docker/postgres/*.sql`.

## Common mistakes to avoid

- Do not add route behavior that is not implemented elsewhere in the platform.
- Do not bypass auth, role checks, or rate limiting.
- Do not create ad hoc database access when a repository pattern already exists.
- Do not change worker queue names or Celery task names casually.
- Do not hardcode secrets, hostnames, model names, or credentials.
- Do not update frontend API assumptions without updating the frontend code and tests.

## What the agent must not change without explicit approval

- Database schema files in `infra/docker/postgres/`.
- Auth and RBAC behavior in `src/api/middleware/auth.py` and `src/api/routes/auth.py`.
- Docker service definitions in `docker-compose.yaml`.
- Model provider defaults, prompt behavior, or embedding dimensions.
- Data deletion, retention, or export behavior.
- Any generated report or evaluation artifact unless the user asks for it.

## Handover checklist

- Changed files are listed with purpose.
- Tests or validation commands are listed with results.
- API behavior changes are documented.
- Schema or migration impact is stated clearly.
- Known risks, skipped tests, or follow-up work are noted.
