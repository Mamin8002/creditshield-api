#!/usr/bin/env python3
"""Read-only HTTP startup preflight for an extracted CreditShield release.

Runs a temporary loopback-only FastAPI process with Qwen intentionally
 disabled, then checks health/OpenAPI using the standard-library urllib.
No POST is sent, so no customer/API-event rows are created.
"""
from __future__ import annotations
import json
import os
import socket
import sys
import time
from pathlib import Path
from threading import Thread
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["CREDITSHIELD_DATABASE_URL"] = "sqlite:///./data/creditshield.db"
os.environ["CREDITSHIELD_AUTO_CREATE_DB"] = "0"
os.environ["CREDITSHIELD_ENABLE_QWEN"] = "0"
os.environ["CREDITSHIELD_ENVIRONMENT"] = "local"
os.environ["CREDITSHIELD_BANK_API_KEY"] = "read-only-preflight-key"

from main import app, MODEL_PATH, QWEN_PATH
import uvicorn


def main() -> int:
    assert MODEL_PATH.is_file(), f"CatBoost bundle missing: {MODEL_PATH}"
    assert QWEN_PATH.is_file(), f"Qwen GGUF missing: {QWEN_PATH}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = Thread(target=server.run, name="creditshield-release-preflight", daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and thread.is_alive() and not server.started:
            time.sleep(.2)
        if not server.started:
            raise RuntimeError("temporary FastAPI process did not start")
        with urlopen(base + "/health", timeout=5) as response:
            health = json.loads(response.read().decode("utf-8"))
            assert response.status == 200 and health.get("status") == "ok"
        with urlopen(base + "/api/v1/openapi.json", timeout=5) as response:
            schema = json.loads(response.read().decode("utf-8"))
            assert response.status == 200
        paths = set(schema.get("paths", {}))
        expected = {"/api/v1/explain", "/api/v1/bank/explain", "/api/v1/chat"}
        assert paths == expected, paths
        assert app.state.risk_model is not None
        assert app.state.narrator is None
        print("preflight=ok")
        print("health=200")
        print("openapi=200")
        print("api_paths=" + ",".join(sorted(paths)))
        print("catboost=" + str(app.state.risk_model.model_version))
        print("qwen_file=present (inference intentionally disabled for read-only preflight)")
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=20)


if __name__ == "__main__":
    raise SystemExit(main())
