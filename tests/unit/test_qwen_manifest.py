from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from creditshield.adapters.qwen.errors import QwenUnavailable
from creditshield.adapters.qwen.manifest import (
    QwenArtifactPin,
    SubprocessQwenArtifactGate,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fixture(
    tmp_path: Path,
    *,
    overrides: dict[str, object] | None = None,
    artifact_overrides: dict[str, object] | None = None,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    model = tmp_path / "Qwen3-1.7B-Q4_K_M.gguf"
    model_bytes = b"synthetic-gguf-fixture"
    model.write_bytes(model_bytes)
    model.chmod(0o600)
    server = tmp_path / "llama-server"
    server.write_bytes(b"synthetic-llama-server-binary")
    server.chmod(0o700)
    verifier = tmp_path / "verify-artifact"
    verifier.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    verifier.chmod(0o700)
    signature = tmp_path / "manifest.sig"
    signature.write_bytes(b"detached-signature-fixture")
    signature.chmod(0o600)

    revision = "a" * 40
    model_sha = _sha(model_bytes)
    server_sha = _sha(server.read_bytes())
    template_sha = "b" * 64
    manifest_doc: dict[str, object] = {
        "schema": "creditshield.qwen-gguf-manifest.v1",
        "artifact": {
            "model_id": "Qwen3-1.7B-Q4_K_M",
            "upstream": "Qwen/Qwen3-1.7B",
            "revision": revision,
            "filename": model.name,
            "sha256": model_sha,
            "size_bytes": len(model_bytes),
            "license": "Apache-2.0",
        },
        "runtime": {
            "llama_cpp_build_id": "llama.cpp-b1234",
            "llama_server_sha256": server_sha,
            "chat_template_sha256": template_sha,
        },
        "signing": {
            "signer_id": "creditshield-model-owner",
            "signer_role": "MODEL_OWNER",
            "key_id": "qwen-model-key-1",
        },
        "authorization": {
            "purpose": "QWEN_CPU_RUNTIME",
            "environment": "LOCAL_QWEN_CPU_RUNTIME",
        },
    }
    if artifact_overrides:
        artifact_doc = manifest_doc["artifact"]
        assert isinstance(artifact_doc, dict)
        artifact_doc.update(artifact_overrides)
    manifest_bytes = json.dumps(manifest_doc, sort_keys=True, separators=(",", ":")).encode()
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(manifest_bytes)
    manifest.chmod(0o600)
    pin = QwenArtifactPin(
        upstream_revision=revision,
        model_sha256=model_sha,
        model_size_bytes=len(model_bytes),
        llama_cpp_build_id="llama.cpp-b1234",
        llama_server_sha256=server_sha,
        chat_template_sha256=template_sha,
        manifest_sha256=_sha(manifest_bytes),
        signature_sha256=_sha(signature.read_bytes()),
        signer_id="creditshield-model-owner",
        signer_role="MODEL_OWNER",
        key_id="qwen-model-key-1",
        verifier_sha256=_sha(verifier.read_bytes()),
    )
    attestation: dict[str, object] = {
        "status": "AUTHORIZED",
        "signature_valid": True,
        "signer_id": pin.signer_id,
        "signer_role": pin.signer_role,
        "key_id": pin.key_id,
        "revoked": False,
        "not_before": "2026-01-01T00:00:00Z",
        "expires_at": "2027-01-01T00:00:00Z",
        "manifest_sha256": pin.manifest_sha256,
        "model_sha256": pin.model_sha256,
        "model_size_bytes": pin.model_size_bytes,
        "llama_cpp_build_id": pin.llama_cpp_build_id,
        "llama_server_sha256": pin.llama_server_sha256,
        "chat_template_sha256": pin.chat_template_sha256,
        "scope": "QWEN_CPU_RUNTIME",
        "environment": "LOCAL_QWEN_CPU_RUNTIME",
        "license": "Apache-2.0",
        "upstream_revision": pin.upstream_revision,
    }
    if overrides:
        attestation.update(overrides)

    def runner(args: list[str], **kwargs: object) -> SimpleNamespace:
        assert args[1] == "verify-qwen-gguf"
        assert kwargs["timeout"] == 15.0
        assert kwargs["env"] == {"LANG": "C", "LC_ALL": "C"}
        return SimpleNamespace(returncode=0, stdout=json.dumps(attestation))

    gate = SubprocessQwenArtifactGate(
        manifest_path=manifest,
        signature_path=signature,
        verifier_path=verifier,
        expected_model_path=model,
        pin=pin,
        runner=runner,
        now=lambda: datetime(2026, 12, 15, tzinfo=UTC),
    )
    return gate, pin, model, server, manifest


def test_signed_manifest_gate_checks_model_runtime_license_and_verifier_attestation(
    tmp_path: Path,
) -> None:
    gate, pin, model, server, _manifest = _fixture(tmp_path)
    gate.assert_authorized()
    gate.assert_artifact_authorized(
        model_path=model.resolve(), expected_sha256=pin.model_sha256, pin=pin
    )
    gate.assert_runtime_authorized(
        server_path=server.resolve(), expected_sha256=pin.llama_server_sha256, pin=pin
    )


@pytest.mark.parametrize(
    "override",
    [
        {"signature_valid": False},
        {"revoked": True},
        {"signer_role": "UNTRUSTED"},
        {"license": "unknown"},
        {"llama_cpp_build_id": "latest"},
        {"scope": "QWEN_CPU_BENCHMARK"},
        {"expires_at": "2026-12-15T00:00:00Z"},
        {"not_before": "2027-01-01T00:00:00Z"},
    ],
)
def test_signed_manifest_gate_rejects_invalid_attestation(
    tmp_path: Path, override: dict[str, object]
) -> None:
    gate, _pin, _model, _server, _manifest = _fixture(tmp_path, overrides=override)
    with pytest.raises(QwenUnavailable):
        gate.assert_authorized()


def test_signed_manifest_gate_rejects_manifest_digest_and_artifact_substitution(
    tmp_path: Path,
) -> None:
    gate, pin, model, server, manifest = _fixture(tmp_path)
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(QwenUnavailable, match="SHA-256 differs"):
        gate.assert_authorized()

    gate, pin, model, server, _manifest = _fixture(tmp_path / "second")
    substitute = tmp_path / "second" / "other.gguf"
    substitute.write_bytes(model.read_bytes())
    substitute.chmod(0o600)
    with pytest.raises(QwenUnavailable, match="path differs"):
        gate.assert_artifact_authorized(
            model_path=substitute, expected_sha256=pin.model_sha256, pin=pin
        )

    server.write_bytes(b"replaced runtime")
    with pytest.raises(QwenUnavailable, match="SHA-256 does not match"):
        gate.assert_runtime_authorized(
            server_path=server, expected_sha256=pin.llama_server_sha256, pin=pin
        )


@pytest.mark.parametrize(
    "artifact_override",
    [
        {"revision": "main"},
        {"license": "unapproved-license"},
        {"model_id": "different-model"},
        {"filename": "different.gguf"},
    ],
)
def test_signed_manifest_gate_rejects_unapproved_provenance_fields(
    tmp_path: Path, artifact_override: dict[str, object]
) -> None:
    gate, _pin, _model, _server, _manifest = _fixture(
        tmp_path, artifact_overrides=artifact_override
    )
    with pytest.raises(QwenUnavailable, match="manifest fields differ"):
        gate.assert_authorized()


def test_artifact_pin_requires_fixed_revision_sha_license_inputs() -> None:
    with pytest.raises(ValueError, match="immutable Git commit SHA"):
        QwenArtifactPin(
            upstream_revision="main",
            model_sha256="a" * 64,
            model_size_bytes=100,
            llama_cpp_build_id="llama.cpp-b1",
            llama_server_sha256="b" * 64,
            chat_template_sha256="c" * 64,
            manifest_sha256="d" * 64,
            signature_sha256="e" * 64,
            signer_id="owner",
            signer_role="MODEL_OWNER",
            key_id="key-1",
            verifier_sha256="f" * 64,
        )

    with pytest.raises(ValueError, match="signer role"):
        QwenArtifactPin(
            upstream_revision="a" * 40,
            model_sha256="a" * 64,
            model_size_bytes=100,
            llama_cpp_build_id="llama.cpp-b1",
            llama_server_sha256="b" * 64,
            chat_template_sha256="c" * 64,
            manifest_sha256="d" * 64,
            signature_sha256="e" * 64,
            signer_id="owner",
            signer_role=[],  # type: ignore[arg-type]
            key_id="key-1",
            verifier_sha256="f" * 64,
        )
