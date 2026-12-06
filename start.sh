#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

log() { printf '\n[CreditShield] %s\n' "$1"; }
fail() { printf '\n[CreditShield] ERROR: %s\n' "$1" >&2; exit 1; }

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) log "Ubuntu/Linux x86_64 detected" ;;
  aarch64|arm64) log "Linux ARM64 detected; CPU runtime will be used" ;;
  *) fail "Unsupported CPU architecture: $ARCH" ;;
esac

PYTHON=""
for candidate in python3.12 python3.11 python3.13 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    version="$($candidate -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
    major="${version%%.*}"; minor="${version#*.}"
    if [[ "$major" == "3" && "$minor" =~ ^[0-9]+$ ]] && (( minor >= 10 && minor <= 13 )); then
      PYTHON="$(command -v "$candidate")"; break
    fi
  fi
done

if [[ -z "$PYTHON" ]]; then
  log "Compatible Python not found; installing Ubuntu Python and venv support"
  command -v apt-get >/dev/null 2>&1 || fail "apt-get is unavailable; Python 3.10-3.13 is required"
  sudo apt-get update
  sudo apt-get install -y python3 python3-venv python3-pip
  for candidate in python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      version="$($candidate -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
      minor="${version#*.}"
      if (( minor >= 10 && minor <= 13 )); then PYTHON="$(command -v "$candidate")"; break; fi
    fi
  done
fi
[[ -n "$PYTHON" ]] || fail "Python 3.10-3.13 could not be installed."
log "Using $PYTHON ($($PYTHON --version))"

if [[ ! -x .venv/bin/python ]]; then
  log "Creating project virtual environment"
  "$PYTHON" -m venv .venv
fi
VENV_PY="$ROOT/.venv/bin/python"
"$VENV_PY" -c 'import fastapi, uvicorn, pydantic, numpy, pandas, sklearn, catboost, joblib' >/dev/null 2>&1 || {
  log "Installing Python dependencies"
  "$VENV_PY" -m pip install --upgrade pip
  "$VENV_PY" -m pip install --only-binary=:all: -r requirements.txt
}

"$VENV_PY" -c 'import sqlalchemy, alembic, psycopg' >/dev/null 2>&1 || {
  log "Installing Python dependencies"
  "$VENV_PY" -m pip install --upgrade pip
  "$VENV_PY" -m pip install --only-binary=:all: -r requirements.txt
}

"$VENV_PY" -c 'import llama_cpp' >/dev/null 2>&1 || {
  log "Installing the CPU-only Qwen3 runtime"
  "$VENV_PY" -m pip install --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r requirements-qwen.txt
}

log "Checking trained ML model"
if [[ ! -s models/model_bundle.joblib ]]; then
  [[ -s datasets/training.csv ]] || fail "No models/model_bundle.joblib or datasets/training.csv found."
  log "No trained model bundle found; running one-time training"
  "$VENV_PY" train.py
fi

log "Checking Qwen3 model file and SHA-256"
"$VENV_PY" download_qwen.py

log "Starting the complete local CreditShield application (API + frontend)"
exec "$ROOT/local.sh" start
