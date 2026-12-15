"""Fail-closed verification contract for a signed Qwen GGUF/runtime manifest."""

from __future__ import annotations

import hashlib
import json
import re
import stat
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

from creditshield.adapters.qwen.errors import QwenUnavailable

_HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{40,64}$")
_TECHNICAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
_MODEL_ID = "Qwen3-1.7B-Q4_K_M"
_UPSTREAM = "Qwen/Qwen3-1.7B"
_MODEL_FILENAME = "Qwen3-1.7B-Q4_K_M.gguf"
_LICENSE = "Apache-2.0"
_SIGNER_ROLES = frozenset({"MODEL_OWNER", "MODEL_SECURITY"})
_MAX_MANIFEST_BYTES = 128 * 1024
_MAX_SIGNATURE_BYTES = 64 * 1024
_MAX_VERIFIER_OUTPUT_BYTES = 32 * 1024
_RUNTIME_SCOPE = "QWEN_CPU_RUNTIME"
_RUNTIME_ENVIRONMENT = "LOCAL_QWEN_CPU_RUNTIME"


@dataclass(frozen=True, slots=True)
class QwenArtifactPin:
    """Immutable values that must match the signed manifest and local binaries."""

    upstream_revision: str
    model_sha256: str
    model_size_bytes: int
    llama_cpp_build_id: str
    llama_server_sha256: str
    chat_template_sha256: str
    manifest_sha256: str
    signature_sha256: str
    signer_id: str
    signer_role: str
    key_id: str
    verifier_sha256: str

    def __post_init__(self) -> None:
        for field_name in (
            "model_sha256",
            "llama_server_sha256",
            "chat_template_sha256",
            "manifest_sha256",
            "signature_sha256",
            "verifier_sha256",
        ):
            if not isinstance(getattr(self, field_name), str) or not _HEX_SHA256.fullmatch(
                getattr(self, field_name)
            ):
                raise ValueError(f"Qwen {field_name} must be a lowercase SHA-256 pin")
        if not isinstance(self.upstream_revision, str) or not _GIT_SHA.fullmatch(
            self.upstream_revision
        ):
            raise ValueError("Qwen upstream revision must be an immutable Git commit SHA")
        if type(self.model_size_bytes) is not int or self.model_size_bytes <= 0:
            raise ValueError("Qwen model size must be a positive integer")
        if (
            not isinstance(self.llama_cpp_build_id, str)
            or not _TECHNICAL_ID.fullmatch(self.llama_cpp_build_id)
            or self.llama_cpp_build_id.lower() in {"main", "master", "latest", "unknown"}
        ):
            raise ValueError("Qwen llama.cpp build must be a fixed technical identifier")
        for field_name in ("signer_id", "key_id"):
            if not isinstance(getattr(self, field_name), str) or not _TECHNICAL_ID.fullmatch(
                getattr(self, field_name)
            ):
                raise ValueError(f"Qwen {field_name} is invalid")
        if not isinstance(self.signer_role, str) or self.signer_role not in _SIGNER_ROLES:
            raise ValueError("Qwen manifest signer role is not trusted")


