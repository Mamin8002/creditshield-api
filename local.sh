#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND_ROOT="$(cd "$ROOT/../site/client" && pwd)"
RUN_DIR="$ROOT/data/run"
LOG_DIR="$ROOT/data/logs"
BACKEND_PID_FILE="$RUN_DIR/backend.pid"
FRONTEND_PID_FILE="$RUN_DIR/frontend.pid"
BACKEND_LOG="$LOG_DIR/backend.log"
FRONTEND_LOG="$LOG_DIR/frontend.log"

mkdir -p "$RUN_DIR" "$LOG_DIR"

# Optional local-only shell environment. Never commit .env.
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

export CREDITSHIELD_DATABASE_URL="${CREDITSHIELD_DATABASE_URL:-sqlite:///./data/creditshield.db}"
export CREDITSHIELD_AUTO_CREATE_DB="${CREDITSHIELD_AUTO_CREATE_DB:-0}"
export CREDITSHIELD_ENVIRONMENT="${CREDITSHIELD_ENVIRONMENT:-local}"
export CREDITSHIELD_COOKIE_SECURE="${CREDITSHIELD_COOKIE_SECURE:-0}"
export CREDITSHIELD_AUTH_RATE_LIMIT_PEPPER="${CREDITSHIELD_AUTH_RATE_LIMIT_PEPPER:-local-rate-limit-pepper}"
export CREDITSHIELD_ENABLE_QWEN="${CREDITSHIELD_ENABLE_QWEN:-1}"
BACKEND_PORT="${CREDITSHIELD_PORT:-8000}"
FRONTEND_PORT="${PORT:-4173}"
export CREDITSHIELD_ALLOWED_ORIGINS="${CREDITSHIELD_ALLOWED_ORIGINS:-http://localhost:${FRONTEND_PORT},http://127.0.0.1:${FRONTEND_PORT}}"
export CREDITSHIELD_PORT="$BACKEND_PORT"

PYTHON="$ROOT/.venv/bin/python"
NODE="$(command -v node || true)"

log() { printf '[CreditShield] %s\n' "$*"; }
fail() { printf '[CreditShield] ERROR: %s\n' "$*" >&2; exit 1; }

pid_alive() { [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null; }

pid_is_project_process() {
  local pid="$1" cwd cmdline
  [[ -r "/proc/$pid/cmdline" && -r "/proc/$pid/cwd" ]] || return 1
  cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null || true)"
  cmdline="$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null || true)"
  case "$cmdline" in
    *"$ROOT/.venv/bin/python main.py"*) [[ "$cwd" == "$ROOT" ]] ;;
    *"node server.mjs"*) [[ "$cwd" == "$FRONTEND_ROOT" ]] ;;
    *) return 1 ;;
  esac
}

read_pid() {
  local file="$1" value=""
  [[ -f "$file" ]] && value="$(cat "$file" 2>/dev/null || true)"
  printf '%s' "$value"
}

port_busy() { ss -H -ltn "sport = :$1" 2>/dev/null | grep -q .; }

wait_http() {
  local url="$1" attempts="$2" delay="$3" code
  for ((i=1; i<=attempts; i++)); do
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null || true)"
    [[ "$code" == "200" ]] && return 0
    sleep "$delay"
  done
  return 1
}

start_backend() {
  local pid
  pid="$(read_pid "$BACKEND_PID_FILE")"
  if pid_alive "$pid" && pid_is_project_process "$pid"; then
    log "Backend already running (PID $pid)."
    return
  fi
  rm -f "$BACKEND_PID_FILE"
  if port_busy "$BACKEND_PORT"; then
    if wait_http "http://127.0.0.1:${BACKEND_PORT}/health" 2 1; then
      log "Backend is already answering on port $BACKEND_PORT (started outside local.sh); reusing it."
      return
    fi
    fail "Port $BACKEND_PORT is occupied by another process. Stop it or set CREDITSHIELD_PORT to a free port."
  fi
  log "Starting API on 127.0.0.1:$BACKEND_PORT (Qwen=${CREDITSHIELD_ENABLE_QWEN})."
  (
    cd "$ROOT"
    nohup "$PYTHON" main.py >>"$BACKEND_LOG" 2>&1 </dev/null &
    echo $! >"$BACKEND_PID_FILE"
  )
  pid="$(read_pid "$BACKEND_PID_FILE")"
  if ! wait_http "http://127.0.0.1:${BACKEND_PORT}/health" 180 1; then
    tail -n 80 "$BACKEND_LOG" >&2 || true
    fail "Backend did not become ready. See $BACKEND_LOG."
  fi
  log "Backend ready (PID $pid)."
}

