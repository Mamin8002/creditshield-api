#!/usr/bin/env bash
set -Eeuo pipefail

project="creditshield-p1-smoke-${USER:-developer}-${BASHPID:-$$}"
project="${project//[^a-zA-Z0-9_-]/-}"
export COMPOSE_BAKE=false
cleanup() {
  docker compose -p "$project" --env-file .env.example -f compose.yaml down --volumes --remove-orphans
}
trap cleanup EXIT

docker compose -p "$project" --env-file .env.example -f compose.yaml up --build --wait --wait-timeout 180
api_port="${API_PORT:-8000}"
postgres_port="${POSTGRES_PORT:-5432}"
curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/live" | grep -q '"status":"live"'
curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/ready" | grep -q '"status":"ready"'

api_uid="$(docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T api id -u | tr -d '\r')"
worker_uid="$(docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T worker id -u | tr -d '\r')"
[[ "$api_uid" == "10001" && "$worker_uid" == "10001" ]]
docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T api \
  python -c $'from pathlib import Path\nimport sys\np = Path("/app/.read-only-check")\ntry:\n    p.write_text("must fail")\nexcept OSError:\n    sys.exit(0)\nsys.exit(1)'

CREDITSHIELD_TEST_DATABASE_URL="postgresql+psycopg://creditshield:local-only-change-me@127.0.0.1:${postgres_port}/creditshield" \
  make test-postgres

docker compose -p "$project" --env-file .env.example -f compose.yaml stop api worker
worker_logs="$(docker compose -p "$project" --env-file .env.example -f compose.yaml logs worker)"
grep -q '"event":"worker_standby"' <<<"$worker_logs"
grep -q '"work_consumption_enabled":false' <<<"$worker_logs"
grep -q '"event":"worker_shutdown"' <<<"$worker_logs"
printf '%s\n' 'Compose smoke test passed: PostgreSQL healthy, API live/ready, worker standby, non-root and read-only, graceful stop.'
