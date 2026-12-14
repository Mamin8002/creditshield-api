#!/usr/bin/env bash
set -Eeuo pipefail

project="creditshield-p1-smoke-${USER:-developer}-${BASHPID:-$$}"
project="${project//[^a-zA-Z0-9_-]/-}"
# This script uses a unique, disposable Compose project. The PostgreSQL init
# scripts create the six cluster-wide application roles before the DB tests;
# reuse them only after the runner validates exact attributes/memberships.
set -a
. ./.env.example
set +a
cleanup() {
  docker compose -p "$project" --env-file .env.example -f compose.yaml down --volumes --remove-orphans
}
trap cleanup EXIT

docker compose -p "$project" --env-file .env.example -f compose.yaml up --build --wait --wait-timeout 180
api_port="${API_PORT:-8000}"
postgres_port="${POSTGRES_PORT:-5432}"

# Prove the init SQL refuses an external principal attached to an application
# role before it can rewrite role attributes, passwords or grants.
docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T postgres \
  sh -eu -c '
    psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
      --command "CREATE ROLE creditshield_external_probe NOLOGIN; GRANT creditshield_api TO creditshield_external_probe"
    if output="$(psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
      --set=api_password="$CREDITSHIELD_API_DB_PASSWORD" \
      --set=worker_password="$CREDITSHIELD_WORKER_DB_PASSWORD" \
      --set=migration_password="$CREDITSHIELD_MIGRATION_DB_PASSWORD" \
      --file=/roles.sql 2>&1)"; then
      echo "role bootstrap unexpectedly accepted an external membership" >&2
      exit 1
    fi
    printf "%s" "$output" | grep -q "unexpected PostgreSQL application-role membership"
    psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
      --command "REVOKE creditshield_api FROM creditshield_external_probe; DROP ROLE creditshield_external_probe"
  '

curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/live" | grep -q '"status":"live"'
curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/ready" | grep -q '"status":"ready"'

api_uid="$(docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T api id -u | tr -d '\r')"
worker_uid="$(docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T worker id -u | tr -d '\r')"
[[ "$api_uid" == "10001" && "$worker_uid" == "10001" ]]
docker compose -p "$project" --env-file .env.example -f compose.yaml exec -T api \
  python -c $'from pathlib import Path\nimport sys\np = Path("/app/.read-only-check")\ntry:\n    p.write_text("must fail")\nexcept OSError:\n    sys.exit(0)\nsys.exit(1)'

CREDITSHIELD_TEST_REUSE_EXISTING_ROLES=1 \
CREDITSHIELD_TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${postgres_port}/${POSTGRES_DB}" \
  make test-postgres

docker compose -p "$project" --env-file .env.example -f compose.yaml stop api worker
worker_logs="$(docker compose -p "$project" --env-file .env.example -f compose.yaml logs worker)"
grep -q '"event":"worker_standby"' <<<"$worker_logs"
grep -q '"work_consumption_enabled":false' <<<"$worker_logs"
grep -q '"event":"worker_shutdown"' <<<"$worker_logs"
printf '%s\n' 'Compose smoke test passed: PostgreSQL healthy, API live/ready, worker standby, non-root and read-only, graceful stop.'
