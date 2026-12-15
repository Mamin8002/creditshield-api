import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from creditshield.adapters.modeling.bundle import check_bundle_manifest
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import FEATURE_PIPELINE_VERSION, MODEL_FEATURE_KEYS


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _write_component(root: Path, name: str, payload: bytes) -> dict[str, object]:
    path = root / name
    path.write_bytes(payload)
    path.chmod(0o600)
    return {
        "relative_path": name,
        "format": name.rsplit(".", maxsplit=1)[-1],
        "sha256": _sha256(payload),
        "size_bytes": len(payload),
    }


def _manifest(root: Path) -> dict[str, Any]:
    components = {
        "preprocessor": _write_component(root, "preprocessor.json", b"synthetic preprocessor"),
        "estimator": _write_component(root, "estimator.bin", b"synthetic estimator"),
        "calibrator": {"method": "none", "artifact": None},
        "explainer_config": _write_component(root, "explainer.json", b"synthetic explainer"),
        "reference_population_manifest": _write_component(
            root, "reference.json", b"synthetic reference manifest"
        ),
    }
    feature_contract = {
        "feature_transform_version": FEATURE_PIPELINE_VERSION,
        "source_feature_keys": list(FEATURE_KEYS),
        "model_feature_keys": list(MODEL_FEATURE_KEYS),
    }
    payload: dict[str, Any] = {
        "schema_version": "gmsc-model-bundle.v1",
        "model_id": "logistic_regression",
        "model_version": "synthetic-test-fixture",
        "plan_id": "creditshield-gmsc-risk-v1",
        "plan_sha256": "0" * 64,
        "training_commit_sha": "1" * 40,
        "dependency_lock_sha256": "2" * 64,
        "source_archive_sha256": "3" * 64,
        "prepared_pack_sha256": "4" * 64,
        "split_manifest_sha256": "5" * 64,
        "feature_transform_version": FEATURE_PIPELINE_VERSION,
        "source_feature_keys": list(FEATURE_KEYS),
        "model_feature_keys": list(MODEL_FEATURE_KEYS),
        "feature_contract_sha256": _sha256(_canonical(feature_contract)),
        "components": components,
        "reference_population": "development_only",
        "applicability_profile": "GMSC_RESEARCH",
        "approvals": {
            "model_owner_r07": "PENDING",
            "r08_bundle_lifecycle": "NOT_TESTED",
            "r14_provenance": "NOT_TESTED",
            "v5_09_isolation": "NOT_TESTED",
        },
        "signature": {
            "status": "NOT_SIGNED",
            "algorithm": "RSA-SHA256",
            "key_id": None,
            "signed_payload_sha256": "0" * 64,
            "detached_signature_sha256": None,
        },
        "activation_status": "BLOCKED",
    }
    signed_payload = dict(payload)
    signed_payload.pop("signature")
    payload["signature"]["signed_payload_sha256"] = _sha256(_canonical(signed_payload))
    return payload


def test_model_bundle_manifest_schema_and_component_hashes(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_model_bundle_manifest.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(manifest)
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    manifest_path.chmod(0o600)

    result = check_bundle_manifest(manifest_path)

    assert result.component_count == 4
    assert result.activation_status == "BLOCKED"
    assert result.component_bytes > 0


def test_model_bundle_verifier_rejects_tampered_component(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    (root / "estimator.bin").write_bytes(b"tampered estimator")
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    manifest_path.chmod(0o600)

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        check_bundle_manifest(manifest_path)


def test_model_bundle_verifier_rejects_feature_order_mismatch(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    manifest["model_feature_keys"][0], manifest["model_feature_keys"][1] = (
        manifest["model_feature_keys"][1],
        manifest["model_feature_keys"][0],
    )
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    manifest_path.chmod(0o600)

    with pytest.raises(ValueError, match="feature order differs"):
        check_bundle_manifest(manifest_path)


def test_model_bundle_schema_rejects_parent_directory_escape(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    manifest["components"]["estimator"]["relative_path"] = "../outside.bin"
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_model_bundle_manifest.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(manifest)


def test_model_bundle_verifier_refuses_self_asserted_signature_status(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    manifest["signature"]["status"] = "VERIFIED"
    manifest["signature"]["key_id"] = "claimed-trust-key"
    manifest["signature"]["detached_signature_sha256"] = "6" * 64
    payload = dict(manifest)
    payload.pop("signature")
    manifest["signature"]["signed_payload_sha256"] = _sha256(_canonical(payload))
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    manifest_path.chmod(0o600)

    with pytest.raises(ValueError, match="external trust-root verifier"):
        check_bundle_manifest(manifest_path)


def test_model_bundle_verifier_rejects_duplicate_json_object_keys(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    serialized = _canonical(manifest).decode("utf-8")
    serialized = serialized.replace(
        '"model_version":', '"model_version":"shadow", "model_version":', 1
    )
    manifest_path = root / "manifest.json"
    manifest_path.write_text(serialized, encoding="utf-8")
    manifest_path.chmod(0o600)

    with pytest.raises(ValueError, match="duplicate JSON object key: model_version"):
        check_bundle_manifest(manifest_path)


def test_model_bundle_verifier_fails_closed_for_activation_status(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    root.mkdir(mode=0o700)
    manifest = _manifest(root)
    manifest["activation_status"] = "ELIGIBLE_FOR_SEPARATE_ACTIVATION_REVIEW"
    manifest["approvals"] = {
        "model_owner_r07": "APPROVED",
        "r08_bundle_lifecycle": "PASS",
        "r14_provenance": "PASS",
        "v5_09_isolation": "PASS",
    }
    manifest["signature"]["status"] = "VERIFIED"
    manifest["signature"]["key_id"] = "claimed-trust-key"
    manifest["signature"]["detached_signature_sha256"] = "6" * 64
    payload = dict(manifest)
    payload.pop("signature")
    manifest["signature"]["signed_payload_sha256"] = _sha256(_canonical(payload))
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    manifest_path.chmod(0o600)

    with pytest.raises(ValueError, match="external trust-root verifier"):
        check_bundle_manifest(manifest_path)
