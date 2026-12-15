"""Lightweight documentation and immutable acceptance-registry sanity checks."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = (
    "README.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    ".env.example",
    "docs/architecture.md",
    "docs/configuration.md",
    "docs/api-contract.md",
    "docs/integration.md",
    "docs/data-retention.md",
    "docs/threat-model.md",
    "docs/tenant-isolation.md",
    "docs/acceptance.md",
    "docs/model-card.md",
    "docs/evidence.md",
    "docs/operations.md",
    "docs/deployment.md",
    "docs/scaling.md",
    "docs/monitoring.md",
    "docs/disaster-recovery.md",
    "docs/platform-integration.md",
    "docs/usage-metering.md",
    "docs/llm-evaluation.md",
    "docs/benchmarks.md",
    "docs/capacity-planning.md",
    "docs/release-checklist.md",
    "docs/known-limitations.md",
    "docs/TECHNICAL_SPECIFICATION.md",
    "docs/production-readiness.md",
    "contracts/openapi.json",
    "contracts/examples/decision-context-request.json",
    "contracts/examples/decision-context-response.json",
    "contracts/examples/decision-created-response.json",
    "contracts/examples/review-create-request.json",
    "contracts/examples/review-created-response.json",
    "contracts/examples/question-free-request.json",
    "contracts/examples/question-response.json",
    "contracts/examples/scenario-request.json",
    "contracts/examples/scenario-unsupported-response.json",
    "contracts/examples/review-event-request.json",
    "contracts/examples/review-event-response.json",
    "contracts/examples/delivery-receipt-request.json",
    "contracts/examples/delivery-receipt-duplicate-response.json",
    "postman/CreditShield-Core-API.postman_collection.json",
    "examples/integrations/python/client.py",
    "examples/integrations/python/README.md",
    "examples/integrations/server-js/client.mjs",
    "examples/integrations/server-js/README.md",
    "scripts/generate_synthetic_fixtures.py",
    "tests/unit/test_synthetic_fixture_generator.py",
    "contracts/examples/decision-features.json",
    "contracts/examples/error-dependency-unavailable.json",
    "contracts/examples/explanation-queued.json",
    "contracts/examples/explanation-superseded.json",
    "contracts/examples/explanation-failed.json",
    "contracts/examples/explanation-completed-facts-only.json",
    "contracts/examples/explanation-limited-null-mode.json",
    "examples/cases/good-facts-only.json",
    "examples/cases/limited.json",
    "examples/cases/disputed-data.json",
    "examples/cases/unavailable-dependency.json",
)
BASELINE_HASH = "8872fc7479e0f6d4dfb2e427fe792f207595fa759573027e02db9e1087ab8c6c"
SOURCE_SPEC_SHA256 = "809ed56538680fc20f55fcf23dba66983b6c6ae7c99ed29d05cd7519599b9ed3"
SUPPLEMENTARY_IDS = {f"SUP-{i:03d}" for i in range(1, 13)}
EXPECTED_IDS = {
    *(f"A{i:02d}" for i in range(1, 11)),
    *(f"R{i:02d}" for i in range(1, 17)),
    *(f"V5-{i:02d}" for i in range(1, 13)),
    *(f"E2E-{i:02d}" for i in range(1, 12)),
    *(f"SCN-{i:02d}" for i in range(1, 17)),
}


def check_required_files(root: Path = ROOT) -> None:
    missing = [name for name in REQUIRED_FILES if not (root / name).is_file()]
    if missing:
        raise SystemExit(f"Required documentation missing: {', '.join(missing)}")


def main() -> int:
    check_required_files()

    registry = (ROOT / "docs/production-readiness.md").read_text(encoding="utf-8")
    specification = (ROOT / "docs/TECHNICAL_SPECIFICATION.md").read_text(encoding="utf-8")
    if SOURCE_SPEC_SHA256 not in registry or SOURCE_SPEC_SHA256 not in specification:
        raise SystemExit("The source r6 specification SHA-256 reference is missing or stale")
    found = re.findall(
        r"^\|\s*((?:A\d{2})|(?:R\d{2})|(?:V5-\d{2})|(?:E2E-\d{2})|(?:SCN-\d{2}))\s*\|",
        registry,
        re.M,
    )
    if len(found) != 65 or set(found) != EXPECTED_IDS or len(found) != len(set(found)):
        raise SystemExit("The immutable 65-ID acceptance baseline is incomplete or duplicated")
    if BASELINE_HASH not in registry:
        raise SystemExit("The approved acceptance baseline manifest hash is missing")
    supplementary = re.findall(r"^\|\s*(SUP-\d{3})\s*\|", registry, re.M)
    if len(supplementary) != 12 or set(supplementary) != SUPPLEMENTARY_IDS:
        raise SystemExit("The 12 supplementary SUP IDs are incomplete or duplicated")

    collection = json.loads(
        (ROOT / "postman/CreditShield-Core-API.postman_collection.json").read_text(encoding="utf-8")
    )
    if collection.get("info", {}).get("schema") != (
        "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
    ):
        raise SystemExit("Postman collection must use schema v2.1.0")
    allowed_variables = {
        "base_url",
        "service_token",
        "subject_ref",
        "subject_binding_ref",
        "idempotency_key",
        "decision_context_id",
        "decision_id",
        "explanation_id",
        "dialog_id",
        "review_id",
    }
    variables = collection.get("variable")
    if (
        not isinstance(variables, list)
        or len(variables) != len(allowed_variables)
        or {item.get("key") for item in variables if isinstance(item, dict)} != allowed_variables
    ):
        raise SystemExit("Postman collection variable set differs from the approved synthetic set")
    if any(item.get("key") == "service_token" and item.get("value") for item in variables):
        raise SystemExit("Postman service_token variable must be empty by default")

    openapi = json.loads((ROOT / "contracts/openapi.json").read_text(encoding="utf-8"))
    request_count = 0

    def check_postman_items(items: object) -> None:
        nonlocal request_count
        if not isinstance(items, list):
            raise SystemExit("Postman collection item must be an array")
        for item in items:
            if not isinstance(item, dict):
                raise SystemExit("Postman collection item must be an object")
            request = item.get("request")
            if isinstance(request, dict):
                method = str(request.get("method", "")).lower()
                url = request.get("url")
                raw_url = url.get("raw") if isinstance(url, dict) else url
                if not isinstance(raw_url, str) or not method:
                    raise SystemExit("Postman request must have a method and raw URL")
                path = raw_url.replace("{{base_url}}", "").split("?", 1)[0]
                path = re.sub(r"\{\{([a-z0-9_]+)\}\}", r"{\1}", path)
                if path not in openapi.get("paths", {}) or method not in openapi["paths"][path]:
                    raise SystemExit(
                        f"Postman request does not match OpenAPI: {method.upper()} {path}"
                    )
                request_count += 1
            if "item" in item:
                check_postman_items(item["item"])

    check_postman_items(collection.get("item"))
    if request_count == 0:
        raise SystemExit("Postman collection must contain at least one request")

    broken: list[str] = []
    for markdown in ROOT.rglob("*.md"):
        if ".venv" in markdown.parts or ".git" in markdown.parts:
            continue
        content = markdown.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", content):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            local_target = target.split("#", 1)[0]
            if local_target and not (markdown.parent / local_target).exists():
                broken.append(f"{markdown.relative_to(ROOT)} -> {target}")
    if broken:
        raise SystemExit("Broken local Markdown links:\n" + "\n".join(broken))

    print(
        f"Documentation OK; {len(EXPECTED_IDS)} baseline IDs and "
        f"{len(SUPPLEMENTARY_IDS)} supplementary IDs match the registry. "
        f"Approved manifest: {BASELINE_HASH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
