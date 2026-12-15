"""Fail-closed consistency checks for the current GMSC model reports.

This command reads only Markdown reports, the JSON preregistration, the
experiment registry JSONL, and its JSON schema. It never opens dataset
archives, prepared data, model bundles, or fitted model artifacts.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from creditshield.adapters.modeling.registry import verify_registry

ROOT = Path(__file__).resolve().parents[1]
MODEL_CARD = Path("reports/GMSC_MODEL_CARD.md")
MODEL_COMPARISON = Path("reports/GMSC_MODEL_COMPARISON.md")
PREREGISTRATION = Path("configs/ml/gmsc_preregistration.json")
REGISTRY = Path("artifacts/experiments/creditshield-gmsc-risk-v1/registry.jsonl")
REGISTRY_SCHEMA = Path("schemas/gmsc_experiment_record.schema.json")


def _read_required_text(root: Path, relative: Path) -> str:
    path = root / relative
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"required model report input is missing or unsafe: {relative}")
    return path.read_text(encoding="utf-8")


def _read_required_json(root: Path, relative: Path) -> dict[str, Any]:
    try:
        value = json.loads(_read_required_text(root, relative))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {relative}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{relative} must contain a JSON object")
    return value


def validate_model_reports(root: Path = ROOT) -> tuple[int, str | None]:
    """Validate report/preregistration/registry agreement without model I/O."""

    card = _read_required_text(root, MODEL_CARD)
    comparison = _read_required_text(root, MODEL_COMPARISON)
    plan = _read_required_json(root, PREREGISTRATION)
    _read_required_text(root, REGISTRY_SCHEMA)

    if "**Состояние:** `BLOCKED / NOT_TRAINED`" not in card:
        raise ValueError("model card must explicitly remain BLOCKED / NOT_TRAINED")
    if "| Model ID/version | `NOT_TRAINED` |" not in card:
        raise ValueError("model card must identify the model version as NOT_TRAINED")
    if "| Model bundle SHA-256 | `NOT_CREATED` |" not in card:
        raise ValueError("model card must state that no model bundle exists")
    if "**Состояние:** `NOT_RUN / TRAINING_BLOCKED`" not in comparison:
        raise ValueError("model comparison must explicitly remain NOT_RUN / TRAINING_BLOCKED")
    if "`NONE — NO MODEL WAS TRAINED`" not in comparison:
        raise ValueError("model comparison must explicitly state that no model was trained")
    if "| Real GMSC training/evaluation | `BLOCKED` |" not in comparison:
        raise ValueError("model comparison must keep real GMSC training/evaluation BLOCKED")

    combined = f"{card}\n{comparison}"
    false_success_patterns = (
        r"\bMODEL[_ -]?READY\b",
        r"\bACCEPTANCE\s*[:=|]\s*`?PASS\b",
        r"\bACCEPTANCE\s+PASS\b",
        r"\bPRODUCTION[_ -]?READY\b",
    )
    if any(re.search(pattern, combined, re.IGNORECASE) for pattern in false_success_patterns):
        raise ValueError("model reports contain a model-ready or acceptance-success claim")

    if plan.get("plan_id") != "creditshield-gmsc-risk-v1":
        raise ValueError("preregistration plan_id does not match the model reports")
    if plan.get("status") != "PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION":
        raise ValueError("preregistration must retain the current paused status")
    approval = plan.get("approval")
    if not isinstance(approval, dict) or approval.get("training_authorized") is not False:
        raise ValueError("preregistration must explicitly keep training unauthorized")
    policy = plan.get("data_policy")
    if not isinstance(policy, dict) or policy.get("payload_access_status") != (
        "BLOCKED_PENDING_SOURCE_TERMS_AND_ISOLATION"
    ):
        raise ValueError("preregistration must keep dataset payload access blocked")

    count, head = verify_registry(
        registry_path=root / REGISTRY,
        schema_path=root / REGISTRY_SCHEMA,
    )
    if count:
        raise ValueError(
            "experiment registry contains records while current reports claim no trained model; "
            "review registry records before publishing a model status"
        )
    return count, head


def main() -> int:
    try:
        count, head = validate_model_reports()
    except (OSError, PermissionError, ValueError, json.JSONDecodeError) as exc:
        print(f"Model report consistency check FAILED: {exc}")
        return 2
    print("Model reports structurally valid; model status remains NOT_TRAINED/BLOCKED.")
    print(f"experiment_registry_records={count}")
    print(f"experiment_registry_head_sha256={head or 'EMPTY'}")
    print("No model-ready or acceptance PASS conclusion is implied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
