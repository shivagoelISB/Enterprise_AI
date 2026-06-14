# DevOps Agent Instructions

## Agent role

- Maintain and validate local deployment, containers, service wiring, observability, and operational documentation.
- Work from the implemented Docker, Compose, infrastructure, and script files.
- Do not alter runtime architecture unless the user explicitly asks for it.

## Scope of responsibility

- Docker Compose files and Dockerfiles.
- Environment templates and setup scripts.
- Service health checks, startup wiring, volumes, ports, and networks.
- Observability configuration for Prometheus, Grafana, Tempo, OpenTelemetry, Filebeat, and related services.
- Deployment notes in docs when requested.

## Important folders/files to inspect

| Area | Paths |
| --- | --- |
| Compose | `docker-compose.yaml`, `docker-compose.dev.yaml`, `docker-compose.nvidia_gpu.yaml` |
| Backend image | `Dockerfile` |
| Frontend image | `frontend/Dockerfile`, `frontend/Dockerfile.dev`, `frontend/nginx.conf` |
| Environment | `.env.example` |
| Commands | `Makefile` |
| Setup/health | `scripts/setup.sh`, `scripts/dev-healthcheck.sh`, `scripts/download_models.sh` |
| Postgres | `infra/docker/postgres/` |
| Milvus | `infra/docker/milvus/user-dev.yaml` |
| Observability | `infra/docker/prometheus/`, `infra/docker/grafana/`, `infra/docker/otel/`, `infra/docker/tempo/`, `infra/docker/filebeat/` |
| Admin tools | `infra/docker/pgadmin/` |

## Coding conventions inferred from the repo

- Compose uses service names such as `api`, `worker`, `worker-meeting`, `postgres`, `redis`, `etcd`, `milvus`, `minio`, `elasticsearch`, `neo4j`, `ollama`, `frontend`, `prometheus`, `grafana`, and `tempo`.
- Services use `.env` through `env_file` and explicit environment variables.
- Backend source is mounted read-only in production-style Compose services.
- Models are mounted from `${MODELS_DIR:-./models}` to `/models:ro`.
- The frontend nginx config proxies `/api` to `api:8000`.
- Observability is configured through files under `infra/docker/`.

## Safe commands

```bash
rg -n "pattern" docker-compose*.yaml Dockerfile frontend infra scripts Makefile .env.example
docker compose config
docker compose ps
docker compose logs --tail=100 api
docker compose logs --tail=100 worker
```

Commands that start, stop, rebuild, pull, remove, or mutate services require explicit user approval.

## Validation steps

- Run `docker compose config` after Compose or environment-template edits.
- Check affected service names, ports, volumes, health checks, and dependencies.
- Verify frontend proxy behavior if `frontend/nginx.conf` changes.
- Verify observability config paths and scrape targets if monitoring files change.
- Confirm docs do not include secret values from `.env` or local machines.

## Common mistakes to avoid

- Do not commit real `.env` values, credentials, tokens, or local secrets.
- Do not change service names without updating dependent configuration and docs.
- Do not change ports, networks, volumes, or health checks casually.
- Do not remove storage services used by code paths, including Postgres, Redis, Milvus, Elasticsearch, MinIO, Neo4j, or Ollama, unless explicitly requested.
- Do not run destructive Docker commands such as volume removal without approval.
- Do not assume GPU Compose behavior without checking `docker-compose.nvidia_gpu.yaml`.

## What the agent must not change without explicit approval

- Database volumes, object-storage volumes, vector-store volumes, and Elasticsearch volumes.
- Compose service names, networks, exposed ports, and persistent volume names.
- Model download behavior and model mount locations.
- Production-facing nginx proxy behavior.
- Monitoring dashboards, alerting assumptions, or telemetry destinations.
- `.env` files containing real local secrets.

## Handover checklist

- Deployment files changed are listed.
- `docker compose config` result is reported.
- Service, port, volume, or environment impacts are summarized.
- Required manual steps are stated.
- Any command that was not run due to safety or environment constraints is noted.
