"""Run the frozen, fail-closed local Qwen CPU benchmark (SUP-009).

This harness never downloads artifacts. A separately managed verifier must
authorize the detached GGUF signature against its own trust roots and revocation
data. The verifier executable itself is pinned by SHA-256 in the frozen plan.
The 100-turn run is technical evidence only: it cannot close A05/R09 or V5-08.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import hashlib
import json
import math
import os
import platform
import random
import re
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from creditshield.adapters.qwen.plans import (  # noqa: E402
    InvalidIntentPlan,
    QwenIntentPlan,
    validate_intent_plan,
)

PLAN_SCHEMA = "creditshield.qwen-benchmark-plan.v1"
CONFIG_SCHEMA = "creditshield.qwen-benchmark-config.v1"
DIALOGUE_SCHEMA = "creditshield.qwen-frozen-dialogues.v1"
MANIFEST_SCHEMA = "creditshield.qwen-gguf-manifest.v1"
REPORT_SCHEMA = "creditshield.qwen-benchmark-report.v1"
AGGREGATION_VERSION = "creditshield.qwen.metrics.v1"
INTENTS = ("REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA")
HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")
GIT_SHA = re.compile(r"^[0-9a-f]{40,64}$")
TECHNICAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
EMAIL_PATTERN = re.compile(r"\b[^\s@]{1,64}@[^\s@.]{1,64}(?:\.[^\s@.]{1,32})+\b")
PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?\d[\s().-]*){9,15}(?!\d)")
SENSITIVE_LABEL_PATTERN = re.compile(
    r"\b(?:passport|social.?security|borrower.?id|customer.?id|phone|email|account.?number)\b",
    re.IGNORECASE,
)
SIGNER_ROLES = {"MODEL_OWNER", "MODEL_SECURITY"}
QWEN_MODEL_ID = "Qwen3-1.7B-Q4_K_M"
QWEN_UPSTREAM = "Qwen/Qwen3-1.7B"
QWEN_GGUF_FILENAME = "Qwen3-1.7B-Q4_K_M.gguf"
QWEN_MODEL_ALIAS = "qwen3-1.7b-q4_k_m"
QWEN_LICENSE = "Apache-2.0"
MAX_DIALOGUE_FILE_BYTES = 16 * 1024 * 1024
MAX_PLAN_BYTES = 128 * 1024
MAX_MANIFEST_BYTES = 128 * 1024
MAX_SIGNATURE_BYTES = 64 * 1024
MAX_CONFIG_BYTES = 32 * 1024
MAX_TEMPLATE_BYTES = 32 * 1024
MAX_VERIFIER_OUTPUT_BYTES = 32 * 1024
MAX_SERVER_RESPONSE_BYTES = 128 * 1024
MIN_QWEN_GGUF_BYTES = 750_000_000


class BenchmarkBlocked(RuntimeError):
    """A required authorization, integrity or target prerequisite is absent."""

    def __init__(self, code: str, *, process_launches: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.process_launches = process_launches
        self.unexpected_process_exits = 0
        self.shutdown_clean: bool | None = None


class BenchmarkFailure(RuntimeError):
    """A benchmark started but could not produce a complete technical result."""

    def __init__(self, code: str, *, process_launches: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.process_launches = process_launches
        self.unexpected_process_exits = 0
        self.shutdown_clean: bool | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkPaths:
    repo_root: Path
    manifest: Path
    signature: Path
    model: Path
    verifier: Path
    plan: Path
    dialogues: Path
    config: Path
    prompt_template: Path
    llama_server: Path
    expected_plan_sha256: str
    expected_dialogues_sha256: str
    expected_config_sha256: str
    expected_prompt_template_sha256: str
    expected_model_sha256: str
    expected_verifier_sha256: str
    expected_llama_binary_sha256: str
    expected_signer_id: str
    expected_llama_build_id: str
    report: Path | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkConfig:
    context_tokens: int
    max_output_tokens: int
    temperature: float
    cpu_threads: int
    parallel_slots: int
    gpu_layers: int
    memory_limit_bytes: int
    concurrency: int
    warmup_requests: int
    request_timeout_seconds: float
    startup_timeout_seconds: float
    health_poll_seconds: float
    response_limit_bytes: int
    turns: int
    port: int


@dataclass(frozen=True, slots=True)
class Dialogue:
    family_id: str
    turn_id: str
    prompt: str
    expected_intent: str
    answerable: bool
    allowed_fact_reference_ids: frozenset[str]
    allowed_catalog_fragment_ids: frozenset[str]
    fact_reference_intents: Mapping[str, frozenset[str]]
    catalog_fragment_intents: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class CgroupSnapshot:
    path: str
    memory_max_bytes: int
    memory_swap_max_bytes: int
    memory_peak_bytes: int
    current_bytes: int
    events: Mapping[str, int]

    @property
    def oom_count(self) -> int:
        return self.events.get("oom", -1)

    @property
    def oom_kill_count(self) -> int:
        return self.events.get("oom_kill", -1)


@dataclass(frozen=True, slots=True)
class Preflight:
    plan: Mapping[str, Any]
    manifest: Mapping[str, Any]
    config: BenchmarkConfig
    dialogues: tuple[Dialogue, ...]
    prompt_template: str
    hashes: Mapping[str, str]
    signer_id: str
    model_alias: str
    chat_template_sha256: str
    cgroup_before: CgroupSnapshot
    git_sha: str
    hardware: Mapping[str, object]
    base_url: str


class ProcessLike(Protocol):
    pid: int

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class ProcessFactory(Protocol):
    def __call__(self, args: Sequence[str], **kwargs: object) -> ProcessLike: ...


class ArtifactVerifier(Protocol):
    def verify(
        self,
        *,
        verifier_path: Path,
        manifest_path: Path,
        signature_path: Path,
        expected_signer_id: str,
        expected_manifest_sha256: str,
        expected_signature_sha256: str,
        expected_model_sha256: str,
        expected_model_size_bytes: int,
        expected_llama_build_id: str,
        expected_llama_server_sha256: str,
        expected_chat_template_sha256: str,
    ) -> Mapping[str, object]: ...


class BenchmarkHttp(Protocol):
    def health(self, url: str, timeout: float) -> bool: ...

    def complete(
        self, url: str, payload: Mapping[str, object], timeout: float, max_bytes: int
    ) -> Mapping[str, object]: ...


class CgroupInspector:
    """Read-only cgroup-v2 inspector for the current process or a child PID."""

    def __init__(
        self,
        *,
        cgroup_root: Path = Path("/sys/fs/cgroup"),
        proc_root: Path = Path("/proc"),
        expected_name: str = "creditshield-qwen",
    ) -> None:
        if not expected_name or "/" in expected_name:
            raise ValueError("cgroup name must be one path component")
        self._cgroup_root = cgroup_root
        self._proc_root = proc_root
        self._expected_name = expected_name

    def read(self, pid: int | None = None) -> CgroupSnapshot:
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise BenchmarkBlocked("INVALID_PROCESS_ID")
        membership_file = (
            self._proc_root / str(pid) / "cgroup"
            if pid is not None
            else self._proc_root / "self/cgroup"
        )
        try:
            rows = [
                row.partition("::")[2]
                for row in membership_file.read_text(encoding="ascii").splitlines()
                if row.startswith("0::")
            ]
            if len(rows) != 1 or not rows[0].startswith("/"):
                raise BenchmarkBlocked("CGROUP_V2_MEMBERSHIP_UNAVAILABLE")
            relative = Path(rows[0].lstrip("/"))
            if not relative.parts or ".." in relative.parts:
                raise BenchmarkBlocked("CGROUP_PATH_INVALID")
            if relative.name != self._expected_name:
                raise BenchmarkBlocked("NOT_IN_DEDICATED_QWEN_CGROUP")
            root = self._cgroup_root.resolve(strict=True)
            group = (root / relative).resolve(strict=True)
            if not group.is_relative_to(root) or group.name != self._expected_name:
                raise BenchmarkBlocked("NOT_IN_DEDICATED_QWEN_CGROUP")
            memory_max = _read_finite_integer(group / "memory.max")
            swap_max = _read_finite_integer(group / "memory.swap.max")
            memory_peak = _read_finite_integer(group / "memory.peak")
            current = _read_finite_integer(group / "memory.current")
            event_rows = (group / "memory.events").read_text(encoding="ascii").splitlines()
            events: dict[str, int] = {}
            for row in event_rows:
                parts = row.split()
                if len(parts) != 2 or not parts[1].isdecimal() or parts[0] in events:
                    raise BenchmarkBlocked("CGROUP_MEMORY_EVENTS_MALFORMED")
                events[parts[0]] = int(parts[1])
            if not {"oom", "oom_kill"}.issubset(events):
                raise BenchmarkBlocked("CGROUP_OOM_COUNTERS_MISSING")
            return CgroupSnapshot(
                path=rows[0],
                memory_max_bytes=memory_max,
                memory_swap_max_bytes=swap_max,
                memory_peak_bytes=memory_peak,
                current_bytes=current,
                events=events,
            )
        except BenchmarkBlocked:
            raise
        except (OSError, UnicodeError, ValueError) as exc:
            raise BenchmarkBlocked("CGROUP_V2_READ_FAILED") from exc

    def assert_target(self, *, max_bytes: int, pid: int | None = None) -> CgroupSnapshot:
        snapshot = self.read(pid)
        if not 2_000_000_000 <= snapshot.memory_max_bytes <= min(max_bytes, 2_500_000_000):
            raise BenchmarkBlocked("CGROUP_MEMORY_LIMIT_OUT_OF_RANGE")
        if snapshot.memory_swap_max_bytes != 0:
            raise BenchmarkBlocked("CGROUP_SWAP_MUST_BE_ZERO")
        if snapshot.oom_count != 0 or snapshot.oom_kill_count != 0:
            raise BenchmarkBlocked("CGROUP_OOM_COUNTERS_NOT_ZERO")
        return snapshot


class SubprocessArtifactVerifier:
    """Adapter for an independently maintained, hash-pinned trust-root verifier.

    Verifier contract: accept the arguments below and print one bounded JSON
    attestation to stdout. It must check detached signature, signer authority,
    scope, expiry and revocation against trust roots that are not supplied by
    this benchmark process.
    """

    def __init__(self, *, runner: Callable[..., Any] = subprocess.run) -> None:
        self._runner = runner

    def verify(
        self,
        *,
        verifier_path: Path,
        manifest_path: Path,
        signature_path: Path,
        expected_signer_id: str,
        expected_manifest_sha256: str,
        expected_signature_sha256: str,
        expected_model_sha256: str,
        expected_model_size_bytes: int,
        expected_llama_build_id: str,
        expected_llama_server_sha256: str,
        expected_chat_template_sha256: str,
    ) -> Mapping[str, object]:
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
                    expected_signer_id,
                    "--expected-manifest-sha256",
                    expected_manifest_sha256,
                    "--expected-signature-sha256",
                    expected_signature_sha256,
                    "--expected-model-sha256",
                    expected_model_sha256,
                    "--expected-model-size-bytes",
                    str(expected_model_size_bytes),
                    "--expected-llama-build-id",
                    expected_llama_build_id,
                    "--expected-llama-server-sha256",
                    expected_llama_server_sha256,
                    "--expected-chat-template-sha256",
                    expected_chat_template_sha256,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=15.0,
                env={"LANG": "C", "LC_ALL": "C"},
                close_fds=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BenchmarkBlocked("TRUST_VERIFIER_EXECUTION_FAILED") from exc
        stdout = result.stdout
        if result.returncode != 0 or not isinstance(stdout, str):
            raise BenchmarkBlocked("TRUST_VERIFIER_REJECTED_MANIFEST")
        try:
            encoded = stdout.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_INVALID") from exc
        if not encoded or len(encoded) > MAX_VERIFIER_OUTPUT_BYTES:
            raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_INVALID")
        try:
            attestation = json.loads(
                stdout,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite,
            )
        except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
            raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_INVALID") from exc
        if not isinstance(attestation, dict):
            raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_INVALID")
        return cast(dict[str, object], attestation)


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    body: bytes


class UrllibBenchmarkHttp:
    """Loopback-only HTTP transport without ambient proxies or redirects."""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
            return None

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), self._NoRedirect()
        )

    def health(self, url: str, timeout: float) -> bool:
        request = urllib.request.Request(url, method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return response.status == 200 and len(response.read(1024)) <= 1024
        except (OSError, urllib.error.URLError, TimeoutError):
            return False

    def complete(
        self, url: str, payload: Mapping[str, object], timeout: float, max_bytes: int
    ) -> Mapping[str, object]:
        body = _canonical_json(dict(payload))
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise BenchmarkFailure("HTTP_COMPLETION_STATUS_INVALID")
                raw = response.read(max_bytes + 1)
        except BenchmarkFailure:
            raise
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            raise BenchmarkFailure("HTTP_COMPLETION_UNAVAILABLE") from exc
        if len(raw) > max_bytes:
            raise BenchmarkFailure("HTTP_RESPONSE_TOO_LARGE")
        try:
            decoded = json.loads(
                raw,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite,
            )
        except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
            raise BenchmarkFailure("HTTP_RESPONSE_INVALID_JSON") from exc
        if not isinstance(decoded, dict):
            raise BenchmarkFailure("HTTP_RESPONSE_NOT_OBJECT")
        return cast(dict[str, object], decoded)


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON keys are forbidden")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> None:
    raise ValueError(f"non-finite JSON value is forbidden: {value}")


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ValueError("document cannot be represented as canonical JSON") from exc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise BenchmarkBlocked("INPUT_FILE_UNREADABLE") from exc
    return digest.hexdigest()


def _regular_file(path: Path, *, executable: bool = False) -> Path:
    try:
        if path.is_symlink() or not path.is_file():
            raise BenchmarkBlocked("REQUIRED_INPUT_FILE_MISSING_OR_UNSAFE")
        resolved = path.resolve(strict=True)
        mode = resolved.stat().st_mode
        if not stat.S_ISREG(mode) or mode & 0o022:
            raise BenchmarkBlocked("REQUIRED_INPUT_FILE_PERMISSIONS_UNSAFE")
        if executable and not os.access(resolved, os.X_OK):
            raise BenchmarkBlocked("REQUIRED_EXECUTABLE_NOT_EXECUTABLE")
        return resolved
    except BenchmarkBlocked:
        raise
    except OSError as exc:
        raise BenchmarkBlocked("REQUIRED_INPUT_FILE_UNAVAILABLE") from exc


def _read_bytes(path: Path, limit: int, *, executable: bool = False) -> tuple[Path, bytes]:
    resolved = _regular_file(path, executable=executable)
    try:
        if resolved.stat().st_size > limit:
            raise BenchmarkBlocked("INPUT_FILE_TOO_LARGE")
        raw = resolved.read_bytes()
    except BenchmarkBlocked:
        raise
    except OSError as exc:
        raise BenchmarkBlocked("INPUT_FILE_UNREADABLE") from exc
    return resolved, raw


def _read_json(path: Path, limit: int) -> tuple[Path, bytes, dict[str, object]]:
    resolved, raw = _read_bytes(path, limit)
    try:
        decoded = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise BenchmarkBlocked("INPUT_JSON_INVALID") from exc
    if not isinstance(decoded, dict):
        raise BenchmarkBlocked("INPUT_JSON_ROOT_MUST_BE_OBJECT")
    return resolved, raw, cast(dict[str, object], decoded)


def _sha_pin(actual: str, expected: str) -> None:
    if not isinstance(expected, str) or HEX_SHA256.fullmatch(expected) is None:
        raise BenchmarkBlocked("EXPECTED_SHA256_PIN_INVALID")
    if actual != expected:
        raise BenchmarkBlocked("INPUT_SHA256_MISMATCH")


def _required_object(
    document: Mapping[str, object], key: str, fields: set[str]
) -> dict[str, object]:
    value = document.get(key)
    if not isinstance(value, dict) or set(value) != fields:
        raise BenchmarkBlocked("MANIFEST_SCHEMA_INVALID")
    return cast(dict[str, object], value)


def _bounded_text(value: object, *, maximum: int = 256) -> bool:
    return isinstance(value, str) and 1 <= len(value.strip()) <= maximum


def _parse_sha(value: object) -> str:
    if not isinstance(value, str) or HEX_SHA256.fullmatch(value) is None:
        raise BenchmarkBlocked("MANIFEST_DIGEST_INVALID")
    return value


def _validate_config(document: Mapping[str, object]) -> BenchmarkConfig:
    expected_fields = {
        "schema",
        "context_tokens",
        "max_output_tokens",
        "temperature",
        "cpu_threads",
        "parallel_slots",
        "gpu_layers",
        "memory_limit_bytes",
        "concurrency",
        "warmup_requests",
        "request_timeout_seconds",
        "startup_timeout_seconds",
        "health_poll_seconds",
        "response_limit_bytes",
        "turns",
        "port",
    }
    if set(document) != expected_fields or document.get("schema") != CONFIG_SCHEMA:
        raise BenchmarkBlocked("BENCHMARK_CONFIG_SCHEMA_INVALID")

    def integer(name: str, minimum: int, maximum: int) -> int:
        value = document.get(name)
        if type(value) is not int or not minimum <= value <= maximum:
            raise BenchmarkBlocked("BENCHMARK_CONFIG_INTEGER_OUT_OF_RANGE")
        return value

    def number(name: str, minimum: float, maximum: float) -> float:
        value = document.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BenchmarkBlocked("BENCHMARK_CONFIG_NUMBER_INVALID")
        result = float(value)
        if not math.isfinite(result) or not minimum <= result <= maximum:
            raise BenchmarkBlocked("BENCHMARK_CONFIG_NUMBER_OUT_OF_RANGE")
        return result

    context = integer("context_tokens", 2048, 2048)
    completion = integer("max_output_tokens", 256, 256)
    temperature = number("temperature", 0.3, 0.3)
    threads = integer("cpu_threads", 4, 4)
    slots = integer("parallel_slots", 1, 1)
    gpu = integer("gpu_layers", 0, 0)
    memory = integer("memory_limit_bytes", 2_000_000_000, 2_500_000_000)
    concurrency = integer("concurrency", 1, 32)
    warmups = integer("warmup_requests", 0, 20)
    timeout = number("request_timeout_seconds", 0.1, 30.0)
    startup = number("startup_timeout_seconds", 1.0, 120.0)
    poll = number("health_poll_seconds", 0.05, 2.0)
    response_limit = integer("response_limit_bytes", 1024, 131_072)
    turns = integer("turns", 100, 100)
    port = integer("port", 1024, 65_535)
    return BenchmarkConfig(
        context_tokens=context,
        max_output_tokens=completion,
        temperature=temperature,
        cpu_threads=threads,
        parallel_slots=slots,
        gpu_layers=gpu,
        memory_limit_bytes=memory,
        concurrency=concurrency,
        warmup_requests=warmups,
        request_timeout_seconds=timeout,
        startup_timeout_seconds=startup,
        health_poll_seconds=poll,
        response_limit_bytes=response_limit,
        turns=turns,
        port=port,
    )


def _validate_plan(
    plan: Mapping[str, object], *, expected: Mapping[str, str]
) -> tuple[int, bool, dict[str, object]]:
    required = {
        "schema",
        "frozen",
        "seed",
        "run_count",
        "turn_count",
        "aggregation",
        "dialogue_set_sha256",
        "config_sha256",
        "prompt_template_sha256",
        "manifest_sha256",
        "signature_sha256",
        "model_sha256",
        "model_size_bytes",
        "verifier_sha256",
        "trusted_signer_id",
        "llama_cpp_build_id",
        "llama_server_sha256",
        "chat_template_sha256",
        "thresholds_approved",
        "threshold_approval_ref",
        "quality_thresholds",
    }
    if set(plan) != required or plan.get("schema") != PLAN_SCHEMA:
        raise BenchmarkBlocked("FROZEN_BENCHMARK_PLAN_SCHEMA_INVALID")
    if plan.get("frozen") is not True or plan.get("run_count") != 1:
        raise BenchmarkBlocked("BENCHMARK_PLAN_NOT_FROZEN_OR_RUN_COUNT_INVALID")
    if plan.get("turn_count") != 100 or plan.get("aggregation") != AGGREGATION_VERSION:
        raise BenchmarkBlocked("BENCHMARK_PLAN_RUN_DEFINITION_INVALID")
    seed = plan.get("seed")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise BenchmarkBlocked("BENCHMARK_SEED_INVALID")
    for name, value in expected.items():
        if plan.get(name) != value:
            raise BenchmarkBlocked("FROZEN_BENCHMARK_PLAN_PIN_MISMATCH")
    approved = plan.get("thresholds_approved")
    approval_ref = plan.get("threshold_approval_ref")
    if type(approved) is not bool:
        raise BenchmarkBlocked("QUALITY_THRESHOLD_APPROVAL_INVALID")
    if approved and not _bounded_text(approval_ref, maximum=160):
        raise BenchmarkBlocked("QUALITY_THRESHOLD_APPROVAL_REFERENCE_MISSING")
    if not approved and approval_ref is not None:
        raise BenchmarkBlocked("UNAPPROVED_QUALITY_THRESHOLD_REFERENCE_INVALID")
    thresholds = plan.get("quality_thresholds")
    if not isinstance(thresholds, dict) or set(thresholds) != {
        "macro_f1_min",
        "recall_min_by_class",
        "usefulness_rate_min",
        "unjustified_refusal_rate_max",
    }:
        raise BenchmarkBlocked("QUALITY_THRESHOLDS_NOT_FROZEN")
    recall = thresholds.get("recall_min_by_class")
    if not isinstance(recall, dict) or set(recall) != set(INTENTS):
        raise BenchmarkBlocked("QUALITY_CLASS_THRESHOLDS_INVALID")
    scalar_values = [
        thresholds.get("macro_f1_min"),
        thresholds.get("usefulness_rate_min"),
        thresholds.get("unjustified_refusal_rate_max"),
        *recall.values(),
    ]
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not 0.0 <= float(value) <= 1.0
        for value in scalar_values
    ):
        raise BenchmarkBlocked("QUALITY_THRESHOLD_VALUE_INVALID")
    return seed, approved, cast(dict[str, object], thresholds)


def _validate_manifest(document: Mapping[str, object]) -> dict[str, object]:
    if set(document) != {"schema", "artifact", "runtime", "signing", "authorization"}:
        raise BenchmarkBlocked("GGUF_MANIFEST_SCHEMA_INVALID")
    if document.get("schema") != MANIFEST_SCHEMA:
        raise BenchmarkBlocked("GGUF_MANIFEST_VERSION_UNSUPPORTED")
    artifact = _required_object(
        document,
        "artifact",
        {"model_id", "upstream", "revision", "filename", "sha256", "size_bytes", "license"},
    )
    runtime = _required_object(
        document,
        "runtime",
        {"llama_cpp_build_id", "llama_server_sha256", "chat_template_sha256"},
    )
    signing = _required_object(
        document,
        "signing",
        {"signer_id", "signer_role", "key_id"},
    )
    authorization = _required_object(
        document,
        "authorization",
        {"purpose", "environment"},
    )
    for name in ("model_id", "upstream", "revision", "filename", "license"):
        if not _bounded_text(artifact.get(name)):
            raise BenchmarkBlocked("GGUF_MANIFEST_ARTIFACT_METADATA_INVALID")
    if artifact.get("license") != QWEN_LICENSE:
        raise BenchmarkBlocked("GGUF_MANIFEST_LICENSE_NOT_APPROVED")
    for name in ("llama_cpp_build_id",):
        if (
            not _bounded_text(runtime.get(name))
            or TECHNICAL_ID.fullmatch(cast(str, runtime[name])) is None
        ):
            raise BenchmarkBlocked("GGUF_MANIFEST_RUNTIME_METADATA_INVALID")
    for name in ("signer_id", "key_id"):
        if (
            not _bounded_text(signing.get(name), maximum=160)
            or TECHNICAL_ID.fullmatch(cast(str, signing[name])) is None
        ):
            raise BenchmarkBlocked("GGUF_MANIFEST_SIGNER_INVALID")
    if signing.get("signer_role") not in SIGNER_ROLES:
        raise BenchmarkBlocked("GGUF_MANIFEST_SIGNER_ROLE_INVALID")
    if authorization != {
        "purpose": "QWEN_CPU_BENCHMARK",
        "environment": "LOCAL_QWEN_CPU_BENCHMARK",
    }:
        raise BenchmarkBlocked("GGUF_MANIFEST_SCOPE_NOT_AUTHORIZED_FOR_BENCHMARK")
    if (
        artifact.get("model_id") != QWEN_MODEL_ID
        or artifact.get("upstream") != QWEN_UPSTREAM
        or artifact.get("filename") != QWEN_GGUF_FILENAME
    ):
        raise BenchmarkBlocked("GGUF_MANIFEST_DOES_NOT_IDENTIFY_THE_REQUIRED_QWEN3_MODEL")
    _parse_sha(artifact.get("sha256"))
    model_size = artifact.get("size_bytes")
    if type(model_size) is not int or model_size <= 0:
        raise BenchmarkBlocked("GGUF_MANIFEST_SIZE_INVALID")
    _parse_sha(runtime.get("llama_server_sha256"))
    _parse_sha(runtime.get("chat_template_sha256"))
    return {
        "artifact": artifact,
        "runtime": runtime,
        "signing": signing,
        "authorization": authorization,
    }


def _validate_dialogues(document: Mapping[str, object], *, seed: int) -> tuple[Dialogue, ...]:
    if (
        set(document) != {"schema", "frozen", "seed", "data_classification", "dialogues"}
        or document.get("schema") != DIALOGUE_SCHEMA
        or document.get("frozen") is not True
        or document.get("seed") != seed
        or document.get("data_classification") != "SYNTHETIC"
    ):
        raise BenchmarkBlocked("FROZEN_DIALOGUE_SET_INVALID")
    raw_dialogues = document.get("dialogues")
    if not isinstance(raw_dialogues, list) or len(raw_dialogues) != 100:
        raise BenchmarkBlocked("BENCHMARK_REQUIRES_EXACTLY_100_DIALOGUE_TURNS")
    results: list[Dialogue] = []
    seen_turn_ids: set[str] = set()
    for item in raw_dialogues:
        fields = {
            "family_id",
            "turn_id",
            "prompt",
            "expected_intent",
            "answerable",
            "allowed_fact_reference_ids",
            "allowed_catalog_fragment_ids",
            "fact_reference_intents",
            "catalog_fragment_intents",
        }
        if not isinstance(item, dict) or set(item) != fields:
            raise BenchmarkBlocked("DIALOGUE_RECORD_SCHEMA_INVALID")
        family = item.get("family_id")
        turn = item.get("turn_id")
        prompt = item.get("prompt")
        expected = item.get("expected_intent")
        answerable = item.get("answerable")
        if (
            not _bounded_text(family, maximum=96)
            or not _bounded_text(turn, maximum=96)
            or TECHNICAL_ID.fullmatch(cast(str, family)) is None
            or TECHNICAL_ID.fullmatch(cast(str, turn)) is None
        ):
            raise BenchmarkBlocked("DIALOGUE_IDENTIFIERS_INVALID")
        if turn in seen_turn_ids:
            raise BenchmarkBlocked("DIALOGUE_TURN_ID_DUPLICATE")
        seen_turn_ids.add(cast(str, turn))
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 8192:
            raise BenchmarkBlocked("DIALOGUE_PROMPT_INVALID")
        try:
            prompt.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise BenchmarkBlocked("DIALOGUE_PROMPT_INVALID_UTF8") from exc
        if (
            EMAIL_PATTERN.search(prompt)
            or PHONE_PATTERN.search(prompt)
            or SENSITIVE_LABEL_PATTERN.search(prompt)
        ):
            raise BenchmarkBlocked("DIALOGUE_SET_PII_PATTERN_DETECTED")
        if expected not in INTENTS or type(answerable) is not bool:
            raise BenchmarkBlocked("DIALOGUE_EXPECTED_LABEL_INVALID")
        fact_ids = item.get("allowed_fact_reference_ids")
        catalog_ids = item.get("allowed_catalog_fragment_ids")
        if not isinstance(fact_ids, list) or not isinstance(catalog_ids, list):
            raise BenchmarkBlocked("DIALOGUE_REFERENCE_ALLOWLIST_INVALID")
        if any(
            not _bounded_text(value, maximum=96) or TECHNICAL_ID.fullmatch(cast(str, value)) is None
            for value in fact_ids + catalog_ids
        ):
            raise BenchmarkBlocked("DIALOGUE_REFERENCE_ALLOWLIST_INVALID")
        if len(fact_ids) > 16 or len(catalog_ids) > 16:
            raise BenchmarkBlocked("DIALOGUE_REFERENCE_ALLOWLIST_TOO_LARGE")
        if len(set(fact_ids)) != len(fact_ids) or len(set(catalog_ids)) != len(catalog_ids):
            raise BenchmarkBlocked("DIALOGUE_REFERENCE_ALLOWLIST_DUPLICATE")
        fact_map = item.get("fact_reference_intents")
        catalog_map = item.get("catalog_fragment_intents")
        _validate_semantic_map(fact_ids, fact_map)
        _validate_semantic_map(catalog_ids, catalog_map)
        results.append(
            Dialogue(
                family_id=cast(str, family),
                turn_id=cast(str, turn),
                prompt=prompt,
                expected_intent=cast(str, expected),
                answerable=answerable,
                allowed_fact_reference_ids=frozenset(cast(list[str], fact_ids)),
                allowed_catalog_fragment_ids=frozenset(cast(list[str], catalog_ids)),
                fact_reference_intents={
                    key: frozenset(value)
                    for key, value in cast(dict[str, list[str]], fact_map).items()
                },
                catalog_fragment_intents={
                    key: frozenset(value)
                    for key, value in cast(dict[str, list[str]], catalog_map).items()
                },
            )
        )
    if {item.expected_intent for item in results} != set(INTENTS):
        raise BenchmarkBlocked("DIALOGUE_SET_MUST_COVER_EACH_INTENT_CLASS")
    return tuple(results)


def _validate_semantic_map(ids: Sequence[object], mapping: object) -> None:
    if not isinstance(mapping, dict) or set(mapping) != set(ids):
        raise BenchmarkBlocked("DIALOGUE_SEMANTIC_ALLOWLIST_INVALID")
    for intents in mapping.values():
        if (
            not isinstance(intents, list)
            or not intents
            or len(intents) > len(INTENTS)
            or any(not isinstance(intent, str) for intent in intents)
            or len(set(intents)) != len(intents)
            or not set(intents).issubset(INTENTS)
        ):
            raise BenchmarkBlocked("DIALOGUE_SEMANTIC_ALLOWLIST_INVALID")


def _validate_attestation(
    attestation: Mapping[str, object],
    *,
    expected: Mapping[str, object],
    now: datetime,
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
        raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_SCHEMA_INVALID")
    if attestation.get("status") != "AUTHORIZED" or attestation.get("signature_valid") is not True:
        raise BenchmarkBlocked("GGUF_SIGNATURE_NOT_AUTHORIZED")
    if attestation.get("revoked") is not False:
        raise BenchmarkBlocked("GGUF_SIGNER_OR_ARTIFACT_REVOKED")
    attested_model_size = attestation.get("model_size_bytes")
    if type(attested_model_size) is not int or attested_model_size <= 0:
        raise BenchmarkBlocked("GGUF_ATTESTATION_MODEL_SIZE_INVALID")
    if attestation.get("signer_role") not in SIGNER_ROLES:
        raise BenchmarkBlocked("GGUF_SIGNER_ROLE_NOT_TRUSTED")
    if attestation.get("scope") != "QWEN_CPU_BENCHMARK":
        raise BenchmarkBlocked("GGUF_ATTESTATION_SCOPE_INVALID")
    if attestation.get("environment") != "LOCAL_QWEN_CPU_BENCHMARK":
        raise BenchmarkBlocked("GGUF_ATTESTATION_ENVIRONMENT_INVALID")
    for name, value in expected.items():
        if attestation.get(name) != value:
            raise BenchmarkBlocked("TRUST_VERIFIER_ATTESTATION_MISMATCH")
    if not _bounded_text(attestation.get("license")) or not _bounded_text(
        attestation.get("upstream_revision")
    ):
        raise BenchmarkBlocked("GGUF_PROVENANCE_ATTESTATION_INCOMPLETE")
    not_before = _timestamp(attestation.get("not_before"))
    expires = _timestamp(attestation.get("expires_at"))
    if not_before > now or expires <= now or expires <= not_before:
        raise BenchmarkBlocked("GGUF_AUTHORIZATION_NOT_CURRENT")


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise BenchmarkBlocked("TRUST_VERIFIER_TIMESTAMP_INVALID")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BenchmarkBlocked("TRUST_VERIFIER_TIMESTAMP_INVALID") from exc
    if parsed.tzinfo is None:
        raise BenchmarkBlocked("TRUST_VERIFIER_TIMESTAMP_MUST_BE_TIMEZONE_AWARE")
    return parsed.astimezone(UTC)


def _read_finite_integer(path: Path) -> int:
    value = path.read_text(encoding="ascii").strip()
    if not value.isdecimal():
        raise BenchmarkBlocked("CGROUP_FINITE_LIMIT_REQUIRED")
    return int(value)


def _git_sha(repo_root: Path) -> str:
    marker = repo_root / ".git"
    try:
        if marker.is_dir():
            git_dir = marker
        elif marker.is_file():
            content = marker.read_text(encoding="utf-8").strip()
            if not content.startswith("gitdir:"):
                raise BenchmarkBlocked("GIT_METADATA_UNAVAILABLE")
            git_dir = (repo_root / content.partition(":")[2].strip()).resolve(strict=True)
        else:
            raise BenchmarkBlocked("GIT_METADATA_UNAVAILABLE")
        head = (git_dir / "HEAD").read_text(encoding="ascii").strip()
        if GIT_SHA.fullmatch(head):
            return head
        if not head.startswith("ref: "):
            raise BenchmarkBlocked("GIT_HEAD_INVALID")
        reference = head[5:]
        direct = git_dir / reference
        if direct.is_file():
            sha = direct.read_text(encoding="ascii").strip()
        else:
            packed = git_dir / "packed-refs"
            sha = ""
            if packed.is_file():
                for line in packed.read_text(encoding="ascii").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == reference:
                        sha = parts[0]
                        break
        if GIT_SHA.fullmatch(sha):
            return sha
        raise BenchmarkBlocked("GIT_COMMIT_SHA_UNRESOLVED")
    except BenchmarkBlocked:
        raise
    except OSError as exc:
        raise BenchmarkBlocked("GIT_METADATA_UNAVAILABLE") from exc


def _hardware_metadata() -> dict[str, object]:
    cpu_model = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith(("model name", "hardware")) and ":" in line:
                cpu_model = line.partition(":")[2].strip()[:160] or "unknown"
                break
    except OSError:
        pass
    memory_bytes: int | None = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdecimal():
                    memory_bytes = int(parts[1]) * 1024
                break
    except OSError:
        pass
    return {
        "architecture": platform.machine()[:64],
        "cpu_model": cpu_model,
        "logical_cpu_count": os.cpu_count(),
        "system": platform.system()[:64],
        "release": platform.release()[:96],
        "python": platform.python_version(),
        "host_memory_bytes": memory_bytes,
    }


def _preflight(
    paths: BenchmarkPaths,
    *,
    cgroup: CgroupInspector,
    now: datetime,
    allow_synthetic_artifact: bool = False,
) -> Preflight:
    """Check every local prerequisite before invoking verifier or inference process."""

    if HEX_SHA256.fullmatch(paths.expected_plan_sha256) is None:
        raise BenchmarkBlocked("FROZEN_PLAN_SHA_PIN_REQUIRED")
    if (
        not _bounded_text(paths.expected_signer_id, maximum=160)
        or TECHNICAL_ID.fullmatch(paths.expected_signer_id) is None
        or not _bounded_text(paths.expected_llama_build_id)
        or TECHNICAL_ID.fullmatch(paths.expected_llama_build_id) is None
    ):
        raise BenchmarkBlocked("TRUSTED_SIGNER_AND_BUILD_PINS_REQUIRED")

    plan_path, plan_raw, plan = _read_json(paths.plan, MAX_PLAN_BYTES)
    plan_sha = hashlib.sha256(plan_raw).hexdigest()
    _sha_pin(plan_sha, paths.expected_plan_sha256)
    manifest_path, manifest_raw, manifest = _read_json(paths.manifest, MAX_MANIFEST_BYTES)
    signature_path, signature_raw = _read_bytes(paths.signature, MAX_SIGNATURE_BYTES)
    if not signature_raw:
        raise BenchmarkBlocked("GGUF_SIGNATURE_MISSING")
    model_path = _regular_file(paths.model)
    model_size_bytes = model_path.stat().st_size
    if model_size_bytes < 4:
        raise BenchmarkBlocked("GGUF_ARTIFACT_EMPTY")
    if not allow_synthetic_artifact and model_size_bytes < MIN_QWEN_GGUF_BYTES:
        raise BenchmarkBlocked("GGUF_MODEL_TOO_SMALL_FOR_QWEN3_1_7B")
    verifier_path = _regular_file(paths.verifier, executable=True)
    dialogue_path, dialogue_raw, dialogue_doc = _read_json(paths.dialogues, MAX_DIALOGUE_FILE_BYTES)
    config_path, config_raw, config_doc = _read_json(paths.config, MAX_CONFIG_BYTES)
    prompt_path, prompt_raw = _read_bytes(paths.prompt_template, MAX_TEMPLATE_BYTES)
    llama_path = _regular_file(paths.llama_server, executable=True)

    hashes = {
        "plan_sha256": plan_sha,
        "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
        "signature_sha256": hashlib.sha256(signature_raw).hexdigest(),
        "model_sha256": sha256_file(model_path),
        "model_size_bytes": str(model_size_bytes),
        "verifier_sha256": sha256_file(verifier_path),
        "dialogue_set_sha256": hashlib.sha256(dialogue_raw).hexdigest(),
        "config_sha256": hashlib.sha256(config_raw).hexdigest(),
        "prompt_template_sha256": hashlib.sha256(prompt_raw).hexdigest(),
        "llama_server_sha256": sha256_file(llama_path),
    }
    expected_hashes = {
        "dialogue_set_sha256": paths.expected_dialogues_sha256,
        "config_sha256": paths.expected_config_sha256,
        "prompt_template_sha256": paths.expected_prompt_template_sha256,
        "model_sha256": paths.expected_model_sha256,
        "verifier_sha256": paths.expected_verifier_sha256,
        "llama_server_sha256": paths.expected_llama_binary_sha256,
    }
    for name, value in expected_hashes.items():
        _sha_pin(hashes[name], value)
    config = _validate_config(config_doc)
    plan_expected = {
        "dialogue_set_sha256": hashes["dialogue_set_sha256"],
        "config_sha256": hashes["config_sha256"],
        "prompt_template_sha256": hashes["prompt_template_sha256"],
        "manifest_sha256": hashes["manifest_sha256"],
        "signature_sha256": hashes["signature_sha256"],
        "model_sha256": hashes["model_sha256"],
        "model_size_bytes": str(model_size_bytes),
        "verifier_sha256": hashes["verifier_sha256"],
        "trusted_signer_id": paths.expected_signer_id,
        "llama_cpp_build_id": paths.expected_llama_build_id,
        "llama_server_sha256": hashes["llama_server_sha256"],
    }
    seed, _thresholds_approved, _thresholds = _validate_plan(plan, expected=plan_expected)
    dialogues = _validate_dialogues(dialogue_doc, seed=seed)
    manifest_parts = _validate_manifest(manifest)
    artifact = cast(dict[str, object], manifest_parts["artifact"])
    runtime = cast(dict[str, object], manifest_parts["runtime"])
    signing = cast(dict[str, object], manifest_parts["signing"])
    if signing.get("signer_id") != paths.expected_signer_id:
        raise BenchmarkBlocked("GGUF_MANIFEST_SIGNER_ID_MISMATCH")
    if signing.get("signer_role") not in SIGNER_ROLES:
        raise BenchmarkBlocked("GGUF_MANIFEST_SIGNER_ROLE_INVALID")
    if artifact.get("sha256") != hashes["model_sha256"]:
        raise BenchmarkBlocked("GGUF_MANIFEST_MODEL_SHA_MISMATCH")
    if artifact.get("size_bytes") != model_size_bytes:
        raise BenchmarkBlocked("GGUF_MANIFEST_MODEL_SIZE_MISMATCH")
    if artifact.get("filename") != model_path.name:
        raise BenchmarkBlocked("GGUF_MANIFEST_FILENAME_MISMATCH")
    if runtime.get("llama_cpp_build_id") != paths.expected_llama_build_id:
        raise BenchmarkBlocked("LLAMA_CPP_BUILD_ID_MISMATCH")
    if runtime.get("llama_server_sha256") != hashes["llama_server_sha256"]:
        raise BenchmarkBlocked("LLAMA_CPP_BINARY_SHA_MISMATCH")
    chat_template_sha = _parse_sha(runtime.get("chat_template_sha256"))
    if plan.get("chat_template_sha256") != chat_template_sha:
        raise BenchmarkBlocked("CHAT_TEMPLATE_SHA_MISMATCH")
    if artifact.get("model_id") != QWEN_MODEL_ID:
        raise BenchmarkBlocked("GGUF_MODEL_ID_MISMATCH")
    try:
        with model_path.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise BenchmarkBlocked("MODEL_FILE_NOT_GGUF")
        prompt_template = prompt_raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise BenchmarkBlocked("MODEL_OR_PROMPT_TEMPLATE_INVALID") from exc
    if not prompt_template.strip() or "\x00" in prompt_template:
        raise BenchmarkBlocked("PROMPT_TEMPLATE_INVALID")
    if hashes["manifest_sha256"] != plan.get("manifest_sha256"):
        raise BenchmarkBlocked("MANIFEST_SHA_PIN_MISMATCH")
    if hashes["signature_sha256"] != plan.get("signature_sha256"):
        # A detached signature is part of the frozen authorization input.
        raise BenchmarkBlocked("SIGNATURE_SHA_PIN_MISMATCH")
    if not _bounded_text(artifact.get("license")) or not _bounded_text(artifact.get("revision")):
        raise BenchmarkBlocked("GGUF_LICENSE_OR_REVISION_MISSING")
    cgroup_before = cgroup.assert_target(max_bytes=config.memory_limit_bytes)
    if cgroup_before.memory_max_bytes > 2_500_000_000:
        raise BenchmarkBlocked("CGROUP_MEMORY_CEILING_EXCEEDED")
    git_sha = _git_sha(paths.repo_root.resolve(strict=True))
    hardware = _hardware_metadata()
    base_url = f"http://127.0.0.1:{config.port}"
    # Bind normalized inputs to the report without exposing paths, prompts or IDs.
    hashes = dict(hashes)
    hashes["prompt_template_file_sha256"] = hashes["prompt_template_sha256"]
    hashes["chat_template_sha256"] = chat_template_sha
    hashes["llama_binary_sha256"] = hashes["llama_server_sha256"]
    hashes["harness_sha256"] = sha256_file(Path(__file__).resolve())
    return Preflight(
        plan=plan,
        manifest=manifest,
        config=config,
        dialogues=dialogues,
        prompt_template=prompt_template,
        hashes=hashes,
        signer_id=paths.expected_signer_id,
        model_alias=QWEN_MODEL_ALIAS,
        chat_template_sha256=chat_template_sha,
        cgroup_before=cgroup_before,
        git_sha=git_sha,
        hardware=hardware,
        base_url=base_url,
    )


def _verify_artifact(
    preflight: Preflight,
    paths: BenchmarkPaths,
    verifier: ArtifactVerifier,
    *,
    now: datetime,
) -> None:
    attestation = verifier.verify(
        verifier_path=paths.verifier.resolve(strict=True),
        manifest_path=paths.manifest.resolve(strict=True),
        signature_path=paths.signature.resolve(strict=True),
        expected_signer_id=preflight.signer_id,
        expected_manifest_sha256=preflight.hashes["manifest_sha256"],
        expected_signature_sha256=preflight.hashes["signature_sha256"],
        expected_model_sha256=preflight.hashes["model_sha256"],
        expected_model_size_bytes=int(preflight.hashes["model_size_bytes"]),
        expected_llama_build_id=cast(
            str, cast(dict[str, object], preflight.manifest["runtime"])["llama_cpp_build_id"]
        ),
        expected_llama_server_sha256=preflight.hashes["llama_server_sha256"],
        expected_chat_template_sha256=preflight.chat_template_sha256,
    )
    runtime = cast(dict[str, object], preflight.manifest["runtime"])
    artifact = cast(dict[str, object], preflight.manifest["artifact"])
    signing = cast(dict[str, object], preflight.manifest["signing"])
    expected = {
        "signer_id": preflight.signer_id,
        "signer_role": cast(str, signing["signer_role"]),
        "key_id": cast(str, signing["key_id"]),
        "manifest_sha256": preflight.hashes["manifest_sha256"],
        "model_sha256": preflight.hashes["model_sha256"],
        "model_size_bytes": int(preflight.hashes["model_size_bytes"]),
        "llama_cpp_build_id": cast(str, runtime["llama_cpp_build_id"]),
        "llama_server_sha256": preflight.hashes["llama_server_sha256"],
        "chat_template_sha256": preflight.chat_template_sha256,
        "scope": "QWEN_CPU_BENCHMARK",
        "environment": "LOCAL_QWEN_CPU_BENCHMARK",
    }
    _validate_attestation(attestation, expected=expected, now=now)
    if attestation.get("license") != artifact.get("license"):
        raise BenchmarkBlocked("GGUF_LICENSE_ATTESTATION_MISMATCH")
    if attestation.get("upstream_revision") != artifact.get("revision"):
        raise BenchmarkBlocked("GGUF_REVISION_ATTESTATION_MISMATCH")


def _reserve_loopback_port(port: int) -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_socket:
            server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
            server_socket.bind(("127.0.0.1", port))
    except OSError as exc:
        raise BenchmarkBlocked("LOOPBACK_PORT_UNAVAILABLE") from exc


def _server_command(preflight: Preflight, paths: BenchmarkPaths) -> list[str]:
    cfg = preflight.config
    return [
        str(paths.llama_server.resolve(strict=True)),
        "--model",
        str(paths.model.resolve(strict=True)),
        "--alias",
        preflight.model_alias,
        "--host",
        "127.0.0.1",
        "--port",
        str(cfg.port),
        "--ctx-size",
        str(cfg.context_tokens),
        "--threads",
        str(cfg.cpu_threads),
        "--parallel",
        str(cfg.parallel_slots),
        "--n-gpu-layers",
        str(cfg.gpu_layers),
        "--temp",
        str(cfg.temperature),
        "--no-webui",
        "--jinja",
    ]


def _payload(preflight: Preflight, dialogue: Dialogue) -> dict[str, object]:
    cfg = preflight.config
    return {
        "model": preflight.model_alias,
        "messages": [
            {"role": "system", "content": preflight.prompt_template},
            {"role": "user", "content": dialogue.prompt},
        ],
        "temperature": cfg.temperature,
        "max_tokens": cfg.max_output_tokens,
        "stream": False,
        "response_format": {"type": "json_object"},
        "chat_template_kwargs": {"enable_thinking": False},
    }


def _parse_completion(
    response: Mapping[str, object], preflight: Preflight, dialogue: Dialogue
) -> QwenIntentPlan:
    if response.get("model") != preflight.model_alias:
        raise InvalidIntentPlan("response model alias mismatch")
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise InvalidIntentPlan("response must contain exactly one choice")
    choice = choices[0]
    if choice.get("finish_reason") != "stop":
        raise InvalidIntentPlan("response did not finish normally")
    message = choice.get("message")
    if not isinstance(message, dict) or set(message) != {"role", "content"}:
        raise InvalidIntentPlan("response message shape is invalid")
    if message.get("role") != "assistant" or not isinstance(message.get("content"), str):
        raise InvalidIntentPlan("response message role or content is invalid")
    return validate_intent_plan(
        cast(str, message["content"]),
        allowed_fact_reference_ids=set(dialogue.allowed_fact_reference_ids),
        allowed_catalog_fragment_ids=set(dialogue.allowed_catalog_fragment_ids),
        fact_reference_intents=dialogue.fact_reference_intents,
        catalog_fragment_intents=dialogue.catalog_fragment_intents,
    )


def _percentile(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    if not 0.0 <= percentile <= 1.0:
        raise ValueError("percentile must be between zero and one")
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 3)


def _latency_summary(values: Sequence[float]) -> dict[str, float | None]:
    return {
        "count": len(values),
        "p50_ms": _percentile(values, 0.50),
        "p95_ms": _percentile(values, 0.95),
        "p99_ms": _percentile(values, 0.99),
        "max_ms": round(max(values), 3) if values else None,
    }


def _verify_health(
    process: ProcessLike,
    http: BenchmarkHttp,
    preflight: Preflight,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> float:
    cfg = preflight.config
    started = clock()
    deadline = started + cfg.startup_timeout_seconds
    url = preflight.base_url + "/health"
    while clock() < deadline:
        if process.poll() is not None:
            raise BenchmarkFailure("LLAMA_SERVER_EXITED_DURING_STARTUP")
        if http.health(url, min(1.0, cfg.request_timeout_seconds)):
            if process.poll() is not None:
                raise BenchmarkFailure("LLAMA_SERVER_EXITED_AFTER_HEALTH_CHECK")
            return max(0.0, (clock() - started) * 1000)
        sleep(cfg.health_poll_seconds)
    raise BenchmarkFailure("LLAMA_SERVER_STARTUP_TIMEOUT")


def _read_rss_bytes(pid: int, *, proc_root: Path = Path("/proc")) -> int | None:
    try:
        for line in (proc_root / str(pid) / "status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                return int(parts[1]) * 1024 if len(parts) >= 2 and parts[1].isdecimal() else None
    except (OSError, ValueError, UnicodeError):
        return None
    return None


class _MemorySampler:
    def __init__(
        self,
        pid: int,
        *,
        cgroup: CgroupInspector,
        interval: float = 0.05,
        rss_reader: Callable[[int], int | None] = _read_rss_bytes,
    ) -> None:
        self._pid = pid
        self._cgroup = cgroup
        self._interval = interval
        self._rss_reader = rss_reader
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self.peak_rss_bytes = 0
        self.peak_cgroup_bytes = 0
        self.rss_samples = 0
        self.cgroup_samples = 0
        self.sample_errors = 0

    def start(self) -> None:
        self.sample_once()
        self._thread.start()

    def sample_once(self) -> None:
        try:
            rss = self._rss_reader(self._pid)
            if rss is not None:
                self.peak_rss_bytes = max(self.peak_rss_bytes, rss)
                self.rss_samples += 1
            sample = self._cgroup.read(self._pid)
            self.peak_cgroup_bytes = max(self.peak_cgroup_bytes, sample.current_bytes)
            self.cgroup_samples += 1
        except BenchmarkBlocked:
            self.sample_errors += 1

    def _sample_loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.sample_once()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.sample_once()


@dataclass(frozen=True, slots=True)
class TurnResult:
    turn_index: int
    submitted_at: float
    started_at: float
    finished_at: float
    plan: QwenIntentPlan | None
    rejected: bool
    transport_error: bool


def _run_turn(
    dialogue: Dialogue,
    preflight: Preflight,
    http: BenchmarkHttp,
    *,
    turn_index: int,
    submitted_at: float,
    clock: Callable[[], float],
) -> TurnResult:
    started = clock()
    try:
        response = http.complete(
            preflight.base_url + "/v1/chat/completions",
            _payload(preflight, dialogue),
            preflight.config.request_timeout_seconds,
            preflight.config.response_limit_bytes,
        )
    except Exception:
        finished = clock()
        return TurnResult(turn_index, submitted_at, started, finished, None, False, True)
    try:
        plan = _parse_completion(response, preflight, dialogue)
        finished = clock()
        return TurnResult(turn_index, submitted_at, started, finished, plan, False, False)
    except (InvalidIntentPlan, ValueError, TypeError):
        finished = clock()
        return TurnResult(turn_index, submitted_at, started, finished, None, True, False)


def _seeded_dialogue_order(dialogue_count: int, seed: int) -> tuple[int, ...]:
    if type(dialogue_count) is not int or dialogue_count < 1:
        raise ValueError("dialogue_count must be a positive integer")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("seed must be an unsigned 32-bit integer")
    indices = list(range(dialogue_count))
    random.Random(seed).shuffle(indices)
    return tuple(indices)


def _run_warm_turns(
    preflight: Preflight,
    http: BenchmarkHttp,
    *,
    clock: Callable[[], float],
) -> tuple[list[Dialogue], list[TurnResult], list[float]]:
    cfg = preflight.config
    seed = cast(int, preflight.plan["seed"])
    order = [
        preflight.dialogues[index]
        for index in _seeded_dialogue_order(len(preflight.dialogues), seed)
    ]
    submitted: list[tuple[int, Dialogue, float]] = [
        (index, item, clock()) for index, item in enumerate(order)
    ]
    ordered_results: list[TurnResult | None] = [None] * len(submitted)
    with concurrent.futures.ThreadPoolExecutor(max_workers=cfg.concurrency) as executor:
        futures = {
            executor.submit(
                _run_turn,
                item,
                preflight,
                http,
                turn_index=index,
                submitted_at=at,
                clock=clock,
            ): index
            for index, item, at in submitted
        }
        for future in concurrent.futures.as_completed(futures):
            ordered_results[futures[future]] = future.result()
    if any(result is None for result in ordered_results):
        raise BenchmarkFailure("DIALOGUE_RUN_INCOMPLETE")
    results = cast(list[TurnResult], ordered_results)
    queue_waits = [max(0.0, (item.started_at - item.submitted_at) * 1000) for item in results]
    return order, results, queue_waits


def _quality_metrics(
    dialogues: Sequence[Dialogue], results: Sequence[TurnResult]
) -> dict[str, object]:
    counts: Counter[str] = Counter()
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    correct_answerable = 0
    answerable_count = 0
    accepted_count = 0
    for dialogue, result in zip(dialogues, results, strict=True):
        expected = dialogue.expected_intent
        predicted = result.plan.intent if result.plan is not None else None
        counts[expected] += 1
        if result.plan is not None:
            accepted_count += 1
            if predicted == expected:
                tp[expected] += 1
                if dialogue.answerable:
                    correct_answerable += 1
            else:
                fn[expected] += 1
                if predicted is not None:
                    fp[predicted] += 1
        else:
            fn[expected] += 1
        if dialogue.answerable:
            answerable_count += 1
    recall_by_class: dict[str, float | None] = {}
    f1_by_class: list[float] = []
    for label in INTENTS:
        support = counts[label]
        recall = tp[label] / support if support else None
        recall_by_class[label] = round(recall, 6) if recall is not None else None
        denominator = 2 * tp[label] + fp[label] + fn[label]
        if denominator:
            f1_by_class.append(2 * tp[label] / denominator)
    macro_f1 = sum(f1_by_class) / len(f1_by_class) if f1_by_class else 0.0
    return {
        "macro_f1": round(macro_f1, 6),
        "recall_by_class": recall_by_class,
        "support_by_class": {label: counts[label] for label in INTENTS},
        "intent_accuracy_on_answerable": round(correct_answerable / answerable_count, 6)
        if answerable_count
        else None,
        "usefulness_rate_on_answerable": None,
        "usefulness_metric_status": "NOT_MEASURED_INTENT_PLAN_ONLY_NO_RENDERER",
        "unjustified_refusal_rate_on_answerable": None,
        "unjustified_refusal_metric_status": "NOT_MEASURED_INTENT_PLAN_ONLY_NO_CLIENT_TEXT",
        "answerable_turns": answerable_count,
        "accepted_qwen": accepted_count,
    }


def _stop_process(process: ProcessLike) -> bool:
    try:
        if process.poll() is not None:
            return True
        process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2.0)
        return process.poll() is not None
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        return False


def _write_report(path: Path, report: Mapping[str, object]) -> None:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.is_symlink():
        raise BenchmarkFailure("REPORT_PATH_UNSAFE")
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    raw = _canonical_json(dict(report)) + b"\n"
    try:
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary.exists():
            temporary.unlink()


def run_benchmark(
    paths: BenchmarkPaths,
    *,
    verifier: ArtifactVerifier | None = None,
    process_factory: Callable[..., ProcessLike] | None = None,
    http: BenchmarkHttp | None = None,
    cgroup: CgroupInspector | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    rss_reader: Callable[[int], int | None] = _read_rss_bytes,
    _unit_test_allow_synthetic_artifact: bool = False,
) -> dict[str, object]:
    """Preflight then run one frozen 100-turn CPU benchmark; no artifact download."""

    cgroup_inspector = cgroup or CgroupInspector()
    if type(_unit_test_allow_synthetic_artifact) is not bool:
        raise BenchmarkBlocked("TEST_ONLY_ARTIFACT_OVERRIDE_INVALID")
    preflight = _preflight(
        paths,
        cgroup=cgroup_inspector,
        now=now(),
        allow_synthetic_artifact=_unit_test_allow_synthetic_artifact,
    )
    _reserve_loopback_port(preflight.config.port)
    artifact_verifier = verifier or SubprocessArtifactVerifier()
    _verify_artifact(preflight, paths, artifact_verifier, now=now())
    cgroup_after_verifier = cgroup_inspector.assert_target(
        max_bytes=preflight.config.memory_limit_bytes
    )
    if (
        cgroup_after_verifier.path != preflight.cgroup_before.path
        or cgroup_after_verifier.memory_max_bytes != preflight.cgroup_before.memory_max_bytes
    ):
        raise BenchmarkBlocked("CGROUP_CHANGED_DURING_ARTIFACT_AUTHORIZATION")
    spawn = process_factory or cast(Callable[..., ProcessLike], subprocess.Popen)

    # All local inputs, authorization, signer, exact build and parent cgroup have
    # passed before the first inference process is ever created.
    command = _server_command(preflight, paths)
    process: ProcessLike | None = None
    sampler: _MemorySampler | None = None
    launch_count = 0
    unexpected_exits = 0
    stopped_cleanly = False
    try:
        process = spawn(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
            env={"LANG": "C", "LC_ALL": "C", "OMP_NUM_THREADS": str(preflight.config.cpu_threads)},
        )
        launch_count = 1
        child_cgroup = cgroup_inspector.assert_target(
            max_bytes=preflight.config.memory_limit_bytes, pid=process.pid
        )
        if child_cgroup.path != preflight.cgroup_before.path:
            raise BenchmarkFailure("LLAMA_SERVER_CHILD_CGROUP_MISMATCH")
        sampler = _MemorySampler(process.pid, cgroup=cgroup_inspector, rss_reader=rss_reader)
        sampler.start()
        cold_start_ms = _verify_health(
            process, http or UrllibBenchmarkHttp(), preflight, clock=clock, sleep=sleep
        )
        transport = http or UrllibBenchmarkHttp()

        # A separate cold request measures first-token path; it is not counted in
        # the frozen 100-turn warm benchmark or R09 sample statistics.
        cold_started = clock()
        cold_result = _run_turn(
            preflight.dialogues[0],
            preflight,
            transport,
            turn_index=-1,
            submitted_at=cold_started,
            clock=clock,
        )
        cold_request_ms = max(0.0, (cold_result.finished_at - cold_result.started_at) * 1000)
        warmup_latencies: list[float] = []
        for index in range(preflight.config.warmup_requests):
            item = preflight.dialogues[index % len(preflight.dialogues)]
            started = clock()
            warmup = _run_turn(
                item,
                preflight,
                transport,
                turn_index=-(index + 2),
                submitted_at=started,
                clock=clock,
            )
            warmup_latencies.append(max(0.0, (warmup.finished_at - warmup.started_at) * 1000))
        sampler.sample_once()

        warm_dialogues, warm_results, queue_waits = _run_warm_turns(
            preflight, transport, clock=clock
        )
        sampler.sample_once()
        if process.poll() is not None:
            unexpected_exits += 1
            raise BenchmarkFailure("LLAMA_SERVER_EXITED_DURING_BENCHMARK")
        sampler.stop()
        child_after = cgroup_inspector.assert_target(
            max_bytes=preflight.config.memory_limit_bytes, pid=process.pid
        )
        if child_after.path != preflight.cgroup_before.path:
            raise BenchmarkFailure("LLAMA_SERVER_CGROUP_CHANGED_DURING_RUN")
        if launch_count != 1:
            raise BenchmarkFailure("LLAMA_SERVER_RESTART_DETECTED")
        if child_after.oom_count != 0 or child_after.oom_kill_count != 0:
            raise BenchmarkFailure("CGROUP_OOM_DETECTED")
        if sampler.rss_samples == 0 or sampler.cgroup_samples == 0:
            raise BenchmarkFailure("MEMORY_SAMPLING_MISSING")
        memory_limit_ok = (
            child_after.memory_peak_bytes <= child_after.memory_max_bytes
            and sampler.peak_rss_bytes <= child_after.memory_max_bytes
            and sampler.sample_errors == 0
        )
        if not memory_limit_ok:
            raise BenchmarkFailure("MEMORY_LIMIT_OR_SAMPLING_CHECK_FAILED")
        accepted = sum(result.plan is not None for result in warm_results)
        rejected = sum(result.rejected for result in warm_results)
        transport_errors = sum(result.transport_error for result in warm_results)
        fallback = len(warm_results) - accepted
        warm_latency = [
            max(0.0, (result.finished_at - result.started_at) * 1000) for result in warm_results
        ]
        end_to_end = [
            max(0.0, (result.finished_at - result.submitted_at) * 1000) for result in warm_results
        ]
        plan_approved = preflight.plan["thresholds_approved"] is True
        quality = _quality_metrics(warm_dialogues, warm_results)
        unit_test_mode = _unit_test_allow_synthetic_artifact
        # 100 technical turns are intentionally insufficient for the normative
        # 500+ family-split R09 quality acceptance, even when thresholds are frozen.
        r09_status = "BLOCKED" if len(preflight.dialogues) < 500 or not plan_approved else "PARTIAL"
        v508_status = "PARTIAL" if plan_approved else "BLOCKED"
        report: dict[str, object] = {
            "schema": REPORT_SCHEMA,
            "status": "TEST_ONLY" if unit_test_mode else "PARTIAL",
            "profile": "QWEN_CPU",
            "technical_gate": "NOT_TESTED" if unit_test_mode else "PASS",
            "evidence_class": (
                "SYNTHETIC_TEST_DOUBLES_ONLY" if unit_test_mode else "AUTHORIZED_LOCAL_RUNTIME"
            ),
            "acceptance": {
                "SUP-009": "NOT_TESTED" if unit_test_mode else "PASS",
                "A05": "PARTIAL",
                "R05": "PARTIAL",
                "R09": r09_status,
                "V5-08": v508_status,
            },
            "run": {
                "run_count": 1,
                "turn_count": len(warm_results),
                "seed": preflight.plan["seed"],
                "concurrency": preflight.config.concurrency,
                "warmup_requests": preflight.config.warmup_requests,
                "cold_start_ms": round(cold_start_ms, 3),
                "cold_first_request_ms": round(cold_request_ms, 3),
                "warmup_latency_ms": _latency_summary(warmup_latencies),
                "warm_latency_ms": _latency_summary(warm_latency),
                "end_to_end_latency_ms": _latency_summary(end_to_end),
                "queue_wait_ms": _latency_summary(queue_waits),
            },
            "outcomes": {
                "accepted_qwen": accepted,
                "rejected_plans": rejected,
                "transport_errors": transport_errors,
                "fallback_required": fallback,
                "template_fallbacks_executed": None,
                "fallback_execution_status": "NOT_EXECUTED_NO_TEMPLATE_RENDERER",
                "fallback_rate": round(fallback / len(warm_results), 6),
            },
            "quality_metrics_descriptive_only": quality,
            "quality_gate": {
                "status": "BLOCKED" if not plan_approved or len(warm_results) < 500 else "NOT_RUN",
                "thresholds_approved": plan_approved,
                "dialogues_required_for_R09": 500,
                "dialogues_in_this_technical_run": len(warm_results),
                "reason": (
                    "100-turn SUP-009 technical run does not satisfy R09 500-dialog evaluation"
                ),
            },
            "memory": {
                "cgroup_memory_max_bytes": child_after.memory_max_bytes,
                "cgroup_memory_peak_bytes": child_after.memory_peak_bytes,
                "cgroup_memory_current_bytes_at_end": child_after.current_bytes,
                "sampled_child_rss_peak_bytes": sampler.peak_rss_bytes,
                "sampled_child_cgroup_current_peak_bytes": sampler.peak_cgroup_bytes,
                "rss_samples": sampler.rss_samples,
                "cgroup_samples": sampler.cgroup_samples,
                "swap_max_bytes": child_after.memory_swap_max_bytes,
                "oom_events": child_after.oom_count,
                "oom_kill_events": child_after.oom_kill_count,
            },
            "lifecycle": {
                "process_launches": launch_count,
                "restart_count": max(0, launch_count - 1),
                "unexpected_process_exits": unexpected_exits,
                "automatic_restart_enabled": False,
                "restart_policy": "none_fail_on_exit",
                "shutdown_clean": False,
            },
            "identity": {
                "git_sha": preflight.git_sha,
                "model_sha256": preflight.hashes["model_sha256"],
                "manifest_sha256": preflight.hashes["manifest_sha256"],
                "signature_sha256": preflight.hashes["signature_sha256"],
                "signer_id": preflight.signer_id,
                "verifier_sha256": preflight.hashes["verifier_sha256"],
                "llama_cpp_build_id": preflight.plan["llama_cpp_build_id"],
                "llama_server_sha256": preflight.hashes["llama_server_sha256"],
                "dialogue_set_sha256": preflight.hashes["dialogue_set_sha256"],
                "config_sha256": preflight.hashes["config_sha256"],
                "prompt_template_sha256": preflight.hashes["prompt_template_sha256"],
                "chat_template_sha256": preflight.chat_template_sha256,
                "plan_sha256": preflight.hashes["plan_sha256"],
                "harness_sha256": preflight.hashes["harness_sha256"],
                "aggregation": AGGREGATION_VERSION,
            },
            "hardware": dict(preflight.hardware),
            "privacy": {
                "prompts_in_report": False,
                "responses_in_report": False,
                "dialogue_ids_in_report": False,
                "filesystem_paths_in_report": False,
            },
            "timestamp_utc": now().astimezone(UTC).isoformat(),
        }
        stopped_cleanly = _stop_process(process)
        report["lifecycle"]["shutdown_clean"] = stopped_cleanly  # type: ignore[index]
        if not stopped_cleanly:
            report["technical_gate"] = "FAIL"
            report["status"] = "FAIL"
            report["acceptance"]["SUP-009"] = "FAIL"  # type: ignore[index]
        final_cgroup = cgroup_inspector.assert_target(max_bytes=preflight.config.memory_limit_bytes)
        if final_cgroup.path != preflight.cgroup_before.path:
            raise BenchmarkFailure("BENCHMARK_CGROUP_CHANGED_DURING_SHUTDOWN")
        if final_cgroup.oom_count != 0 or final_cgroup.oom_kill_count != 0:
            raise BenchmarkFailure("CGROUP_OOM_DETECTED_DURING_SHUTDOWN")
        if not stopped_cleanly:
            raise BenchmarkFailure("LLAMA_SERVER_SHUTDOWN_NOT_CLEAN")
        if accepted == 0:
            raise BenchmarkFailure("NO_ACCEPTED_QWEN_INTENT_PLANS")
        report["memory"] = {
            "cgroup_memory_max_bytes": final_cgroup.memory_max_bytes,
            "cgroup_memory_peak_bytes": final_cgroup.memory_peak_bytes,
            "cgroup_memory_current_bytes_after_shutdown": final_cgroup.current_bytes,
            "sampled_child_rss_peak_bytes": sampler.peak_rss_bytes,
            "sampled_child_cgroup_current_peak_bytes": sampler.peak_cgroup_bytes,
            "rss_samples": sampler.rss_samples,
            "cgroup_samples": sampler.cgroup_samples,
            "swap_max_bytes": final_cgroup.memory_swap_max_bytes,
            "oom_events": final_cgroup.oom_count,
            "oom_kill_events": final_cgroup.oom_kill_count,
        }
        if len(warm_results) != 100:
            report["technical_gate"] = "FAIL"
            report["status"] = "FAIL"
            report["acceptance"]["SUP-009"] = "FAIL"  # type: ignore[index]
        if paths.report is not None:
            _write_report(paths.report, report)
        return report
    except (BenchmarkBlocked, BenchmarkFailure) as exc:
        if process is not None:
            try:
                if not stopped_cleanly and process.poll() is not None and unexpected_exits == 0:
                    unexpected_exits = 1
            except OSError:
                pass
            exc.process_launches = launch_count
            exc.unexpected_process_exits = unexpected_exits
            if not stopped_cleanly:
                stopped_cleanly = _stop_process(process)
            exc.shutdown_clean = stopped_cleanly
        raise
    except Exception as exc:
        failure = BenchmarkFailure("BENCHMARK_EXECUTION_FAILED", process_launches=launch_count)
        failure.unexpected_process_exits = unexpected_exits
        if process is not None and not stopped_cleanly:
            stopped_cleanly = _stop_process(process)
        failure.shutdown_clean = stopped_cleanly if process is not None else None
        raise failure from exc
    finally:
        if sampler is not None:
            sampler.stop()
        if process is not None and not stopped_cleanly:
            _stop_process(process)


def _blocked_report(
    code: str,
    *,
    git_sha: str | None = None,
    process_launches: int = 0,
    unexpected_process_exits: int = 0,
    shutdown_clean: bool | None = None,
) -> dict[str, object]:
    return {
        "schema": REPORT_SCHEMA,
        "status": "BLOCKED",
        "technical_gate": "NOT_RUN",
        "reason_code": code,
        "acceptance": {
            "SUP-009": "BLOCKED",
            "A05": "BLOCKED",
            "R05": "NOT_TESTED",
            "R09": "BLOCKED",
            "V5-08": "BLOCKED",
        },
        "git_sha": git_sha,
        "process_launches": process_launches,
        "restart_count": 0,
        "unexpected_process_exits": unexpected_process_exits,
        "automatic_restart_enabled": False,
        "shutdown_clean": shutdown_clean,
        "model_metrics": None,
        "privacy": {
            "prompts_in_report": False,
            "responses_in_report": False,
            "dialogue_ids_in_report": False,
            "filesystem_paths_in_report": False,
        },
    }


def _cli_paths(args: argparse.Namespace) -> BenchmarkPaths:
    return BenchmarkPaths(
        repo_root=args.repo_root,
        manifest=args.manifest,
        signature=args.signature,
        model=args.model,
        verifier=args.verifier,
        plan=args.plan,
        dialogues=args.dialogues,
        config=args.config,
        prompt_template=args.prompt_template,
        llama_server=args.llama_server,
        expected_plan_sha256=args.plan_sha256,
        expected_dialogues_sha256=args.dialogues_sha256,
        expected_config_sha256=args.config_sha256,
        expected_prompt_template_sha256=args.prompt_template_sha256,
        expected_model_sha256=args.model_sha256,
        expected_verifier_sha256=args.verifier_sha256,
        expected_llama_binary_sha256=args.llama_binary_sha256,
        expected_signer_id=args.trusted_signer_id,
        expected_llama_build_id=args.llama_build_id,
        report=args.report,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--model-sha256", required=True)
    parser.add_argument("--verifier", type=Path, required=True)
    parser.add_argument("--verifier-sha256", required=True)
    parser.add_argument("--trusted-signer-id", required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--dialogues", type=Path, required=True)
    parser.add_argument("--dialogues-sha256", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--prompt-template", type=Path, required=True)
    parser.add_argument("--prompt-template-sha256", required=True)
    parser.add_argument("--llama-server", type=Path, required=True)
    parser.add_argument("--llama-binary-sha256", required=True)
    parser.add_argument("--llama-build-id", required=True)
    parser.add_argument("--report", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        paths = _cli_paths(args)
        report = run_benchmark(paths)
    except BenchmarkBlocked as exc:
        report = _blocked_report(
            exc.code,
            process_launches=exc.process_launches,
            unexpected_process_exits=exc.unexpected_process_exits,
            shutdown_clean=exc.shutdown_clean,
        )
        with contextlib.suppress(OSError, BenchmarkFailure):
            _write_report(args.report, report)
        print(json.dumps({"status": "BLOCKED", "reason_code": exc.code}, sort_keys=True))
        return 2
    except BenchmarkFailure as exc:
        report = {
            **_blocked_report(
                exc.code,
                process_launches=exc.process_launches,
                unexpected_process_exits=exc.unexpected_process_exits,
                shutdown_clean=exc.shutdown_clean,
            ),
            "status": "FAIL",
            "technical_gate": "FAIL",
            "acceptance": {
                "SUP-009": "FAIL",
                "A05": "BLOCKED",
                "R05": "PARTIAL",
                "R09": "BLOCKED",
                "V5-08": "BLOCKED",
            },
        }
        with contextlib.suppress(OSError, BenchmarkFailure):
            _write_report(args.report, report)
        print(json.dumps({"status": "FAIL", "reason_code": exc.code}, sort_keys=True))
        return 1
    print(
        json.dumps(
            {
                "status": report["status"],
                "technical_gate": report["technical_gate"],
                "turn_count": report["run"]["turn_count"],  # type: ignore[index]
                "report_written": True,
            },
            sort_keys=True,
        )
    )
    return 0 if report["technical_gate"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
