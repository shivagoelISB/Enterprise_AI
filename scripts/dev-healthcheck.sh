#!/usr/bin/env bash
# ============================================================
# dev-healthcheck.sh — Verify all dev-stack services are up
# Called automatically by: make dev-up
# ============================================================
set -euo pipefail

COMPOSE_DEV="docker compose -f docker-compose.yaml -f docker-compose.dev.yaml --env-file .env"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

PASS="${GREEN}OK${NC}"
FAIL="${RED}FAIL${NC}"
WARN="${YELLOW}WARN${NC}"

FAILED=0

# ── Helpers ──────────────────────────────────────────────────

check_container() {
  local name=$1

  # Check if container exists
  if ! docker inspect "$name" > /dev/null 2>&1; then
    printf "  %-22s %b (not found)\n" "$name" "$FAIL"
    FAILED=1
    return
  fi

  # Check if running
  local running
  running=$(docker inspect --format='{{.State.Running}}' "$name" 2>/dev/null)
  if [ "$running" != "true" ]; then
    printf "  %-22s %b (not running)\n" "$name" "$FAIL"
    FAILED=1
    return
  fi

  # Check health status (if healthcheck exists)
  local has_health
  has_health=$(docker inspect --format='{{if .State.Health}}yes{{else}}no{{end}}' "$name" 2>/dev/null)

  if [ "$has_health" = "yes" ]; then
    local status
    status=$(docker inspect --format='{{.State.Health.Status}}' "$name" 2>/dev/null)
    if [ "$status" = "healthy" ]; then
      printf "  %-22s %b\n" "$name" "$PASS"
    else
      printf "  %-22s %b (%s)\n" "$name" "$FAIL" "$status"
      FAILED=1
    fi
  else
    printf "  %-22s %b (running, no healthcheck)\n" "$name" "$PASS"
  fi
}

wait_for_healthy() {
  local name=$1
  local max_wait=${2:-120}
  local elapsed=0

  # Skip if no healthcheck defined
  local has_health
  has_health=$(docker inspect --format='{{if .State.Health}}yes{{else}}no{{end}}' "$name" 2>/dev/null || echo "no")
  if [ "$has_health" != "yes" ]; then
    return 0
  fi

  while [ $elapsed -lt $max_wait ]; do
    local status
    status=$(docker inspect --format='{{.State.Health.Status}}' "$name" 2>/dev/null)
    if [ "$status" = "healthy" ]; then
      return 0
    fi
    sleep 3
    elapsed=$((elapsed + 3))
  done
  return 1
}

check_endpoint() {
  local label=$1
  local url=$2
  if curl -sf --max-time 5 "$url" > /dev/null 2>&1; then
    printf "  %-22s %b  %s\n" "$label" "$PASS" "$url"
  else
    printf "  %-22s %b  %s\n" "$label" "$FAIL" "$url"
    FAILED=1
  fi
}

# ── Main ─────────────────────────────────────────────────────

echo ""
echo "Waiting for services to become healthy..."
echo ""

# Wait for core services with healthchecks
for svc in enterprise_ai_postgres enterprise_ai_redis enterprise_ai_etcd enterprise_ai_milvus enterprise_ai_elasticsearch enterprise_ai_api; do
  if docker inspect "$svc" > /dev/null 2>&1; then
    wait_for_healthy "$svc" 120
  fi
done

echo "=== Container Health ==="
echo ""

# Core services (always started)
CORE_CONTAINERS=(
  enterprise_ai_postgres
  enterprise_ai_redis
  enterprise_ai_etcd
  enterprise_ai_milvus
  enterprise_ai_elasticsearch
  enterprise_ai_minio
  enterprise_ai_api
  enterprise_ai_worker
)

for c in "${CORE_CONTAINERS[@]}"; do
  check_container "$c"
done

# Optional profile services — only check if running
OPTIONAL_CONTAINERS=(
  enterprise_ai_ollama
  enterprise_ai_pgadmin
  enterprise_ai_kibana
  enterprise_ai_attu
  enterprise_ai_grafana
  enterprise_ai_prometheus
  enterprise_ai_frontend
)

has_optional=false
for c in "${OPTIONAL_CONTAINERS[@]}"; do
  if docker inspect "$c" > /dev/null 2>&1; then
    if [ "$has_optional" = false ]; then
      echo ""
      echo "  --- optional ---"
      has_optional=true
    fi
    check_container "$c"
  fi
done

echo ""
echo "=== Endpoint Checks ==="
echo ""

check_endpoint "API docs"       "http://localhost:8000/docs"
check_endpoint "Elasticsearch"  "http://localhost:9200/_cluster/health"
check_endpoint "MinIO"          "http://localhost:9000/minio/health/live"
check_endpoint "Milvus"         "http://localhost:9091/healthz"

# Optional endpoints
if docker inspect enterprise_ai_pgadmin > /dev/null 2>&1; then
  check_endpoint "pgAdmin"      "http://localhost:5050"
fi
if docker inspect enterprise_ai_grafana > /dev/null 2>&1; then
  check_endpoint "Grafana"      "http://localhost:3000"
fi
if docker inspect enterprise_ai_kibana > /dev/null 2>&1; then
  check_endpoint "Kibana"       "http://localhost:5601"
fi

echo ""

if [ $FAILED -eq 0 ]; then
  printf "${GREEN}All services are up and healthy.${NC}\n"
else
  printf "${RED}Some services failed health checks. Run 'make dev-logs' to investigate.${NC}\n"
fi

echo ""