start_frontend() {
  local pid
  pid="$(read_pid "$FRONTEND_PID_FILE")"
  if pid_alive "$pid" && pid_is_project_process "$pid"; then
    log "Frontend already running (PID $pid)."
    return
  fi
  rm -f "$FRONTEND_PID_FILE"
  if port_busy "$FRONTEND_PORT"; then
    if wait_http "http://127.0.0.1:${FRONTEND_PORT}/login" 2 1; then
      log "Frontend is already answering on port $FRONTEND_PORT (started outside local.sh); reusing it."
      return
    fi
    fail "Port $FRONTEND_PORT is occupied by another process. Stop it or set PORT to a free port."
  fi
  log "Starting frontend on 127.0.0.1:$FRONTEND_PORT."
  (
    cd "$FRONTEND_ROOT"
    nohup env PORT="$FRONTEND_PORT" HOST=127.0.0.1 API_ORIGIN="http://127.0.0.1:${BACKEND_PORT}" \
      "$NODE" server.mjs >>"$FRONTEND_LOG" 2>&1 </dev/null &
    echo $! >"$FRONTEND_PID_FILE"
  )
  pid="$(read_pid "$FRONTEND_PID_FILE")"
  if ! wait_http "http://127.0.0.1:${FRONTEND_PORT}/login" 30 1; then
    tail -n 80 "$FRONTEND_LOG" >&2 || true
    fail "Frontend did not become ready. See $FRONTEND_LOG."
  fi
  log "Frontend ready (PID $pid)."
}

stop_one() {
  local label="$1" file="$2" pid="$3"
  if [[ -z "$pid" ]] || ! pid_alive "$pid"; then
    rm -f "$file"
    log "$label is not running."
    return
  fi
  if ! pid_is_project_process "$pid"; then
    log "$label PID file is stale or points to a different process; leaving that process untouched."
    rm -f "$file"
    return
  fi
  kill -TERM "$pid"
  for ((i=1; i<=20; i++)); do
    pid_alive "$pid" || break
    sleep 0.25
  done
  if pid_alive "$pid"; then kill -KILL "$pid" 2>/dev/null || true; fi
  rm -f "$file"
  log "$label stopped."
}

status() {
  local backend_pid frontend_pid
  backend_pid="$(read_pid "$BACKEND_PID_FILE")"
  frontend_pid="$(read_pid "$FRONTEND_PID_FILE")"
  if wait_http "http://127.0.0.1:${BACKEND_PORT}/health" 1 0; then
    log "API: OK at http://127.0.0.1:${BACKEND_PORT}/health (PID ${backend_pid:-external})."
  else
    log "API: DOWN on port $BACKEND_PORT."
  fi
  if wait_http "http://127.0.0.1:${FRONTEND_PORT}/login" 1 0; then
    log "Web: OK at http://localhost:${FRONTEND_PORT} (PID ${frontend_pid:-external})."
  else
    log "Web: DOWN on port $FRONTEND_PORT."
  fi
}

case "${1:-start}" in
  start)
    [[ -x "$PYTHON" ]] || fail "Python environment not found at $PYTHON. Run ./start.sh once to install backend dependencies."
    [[ -n "$NODE" ]] || fail "Node.js is required for the frontend."
    start_backend
    start_frontend
    status
    log "Open http://localhost:${FRONTEND_PORT} (cabinet: /login, platform admin: /admin)."
    ;;
  stop)
    stop_one "Frontend" "$FRONTEND_PID_FILE" "$(read_pid "$FRONTEND_PID_FILE")"
    stop_one "Backend" "$BACKEND_PID_FILE" "$(read_pid "$BACKEND_PID_FILE")"
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  status)
    status
    ;;
  *)
    echo "Usage: $0 {start|stop|restart|status}" >&2
    exit 2
    ;;
esac