class QwenArtifactAuthorizationGate(Protocol):
    """Authorization gate backed by a separately trusted signature verifier."""

    def assert_authorized(self) -> None: ...

    def assert_artifact_authorized(
        self, *, model_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None: ...

    def assert_runtime_authorized(
        self, *, server_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None: ...


class SubprocessQwenArtifactGate:
    """Verify a detached signature through a hash-pinned external trust-root tool.

    The verifier must validate signer authority, signature scope, expiry and
    revocation against trust roots managed outside this application process.
    This adapter never downloads artifacts and has no built-in trust roots.
    """

    def __init__(
        self,
        *,
        manifest_path: Path,
        signature_path: Path,
        verifier_path: Path,
        expected_model_path: Path,
        pin: QwenArtifactPin,
        runner: Callable[..., Any] = subprocess.run,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._manifest_path = manifest_path
        self._signature_path = signature_path
        self._verifier_path = verifier_path
        self._model_path = expected_model_path
        self._pin = pin
        self._runner = runner
        self._now = now

    def assert_authorized(self) -> None:
        manifest_path, manifest_raw = _read_pinned_file(
            self._manifest_path, _MAX_MANIFEST_BYTES, self._pin.manifest_sha256
        )
        signature_path, signature_raw = _read_pinned_file(
            self._signature_path, _MAX_SIGNATURE_BYTES, self._pin.signature_sha256
        )
        if not signature_raw:
            raise QwenUnavailable("Qwen detached signature is empty")
        verifier_path, _ = _read_pinned_file(
            self._verifier_path, 64 * 1024 * 1024, self._pin.verifier_sha256, executable=True
        )
        _validate_manifest_document(manifest_raw, self._pin)
        try:
            result = self._runner(
                [
                    str(verifier_path),
                    "verify-qwen-gguf",
                    "--manifest",
                    str(manifest_path),
                    "--signature",
                    str(signature_path),
                    "--expected-signer-id",
                    self._pin.signer_id,
                    "--expected-manifest-sha256",
                    self._pin.manifest_sha256,
                    "--expected-signature-sha256",
                    self._pin.signature_sha256,
                    "--expected-model-sha256",
                    self._pin.model_sha256,
                    "--expected-model-size-bytes",
                    str(self._pin.model_size_bytes),
                    "--expected-llama-build-id",
                    self._pin.llama_cpp_build_id,
                    "--expected-llama-server-sha256",
                    self._pin.llama_server_sha256,
                    "--expected-chat-template-sha256",
                    self._pin.chat_template_sha256,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=15.0,
                env={"LANG": "C", "LC_ALL": "C"},
                close_fds=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise QwenUnavailable("trusted Qwen manifest verifier could not run") from exc
        stdout = getattr(result, "stdout", None)
        if getattr(result, "returncode", 1) != 0 or not isinstance(stdout, str):
            raise QwenUnavailable("trusted Qwen manifest verifier rejected the signature")
        try:
            encoded = stdout.encode("utf-8", errors="strict")
            if not encoded or len(encoded) > _MAX_VERIFIER_OUTPUT_BYTES:
                raise ValueError("verifier output is empty or oversized")
            attestation = json.loads(
                stdout,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite,
            )
        except (UnicodeEncodeError, json.JSONDecodeError, ValueError) as exc:
            raise QwenUnavailable("trusted Qwen verifier attestation is invalid") from exc
        if not isinstance(attestation, dict):
            raise QwenUnavailable("trusted Qwen verifier attestation must be an object")
        _validate_attestation(cast(dict[str, object], attestation), self._pin, self._now())

    def assert_artifact_authorized(
        self, *, model_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None:
        if pin != self._pin or expected_sha256 != pin.model_sha256:
            raise QwenUnavailable("Qwen model path or digest differs from its signed pin")
        resolved = _regular_file(model_path)
        if resolved != self._model_path.resolve(strict=True):
            raise QwenUnavailable("Qwen model path differs from the authorized manifest path")
        if resolved.name != _MODEL_FILENAME or resolved.stat().st_size != pin.model_size_bytes:
            raise QwenUnavailable("Qwen model filename or size differs from the signed manifest")

    def assert_runtime_authorized(
        self, *, server_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None:
        if pin != self._pin or expected_sha256 != pin.llama_server_sha256:
            raise QwenUnavailable("llama.cpp binary differs from its signed runtime pin")
        resolved = _regular_file(server_path, executable=True)
        if _sha256_file(resolved) != pin.llama_server_sha256:
            raise QwenUnavailable("llama-server SHA-256 does not match the signed runtime pin")


def sha256_file(path: Path) -> str:
    """Return a file SHA-256 without following a symbolic link."""

    return _sha256_file(_regular_file(path))


def _read_pinned_file(
    path: Path, maximum_bytes: int, expected_sha256: str, *, executable: bool = False
) -> tuple[Path, bytes]:
    resolved = _regular_file(path, executable=executable)
    if resolved.stat().st_size > maximum_bytes:
        raise QwenUnavailable("Qwen trust input exceeds its configured size limit")
    try:
        with resolved.open("rb") as stream:
            raw = stream.read(maximum_bytes + 1)
    except OSError as exc:
        raise QwenUnavailable("Qwen trust input could not be read") from exc
    if len(raw) > maximum_bytes:
        raise QwenUnavailable("Qwen trust input exceeds its configured size limit")
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise QwenUnavailable("Qwen trust input SHA-256 differs from its pin")
    return resolved, raw


def _regular_file(path: Path, *, executable: bool = False) -> Path:
    try:
        if path.is_symlink() or not path.is_file():
            raise QwenUnavailable("Qwen trust input must be a regular non-symlink file")
        resolved = path.resolve(strict=True)
        mode = resolved.stat().st_mode
        if not stat.S_ISREG(mode) or mode & 0o022:
            raise QwenUnavailable("Qwen trust input permissions are unsafe")
        if executable and not mode & 0o111:
            raise QwenUnavailable("Qwen trust verifier is not executable")
        return resolved
    except QwenUnavailable:
        raise
    except OSError as exc:
        raise QwenUnavailable("Qwen trust input is unavailable") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise QwenUnavailable("Qwen pinned file could not be hashed") from exc
    return digest.hexdigest()


def _validate_manifest_document(raw: bytes, pin: QwenArtifactPin) -> None:
    try:
        document = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
        raise QwenUnavailable("Qwen signed manifest JSON is invalid") from exc
    if not isinstance(document, dict) or set(document) != {
        "schema",
        "artifact",
        "runtime",
        "signing",
        "authorization",
    }:
        raise QwenUnavailable("Qwen signed manifest schema is invalid")
    artifact = document.get("artifact")
    runtime = document.get("runtime")
    signing = document.get("signing")
    authorization = document.get("authorization")
    if (
        document.get("schema") != "creditshield.qwen-gguf-manifest.v1"
        or not isinstance(artifact, dict)
        or set(artifact)
        != {"model_id", "upstream", "revision", "filename", "sha256", "size_bytes", "license"}
        or not isinstance(runtime, dict)
        or set(runtime) != {"llama_cpp_build_id", "llama_server_sha256", "chat_template_sha256"}
        or not isinstance(signing, dict)
        or set(signing) != {"signer_id", "signer_role", "key_id"}
        or not isinstance(authorization, dict)
        or set(authorization) != {"purpose", "environment"}
    ):
        raise QwenUnavailable("Qwen signed manifest schema is invalid")
    expected_artifact = {
        "model_id": _MODEL_ID,
        "upstream": _UPSTREAM,
        "revision": pin.upstream_revision,
        "filename": _MODEL_FILENAME,
        "sha256": pin.model_sha256,
        "size_bytes": pin.model_size_bytes,
        "license": _LICENSE,
    }
    expected_runtime = {
        "llama_cpp_build_id": pin.llama_cpp_build_id,
        "llama_server_sha256": pin.llama_server_sha256,
        "chat_template_sha256": pin.chat_template_sha256,
    }
    expected_signing = {
        "signer_id": pin.signer_id,
        "signer_role": pin.signer_role,
        "key_id": pin.key_id,
    }
    if (
        artifact != expected_artifact
        or runtime != expected_runtime
        or signing != expected_signing
        or authorization != {"purpose": _RUNTIME_SCOPE, "environment": _RUNTIME_ENVIRONMENT}
    ):
        raise QwenUnavailable("Qwen manifest fields differ from the approved fixed pins")


def _validate_attestation(
    attestation: Mapping[str, object], pin: QwenArtifactPin, now: datetime
) -> None:
    required = {
        "status",
        "signature_valid",
        "signer_id",
        "signer_role",
        "key_id",
        "revoked",
        "not_before",
        "expires_at",
        "manifest_sha256",
        "model_sha256",
        "model_size_bytes",
        "llama_cpp_build_id",
        "llama_server_sha256",
        "chat_template_sha256",
        "scope",
        "environment",
        "license",
        "upstream_revision",
    }
    if set(attestation) != required:
        raise QwenUnavailable("Qwen verifier attestation schema is invalid")
    expected = {
        "signer_id": pin.signer_id,
        "signer_role": pin.signer_role,
        "key_id": pin.key_id,
        "manifest_sha256": pin.manifest_sha256,
        "model_sha256": pin.model_sha256,
        "model_size_bytes": pin.model_size_bytes,
        "llama_cpp_build_id": pin.llama_cpp_build_id,
        "llama_server_sha256": pin.llama_server_sha256,
        "chat_template_sha256": pin.chat_template_sha256,
        "scope": _RUNTIME_SCOPE,
        "environment": _RUNTIME_ENVIRONMENT,
        "license": _LICENSE,
        "upstream_revision": pin.upstream_revision,
    }
    if (
        attestation.get("status") != "AUTHORIZED"
        or attestation.get("signature_valid") is not True
        or attestation.get("revoked") is not False
        or any(attestation.get(name) != value for name, value in expected.items())
    ):
        raise QwenUnavailable("Qwen signature, signer, runtime or provenance is not authorized")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise QwenUnavailable("Qwen authorization clock must be timezone-aware")
    not_before = _timestamp(attestation.get("not_before"))
    expires_at = _timestamp(attestation.get("expires_at"))
    current = now.astimezone(UTC)
    if not_before > current or expires_at <= current or expires_at <= not_before:
        raise QwenUnavailable("Qwen signed authorization is not currently valid")


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise QwenUnavailable("Qwen authorization timestamp is invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise QwenUnavailable("Qwen authorization timestamp is invalid") from exc
    if parsed.tzinfo is None:
        raise QwenUnavailable("Qwen authorization timestamp must include a timezone")
    return parsed.astimezone(UTC)


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object keys are forbidden")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> None:
    raise ValueError(f"non-finite JSON value is forbidden: {value}")
