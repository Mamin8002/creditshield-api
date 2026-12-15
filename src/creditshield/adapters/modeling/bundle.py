"""Verify a local GMSC bundle manifest and component hashes.

This command verifies content integrity only. It deliberately refuses to
declare a bundle activatable: signature trust, R07/R08/R14 and V5-09 approvals
belong to a separate external activation workflow that is not yet available.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]

from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import FEATURE_PIPELINE_VERSION, MODEL_FEATURE_KEYS

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = ROOT / "schemas" / "gmsc_model_bundle_manifest.schema.json"


@dataclass(frozen=True, slots=True)
class BundleCheck:
    manifest_sha256: str
    feature_contract_sha256: str
    component_count: int
    component_bytes: int
    activation_status: str


def _canonical_json(payload: Any) -> bytes:
    try:
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("manifest must contain finite canonical JSON values") from exc


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON keys instead of silently accepting the last value."""

    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _verify_component(root: Path, component: dict[str, Any]) -> int:
    relative = Path(component["relative_path"])
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("bundle component path must be a clean relative path")
    candidate = root / relative
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("bundle component path must not contain symbolic links")
    resolved = candidate.resolve(strict=True)
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError("bundle component must be a regular file inside the bundle directory")
    if stat.S_IMODE(resolved.stat().st_mode) & 0o077:
        raise PermissionError("bundle component must not grant group/other access")
    digest, size = _hash_file(resolved)
    if digest != component["sha256"]:
        raise ValueError(f"bundle component SHA-256 mismatch: {component['relative_path']}")
    if size != component["size_bytes"]:
        raise ValueError(f"bundle component size mismatch: {component['relative_path']}")
    return size


def check_bundle_manifest(
    manifest_path: Path,
    *,
    schema_path: Path = SCHEMA_PATH,
) -> BundleCheck:
    """Verify schema, feature contract, signed-payload digest and file hashes."""

    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("bundle manifest must be a regular, non-symlink file")
    if manifest_path.parent.is_symlink():
        raise ValueError("bundle directory must not be a symbolic link")
    if stat.S_IMODE(manifest_path.parent.stat().st_mode) & 0o077:
        raise PermissionError("bundle directory must not grant group/other access")
    if stat.S_IMODE(manifest_path.stat().st_mode) & 0o077:
        raise PermissionError("bundle manifest must not grant group/other access")
    root = manifest_path.parent.resolve(strict=True)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("bundle root must be a non-symlink directory")
    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8"), object_pairs_hook=_strict_object_pairs
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    try:
        validator.validate(manifest)
    except ValidationError as exc:
        raise ValueError(f"bundle manifest fails schema at {list(exc.path)}") from exc

    if manifest["source_feature_keys"] != list(FEATURE_KEYS):
        raise ValueError("bundle raw feature contract differs from the canonical ten-field order")
    if manifest["feature_transform_version"] != FEATURE_PIPELINE_VERSION:
        raise ValueError("bundle feature transform version is not supported by this code")
    if manifest["model_feature_keys"] != list(MODEL_FEATURE_KEYS):
        raise ValueError("bundle model feature order differs from the canonical transformer")
    feature_contract = {
        "feature_transform_version": manifest["feature_transform_version"],
        "source_feature_keys": manifest["source_feature_keys"],
        "model_feature_keys": manifest["model_feature_keys"],
    }
    feature_contract_sha256 = _sha256(_canonical_json(feature_contract))
    if manifest["feature_contract_sha256"] != feature_contract_sha256:
        raise ValueError("bundle feature contract SHA-256 mismatch")

    signed_payload = dict(manifest)
    signature = signed_payload.pop("signature")
    signed_payload_sha256 = _sha256(_canonical_json(signed_payload))
    if signature["signed_payload_sha256"] != signed_payload_sha256:
        raise ValueError("bundle signed-payload SHA-256 mismatch")

    # Never trust a self-asserted signature status as cryptographic proof.
    # This local checker can only verify component bytes, not owner trust roots.
    if signature["status"] != "NOT_SIGNED":
        raise ValueError("signature status requires the external trust-root verifier")
    if manifest["activation_status"] != "BLOCKED":
        raise ValueError("bundle activation is blocked pending external signature/approval checks")
    if manifest["approvals"]["model_owner_r07"] != "PENDING":
        raise ValueError("external Model Owner approval must be handled by the activation workflow")

    total_bytes = 0
    component_count = 0
    components = manifest["components"]
    for name in ("preprocessor", "estimator", "explainer_config", "reference_population_manifest"):
        total_bytes += _verify_component(root, components[name])
        component_count += 1
    calibrator_artifact = components["calibrator"]["artifact"]
    if calibrator_artifact is not None:
        total_bytes += _verify_component(root, calibrator_artifact)
        component_count += 1

    manifest_sha256 = _sha256(_canonical_json(manifest))
    return BundleCheck(
        manifest_sha256=manifest_sha256,
        feature_contract_sha256=feature_contract_sha256,
        component_count=component_count,
        component_bytes=total_bytes,
        activation_status=manifest["activation_status"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = check_bundle_manifest(args.manifest)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"GMSC model bundle rejected: {exc}")
        return 2
    print(f"bundle manifest sha256={result.manifest_sha256}")
    print(f"feature contract sha256={result.feature_contract_sha256}")
    print(f"components={result.component_count}; total_bytes={result.component_bytes}")
    print(f"activation_status={result.activation_status}; external approval is still required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
