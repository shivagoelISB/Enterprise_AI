# Deployment Skill

## Purpose
- Help future coding agents inspect, document, and safely reason about deployment for this repository.
- Cover Docker Compose services, Dockerfiles, environment variables, model mounts, observability, health checks, and safe validation commands.
- Agents must not invent features or rewrite architecture unless explicitly asked.

## When to use this skill
- Creating deployment documentation, runbooks, or sponsor handover notes.
- Debugging container/service configuration.
- Explaining dev vs production Compose differences.
- Checking required ports, volumes, env vars, model dependencies, or observability services.
- Reviewing deployment risks without changing application code.

## Inputs required
- Target environment scope: development, full stack, GPU, or documentation-only.
- Requested output path or file names.
- Whether commands may start containers or only inspect files.
- Any specific service to inspect.

## Step-by-step workflow
1. Inspect root deployment files:
   - `docker-compose.yaml`
   - `docker-compose.dev.yaml`
   - `docker-compose.nvidia_gpu.yaml`
   - `Dockerfile`
   - `.env.example`
   - `Makefile`
2. Inspect frontend deployment:
   - `frontend/Dockerfile`
   - `frontend/Dockerfile.dev`
   - `frontend/nginx.conf`
3. Inspect service dependencies and networks:
   - `api`, `frontend`, `worker`, `worker-meeting`
   - `postgres`, `redis`, `minio`, `milvus`, `etcd`, `elasticsearch`, `ollama`
   - observability/admin services.
4. Inspect initialization/config folders:
   - `infra/docker/postgres/`
   - `infra/docker/prometheus/`
   - `infra/docker/grafana/`
   - `infra/docker/otel/`
   - `infra/docker/tempo/`
   - `infra/docker/filebeat/`
5. Document required env vars by name only. Never copy secret values.
6. Document model/runtime dependencies from `.env.example` and `scripts/download_models.sh`.
7. If asked to validate running services, use read-only status/health commands first.
8. Do not start, stop, rebuild, or pull images unless the user explicitly asks.

## Files/folders to inspect
| Area | Paths |
|---|---|
| Compose | `docker-compose.yaml`, `docker-compose.dev.yaml`, `docker-compose.nvidia_gpu.yaml` |
| Backend image | `Dockerfile`, `requirements.txt`, `requirements.dev.txt` |
| Frontend image | `frontend/Dockerfile`, `frontend/Dockerfile.dev`, `frontend/nginx.conf`, `frontend/package.json` |
| Env examples | `.env.example` |
| Make targets | `Makefile` |
| DB init | `infra/docker/postgres/` |
| Observability | `infra/docker/prometheus/`, `infra/docker/grafana/`, `infra/docker/otel/`, `infra/docker/tempo/`, `infra/docker/filebeat/` |
| Model setup | `scripts/download_models.sh`, `models/` mount references |
| Health scripts | `scripts/dev-healthcheck.sh` |

## Commands to run, if safe
```bash
docker compose config
docker compose ps
docker compose logs --tail=100 api
docker compose logs --tail=100 worker
docker compose logs --tail=100 worker-meeting
rg -n "container_name:|image:|build:|ports:|volumes:|environment:|healthcheck:|depends_on:|profiles:" docker-compose*.yaml
rg -n "POSTGRES_|REDIS_|MINIO_|LLM_|OLLAMA_|MILVUS_|ELASTICSEARCH_|MEETING_|WHISPER_|PYANNOTE_|GRAFANA_|JWT_" .env.example docker-compose*.yaml Dockerfile
```

Run commands that start/rebuild/pull containers only when explicitly requested:

```bash
docker compose up --build -d
docker compose down
docker compose pull
make dev-up
make run-pipeline
```

## Validation checklist
- Service names and container names match Compose.
- Ports, volumes, networks, health checks, and dependencies are documented accurately.
- Required env vars are listed by name only.
- Secret placeholders are not copied as deployment values.
- Dev/prod/GPU differences are described from actual Compose files.
- PostgreSQL init behavior references `infra/docker/postgres/`.
- Frontend `/api/` proxy and SSE buffering settings are noted.
- Observability flow is tied to Prometheus, Grafana, OTel, Tempo, Filebeat, and Elasticsearch as implemented.

## Things not to do
- Do not expose `.env` secrets or private local paths.
- Do not run destructive Docker commands unless explicitly requested.
- Do not claim air-gapped or network-isolated deployment unless the current Compose settings support it.
- Do not install dependencies, pull images, or download models without user approval.
- Do not modify application code during a deployment documentation task.
- Do not invent Kubernetes, Terraform, CI/CD, or cloud deployment support unless it exists in the repo.

## Expected output format
- Markdown runbook or design doc with:
  - service inventory
  - dependency graph
  - env var names
  - ports/volumes
  - startup/validation commands
  - failure modes
  - deployment risks/gaps
- Include Mermaid diagrams for service dependency flow when useful.
