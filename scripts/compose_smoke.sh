#!/usr/bin/env bash
set -Eeuo pipefail

project="creditshield-p1-smoke-${USER:-developer}-${BASHPID:-$$}"
project="${project//[^a-zA-Z0-9_-]/-}"
override="$(mktemp)"
set -a
. ./.env.example
set +a

# Select both fallback ports while their sockets are held simultaneously,
# preventing the two services from accidentally receiving the same port.
read -r selected_postgres_port selected_api_port < <(python3 - <<'PYPORTS'
import socket
sockets = []
try:
    for _ in range(2):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sockets.append(sock)
    print(sockets[0].getsockname()[1], sockets[1].getsockname()[1])
finally:
    for sock in sockets:
        sock.close()
PYPORTS
)
if [[ -z "${POSTGRES_PORT:-}" ]]; then
  POSTGRES_PORT="$selected_postgres_port"
fi
if [[ -z "${API_PORT:-}" ]]; then
  API_PORT="$selected_api_port"
fi
if [[ "$POSTGRES_PORT" == "$API_PORT" ]]; then
  echo "POSTGRES_PORT and API_PORT must be different" >&2
  exit 2
fi
export POSTGRES_PORT API_PORT
api_port="$API_PORT"
postgres_port="$POSTGRES_PORT"

# The override exists only for this disposable smoke project. API sees the
# recovery volume read-only; the root-only fixture container prepares it once.
cat > "$override" <<'YAML'
services:
  api:
    volumes:
      - recovery_state:/var/lib/creditshield/recovery:ro
  recovery-init:
    profiles: ["smoke"]
    build:
      context: .
      dockerfile: Dockerfile
    command: ["python", "/smoke/init_recovery.py"]
    user: "0:0"
    volumes:
      - recovery_state:/var/lib/creditshield/recovery:rw
      - ./scripts/init_smoke_recovery.py:/smoke/init_recovery.py:ro
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,size=4m
    security_opt:
      - no-new-privileges:true
    restart: "no"
volumes:
  recovery_state:
YAML

compose() {
  docker compose -p "$project" --env-file .env.example -f compose.yaml -f "$override" "$@"
}

cleanup() {
  local exit_code=$?
  if [[ "$exit_code" -ne 0 ]]; then
    compose ps >&2 || true
    compose logs --no-color >&2 || true
  fi
  compose down --volumes --remove-orphans
  rm -f "$override"
  return "$exit_code"
}
trap cleanup EXIT

# Start PostgreSQL first, then migrate the disposable default DB before the API
# readiness probes inspect its schema and permissions.
compose up --build --wait --wait-timeout 180 postgres
CREDITSHIELD_MIGRATION_DATABASE_URL="postgresql+psycopg://creditshield_migrator_login:${CREDITSHIELD_MIGRATION_DB_PASSWORD}@127.0.0.1:${postgres_port}/${POSTGRES_DB}" \
  make db-upgrade

# This fixture is synthetic test evidence only. It never represents a real
# restore, production reconciliation, or external independent journal.
compose --profile smoke run --build --rm --no-deps recovery-init
compose up --build --wait --wait-timeout 180 api worker

# Inspect resolved service configuration, including interpolated values.
compose --profile operator config --format json |
  uv run --frozen python -c $'import json, sys\nservices = json.load(sys.stdin)["services"]\nfor name in ("api", "worker"):\n    env = services[name].get("environment", {})\n    forbidden = {"CREDITSHIELD_KEY_ADMIN_DATABASE_URL", "CREDITSHIELD_KEY_ADMIN_DB_PASSWORD"} & env.keys()\n    if forbidden:\n        raise SystemExit(f"{name} received key-admin variables: {sorted(forbidden)}")\noperator = services["key-admin"]\nassert "operator" in operator.get("profiles", [])\nassert "CREDITSHIELD_KEY_ADMIN_DATABASE_URL" in operator.get("environment", {})\nassert "CREDITSHIELD_KEY_ADMIN_DB_PASSWORD" not in operator.get("environment", {})\n'

# Prove the init SQL refuses an external principal attached to an application
# role before it can rewrite role attributes, passwords or grants.
compose exec -T postgres sh -eu -c '
  psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --command "CREATE ROLE creditshield_external_probe NOLOGIN; GRANT creditshield_api TO creditshield_external_probe"
  if output="$(psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set=api_password="$CREDITSHIELD_API_DB_PASSWORD" \
    --set=worker_password="$CREDITSHIELD_WORKER_DB_PASSWORD" \
    --set=migration_password="$CREDITSHIELD_MIGRATION_DB_PASSWORD" \
    --set=key_admin_password="$CREDITSHIELD_KEY_ADMIN_DB_PASSWORD" \
    --file=/roles.sql 2>&1)"; then
    echo "role bootstrap unexpectedly accepted an external membership" >&2
    exit 1
  fi
  printf "%s" "$output" | grep -q "unexpected PostgreSQL application-role membership"
  psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --command "REVOKE creditshield_api FROM creditshield_external_probe; DROP ROLE creditshield_external_probe"
'

# Explicit operator invocation must connect as the dedicated login and prove
# that SET ROLE switches the effective database identity to key-admin.
compose --profile operator run --rm --no-deps key-admin \
  scripts/manage_service_api_key.py check-access |
  grep -q '"database_role": "creditshield_key_admin"'

curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/live" | grep -q '"status":"live"'
curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/ready" | grep -q '"status":"ready"'

api_uid="$(compose exec -T api id -u | tr -d '\r')"
worker_uid="$(compose exec -T worker id -u | tr -d '\r')"
[[ "$api_uid" == "10001" && "$worker_uid" == "10001" ]]

# API must read the synthetic recovery state while the read-only volume and
# root-owned 0440 files prevent rewriting either the marker or journal.
compose exec -T api python -c $'from pathlib import Path\nfrom creditshield.adapters.ops.recovery import FileRecoveryJournal, RestoreQuarantine\nimport sys\nroot = Path("/var/lib/creditshield/recovery")\nq = RestoreQuarantine(root / "quarantine.json", FileRecoveryJournal(root / "journal.jsonl"))\nassert q.quarantined is False\nfor path in (root / "quarantine.json", root / "journal.jsonl"):\n    assert path.read_text(encoding="utf-8")\n    try:\n        path.write_text("tamper")\n    except OSError:\n        pass\n    else:\n        raise SystemExit("API unexpectedly rewrote recovery state")\n    try:\n        path.chmod(0o600)\n    except OSError:\n        pass\n    else:\n        raise SystemExit("API unexpectedly changed recovery permissions")\n'

compose exec -T api python -c $'from pathlib import Path\nimport sys\np = Path("/app/.read-only-check")\ntry:\n    p.write_text("must fail")\nexcept OSError:\n    sys.exit(0)\nsys.exit(1)'

CREDITSHIELD_TEST_REUSE_EXISTING_ROLES=1 \
  CREDITSHIELD_TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${postgres_port}/${POSTGRES_DB}" \
  make test-postgres

compose stop api worker
worker_logs="$(compose logs worker)"
grep -q '"event":"worker_started"' <<<"$worker_logs"
grep -q '"work_consumption_enabled":true' <<<"$worker_logs"
grep -q '"event":"worker_shutdown"' <<<"$worker_logs"
printf '%s\n' 'Compose smoke test passed: migrated PostgreSQL, API ready with read-only synthetic recovery state, deterministic Core worker polling, non-root and read-only containers, graceful stop.'
