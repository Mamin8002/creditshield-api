from __future__ import annotations

import hashlib
import json
import re
import stat
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "qwen_benchmark.py"
sys.path.insert(0, str(MODULE_PATH.parent))
import qwen_benchmark as benchmark  # noqa: E402


def _write(path: Path, payload: bytes | str, *, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = payload.encode("utf-8") if isinstance(payload, str) else payload
    path.write_bytes(raw)
    path.chmod(mode)
    return path


def _sha(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _json_bytes(document: object) -> bytes:
    return json.dumps(
        document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _config(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "schema": benchmark.CONFIG_SCHEMA,
        "context_tokens": 2048,
        "max_output_tokens": 256,
        "temperature": 0.3,
        "cpu_threads": 4,
        "parallel_slots": 1,
        "gpu_layers": 0,
        "memory_limit_bytes": 2_500_000_000,
        "concurrency": 4,
        "warmup_requests": 2,
        "request_timeout_seconds": 2.0,
        "startup_timeout_seconds": 5.0,
        "health_poll_seconds": 0.05,
        "response_limit_bytes": 32_768,
        "turns": 100,
        "port": 18093,
    }
    document.update(overrides)
    return document


def _dialogues() -> dict[str, object]:
    records: list[dict[str, object]] = []
    for index in range(100):
        intent = benchmark.INTENTS[index % len(benchmark.INTENTS)]
        fact_id = f"fact-{index:03d}"
        catalog_id = f"catalog-{index:03d}"
        records.append(
            {
                "family_id": f"family-{index // 2:03d}",
                "turn_id": f"turn-{index:03d}",
                "prompt": f"Synthetic benchmark question turn-{index:03d}: а если 70 процентов?",
                "expected_intent": intent,
                "answerable": index % 5 != 0,
                "allowed_fact_reference_ids": [fact_id],
                "allowed_catalog_fragment_ids": [catalog_id],
                "fact_reference_intents": {fact_id: [intent]},
                "catalog_fragment_intents": {catalog_id: [intent]},
            }
        )
    return {
        "schema": benchmark.DIALOGUE_SCHEMA,
        "frozen": True,
        "seed": 20261215,
        "data_classification": "SYNTHETIC",
        "dialogues": records,
    }


def _write_cgroup(
    root: Path,
    proc_root: Path,
    *,
    child_membership: str = "0::/creditshield-qwen\n",
    parent_membership: str = "0::/creditshield-qwen\n",
    memory_max: int = 2_500_000_000,
    swap_max: int = 0,
    oom: int = 0,
    oom_kill: int = 0,
) -> benchmark.CgroupInspector:
    group = root / "creditshield-qwen"
    _write(group / "memory.max", str(memory_max))
    _write(group / "memory.swap.max", str(swap_max))
    _write(group / "memory.peak", "500000000")
    _write(group / "memory.current", "125000000")
    _write(
        group / "memory.events",
        f"low 0\nhigh 0\nmax 0\noom {oom}\noom_kill {oom_kill}\n",
    )
    _write(proc_root / "self" / "cgroup", parent_membership)
    _write(proc_root / "4242" / "cgroup", child_membership)
    return benchmark.CgroupInspector(cgroup_root=root, proc_root=proc_root)


def _fixture(tmp_path: Path) -> tuple[benchmark.BenchmarkPaths, benchmark.CgroupInspector]:
    model = _write(
        tmp_path / benchmark.QWEN_GGUF_FILENAME,
        b"GGUF\x00synthetic-placeholder-bytes-not-a-model",
    )
    verifier = _write(tmp_path / "trusted-verifier", "#!/bin/sh\nexit 0\n", mode=0o700)
    llama = _write(tmp_path / "llama-server", "#!/bin/sh\nexit 0\n", mode=0o700)
    signature = _write(tmp_path / "qwen.gguf.sig", b"synthetic-detached-signature")
    prompt_template = _write(
        tmp_path / "system-prompt.txt",
        "Разбери намерение только по разрешённым ссылкам. Верни строгий JSON.",
    )
    config_path = _write(tmp_path / "benchmark-config.json", _json_bytes(_config()))
    dialogues_path = _write(tmp_path / "frozen-dialogues.json", _json_bytes(_dialogues()))
    chat_template_sha = "a" * 64
    manifest_document = {
        "schema": benchmark.MANIFEST_SCHEMA,
        "artifact": {
            "model_id": benchmark.QWEN_MODEL_ID,
            "upstream": benchmark.QWEN_UPSTREAM,
            "revision": "qwen3-test-revision-2026-12-01",
            "filename": model.name,
            "sha256": _sha(model.read_bytes()),
            "size_bytes": model.stat().st_size,
            "license": "Apache-2.0",
        },
        "runtime": {
            "llama_cpp_build_id": "llama.cpp-test-build-2026-12-01",
            "llama_server_sha256": _sha(llama.read_bytes()),
            "chat_template_sha256": chat_template_sha,
        },
        "signing": {
            "signer_id": "model-owner-qwen-test",
            "signer_role": "MODEL_OWNER",
            "key_id": "qwen-test-signing-key-01",
        },
        "authorization": {
            "purpose": "QWEN_CPU_BENCHMARK",
            "environment": "LOCAL_QWEN_CPU_BENCHMARK",
        },
    }
    manifest_path = _write(tmp_path / "qwen-manifest.json", _json_bytes(manifest_document))
    manifest_sha = _sha(manifest_path.read_bytes())
    signature_sha = _sha(signature.read_bytes())
    config_sha = _sha(config_path.read_bytes())
    dialogues_sha = _sha(dialogues_path.read_bytes())
    prompt_sha = _sha(prompt_template.read_bytes())
    plan_document = {
        "schema": benchmark.PLAN_SCHEMA,
        "frozen": True,
        "seed": 20261215,
        "run_count": 1,
        "turn_count": 100,
        "aggregation": benchmark.AGGREGATION_VERSION,
        "dialogue_set_sha256": dialogues_sha,
        "config_sha256": config_sha,
        "prompt_template_sha256": prompt_sha,
        "manifest_sha256": manifest_sha,
        "signature_sha256": signature_sha,
        "model_sha256": _sha(model.read_bytes()),
        "model_size_bytes": str(model.stat().st_size),
        "verifier_sha256": _sha(verifier.read_bytes()),
        "trusted_signer_id": "model-owner-qwen-test",
        "llama_cpp_build_id": "llama.cpp-test-build-2026-12-01",
        "llama_server_sha256": _sha(llama.read_bytes()),
        "chat_template_sha256": chat_template_sha,
        "thresholds_approved": False,
        "threshold_approval_ref": None,
        "quality_thresholds": {
            "macro_f1_min": 0.8,
            "recall_min_by_class": {label: 0.7 for label in benchmark.INTENTS},
            "usefulness_rate_min": 0.8,
            "unjustified_refusal_rate_max": 0.1,
        },
    }
    plan_path = _write(tmp_path / "frozen-benchmark-plan.json", _json_bytes(plan_document))
    cgroup = _write_cgroup(tmp_path / "cgroup", tmp_path / "proc")
    paths = benchmark.BenchmarkPaths(
        repo_root=Path(__file__).resolve().parents[2],
        manifest=manifest_path,
        signature=signature,
        model=model,
        verifier=verifier,
        plan=plan_path,
        dialogues=dialogues_path,
        config=config_path,
        prompt_template=prompt_template,
        llama_server=llama,
        expected_plan_sha256=_sha(plan_path.read_bytes()),
        expected_dialogues_sha256=dialogues_sha,
        expected_config_sha256=config_sha,
        expected_prompt_template_sha256=prompt_sha,
        expected_model_sha256=_sha(model.read_bytes()),
        expected_verifier_sha256=_sha(verifier.read_bytes()),
        expected_llama_binary_sha256=_sha(llama.read_bytes()),
        expected_signer_id="model-owner-qwen-test",
        expected_llama_build_id="llama.cpp-test-build-2026-12-01",
        report=tmp_path / "benchmark-report.json",
    )
    return paths, cgroup


class FakeVerifier:
    def __init__(self, *, mutate: dict[str, object] | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.mutate = mutate or {}

    def verify(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        attestation: dict[str, object] = {
            "status": "AUTHORIZED",
            "signature_valid": True,
            "signer_id": "model-owner-qwen-test",
            "signer_role": "MODEL_OWNER",
            "key_id": "qwen-test-signing-key-01",
            "revoked": False,
            "not_before": "2026-12-01T00:00:00+00:00",
            "expires_at": "2027-12-01T00:00:00+00:00",
            "manifest_sha256": "0" * 64,
            "model_sha256": "0" * 64,
            "model_size_bytes": 0,
            "llama_cpp_build_id": "llama.cpp-test-build-2026-12-01",
            "llama_server_sha256": "0" * 64,
            "chat_template_sha256": "a" * 64,
            "scope": "QWEN_CPU_BENCHMARK",
            "environment": "LOCAL_QWEN_CPU_BENCHMARK",
            "license": "Apache-2.0",
            "upstream_revision": "qwen3-test-revision-2026-12-01",
        }
        attestation.update(self.mutate)
        return attestation


class FakeProcess:
    pid = 4242

    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0


class FakeProcessFactory:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []
        self.process = FakeProcess()

    def __call__(self, args: list[str], **kwargs: object) -> FakeProcess:
        self.calls.append((args, kwargs))
        return self.process


class FakeHttp:
    def __init__(self) -> None:
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()
        self.prompt_payloads: list[str] = []

    def health(self, url: str, timeout: float) -> bool:
        assert url.endswith("/health")
        return True

    def complete(
        self, url: str, payload: dict[str, object] | Any, timeout: float, max_bytes: int
    ) -> dict[str, object]:
        with self.lock:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            messages = payload["messages"]
            prompt = messages[1]["content"]
            self.prompt_payloads.append(prompt)
            match = re.search(r"turn-(\d{3})", prompt)
            assert match is not None
            index = int(match.group(1))
            time.sleep(0.001)
            if index % 10 == 0:
                raise TimeoutError("synthetic transport timeout")
            if index % 10 == 1:
                response_content = json.dumps(
                    {
                        "intent": benchmark.INTENTS[index % len(benchmark.INTENTS)],
                        "fact_reference_ids": ["not-allowlisted"],
                        "catalog_fragment_ids": [],
                        "clarification_code": "NONE",
                    }
                )
            else:
                intent = benchmark.INTENTS[index % len(benchmark.INTENTS)]
                fact_id = f"fact-{index:03d}"
                catalog_id = f"catalog-{index:03d}"
                response_content = json.dumps(
                    {
                        "intent": intent,
                        "fact_reference_ids": [fact_id],
                        "catalog_fragment_ids": [catalog_id],
                        "clarification_code": "NONE",
                    }
                )
            return {
                "model": benchmark.QWEN_MODEL_ALIAS,
                "diagnostic_only": "synthetic-private-marker@example.invalid",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": response_content},
                    }
                ],
            }
        finally:
            with self.lock:
                self.active -= 1


def _verifier_for(paths: benchmark.BenchmarkPaths) -> FakeVerifier:
    manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
    model_sha = benchmark.sha256_file(paths.model)
    runtime = manifest["runtime"]
    return FakeVerifier(
        mutate={
            "manifest_sha256": benchmark.sha256_file(paths.manifest),
            "model_sha256": model_sha,
            "model_size_bytes": paths.model.stat().st_size,
            "llama_server_sha256": benchmark.sha256_file(paths.llama_server),
            "chat_template_sha256": runtime["chat_template_sha256"],
        }
    )


def _run_fake(
    paths: benchmark.BenchmarkPaths,
    cgroup: benchmark.CgroupInspector,
    *,
    verifier: FakeVerifier | None = None,
    process_factory: FakeProcessFactory | None = None,
    http: FakeHttp | None = None,
) -> dict[str, object]:
    return benchmark.run_benchmark(
        paths,
        verifier=verifier or _verifier_for(paths),
        process_factory=process_factory or FakeProcessFactory(),
        http=http or FakeHttp(),
        cgroup=cgroup,
        rss_reader=lambda _pid: 420_000_000,
        now=lambda: datetime(2026, 12, 15, 12, tzinfo=UTC),
        _unit_test_allow_synthetic_artifact=True,
    )


def test_config_schema_enforces_fixed_qwen_profile_and_bounded_concurrency() -> None:
    good = benchmark._validate_config(_config())
    assert good.context_tokens == 2048
    assert good.max_output_tokens == 256
    assert good.temperature == 0.3
    assert good.concurrency == 4
    assert good.turns == 100

    for invalid in (
        _config(context_tokens=4096),
        _config(max_output_tokens=257),
        _config(cpu_threads=5),
        _config(parallel_slots=2),
        _config(gpu_layers=1),
        _config(memory_limit_bytes=2_500_000_001),
        _config(memory_limit_bytes=1_999_999_999),
        _config(concurrency=33),
        _config(warmup_requests=21),
        _config(turns=101),
        _config(temperature=True),
        _config(temperature=float("nan")),
    ):
        with pytest.raises(benchmark.BenchmarkBlocked):
            benchmark._validate_config(invalid)


def test_frozen_plan_requires_sha_pins_run_count_aggregation_and_thresholds() -> None:
    good = {
        "schema": benchmark.PLAN_SCHEMA,
        "frozen": True,
        "seed": 7,
        "run_count": 1,
        "turn_count": 100,
        "aggregation": benchmark.AGGREGATION_VERSION,
        "dialogue_set_sha256": "a" * 64,
        "config_sha256": "b" * 64,
        "prompt_template_sha256": "c" * 64,
        "manifest_sha256": "d" * 64,
        "signature_sha256": "e" * 64,
        "model_sha256": "f" * 64,
        "model_size_bytes": "800000000",
        "verifier_sha256": "1" * 64,
        "trusted_signer_id": "model-owner",
        "llama_cpp_build_id": "llama-build-1",
        "llama_server_sha256": "2" * 64,
        "chat_template_sha256": "3" * 64,
        "thresholds_approved": False,
        "threshold_approval_ref": None,
        "quality_thresholds": {
            "macro_f1_min": 0.8,
            "recall_min_by_class": {label: 0.7 for label in benchmark.INTENTS},
            "usefulness_rate_min": 0.8,
            "unjustified_refusal_rate_max": 0.1,
        },
    }
    expected = {key: cast(str, value) for key, value in good.items() if key.endswith("sha256")}
    expected["model_size_bytes"] = "800000000"
    assert benchmark._validate_plan(good, expected=expected)[0] == 7
    for key, value in (("frozen", False), ("run_count", 2), ("turn_count", 99)):
        invalid = dict(good)
        invalid[key] = value
        with pytest.raises(benchmark.BenchmarkBlocked):
            benchmark._validate_plan(invalid, expected=expected)
    invalid = dict(good)
    del invalid["signature_sha256"]
    with pytest.raises(benchmark.BenchmarkBlocked, match="SCHEMA"):
        benchmark._validate_plan(invalid, expected=expected)
    invalid = dict(good)
    invalid["thresholds_approved"] = True
    with pytest.raises(benchmark.BenchmarkBlocked, match="APPROVAL_REFERENCE"):
        benchmark._validate_plan(invalid, expected=expected)


def test_manifest_requires_exact_model_scope_signer_role_and_runtime_build() -> None:
    document = {
        "schema": benchmark.MANIFEST_SCHEMA,
        "artifact": {
            "model_id": benchmark.QWEN_MODEL_ID,
            "upstream": benchmark.QWEN_UPSTREAM,
            "revision": "revision-1",
            "filename": benchmark.QWEN_GGUF_FILENAME,
            "sha256": "a" * 64,
            "size_bytes": 800_000_000,
            "license": "Apache-2.0",
        },
        "runtime": {
            "llama_cpp_build_id": "build-1",
            "llama_server_sha256": "b" * 64,
            "chat_template_sha256": "c" * 64,
        },
        "signing": {"signer_id": "owner", "signer_role": "MODEL_OWNER", "key_id": "key-1"},
        "authorization": {
            "purpose": "QWEN_CPU_BENCHMARK",
            "environment": "LOCAL_QWEN_CPU_BENCHMARK",
        },
    }
    assert benchmark._validate_manifest(document)["artifact"]["model_id"] == benchmark.QWEN_MODEL_ID
    for path, replacement in (
        ("model_id", "SomeOtherModel"),
        ("upstream", "unknown/source"),
        ("filename", "weights.gguf"),
    ):
        invalid = json.loads(json.dumps(document))
        invalid["artifact"][path] = replacement
        with pytest.raises(benchmark.BenchmarkBlocked):
            benchmark._validate_manifest(invalid)
    invalid = json.loads(json.dumps(document))
    invalid["authorization"]["purpose"] = "GENERAL"
    with pytest.raises(benchmark.BenchmarkBlocked, match="SCOPE"):
        benchmark._validate_manifest(invalid)
    invalid = json.loads(json.dumps(document))
    invalid["signing"]["signer_role"] = "UNKNOWN"
    with pytest.raises(benchmark.BenchmarkBlocked, match="SIGNER_ROLE"):
        benchmark._validate_manifest(invalid)
    invalid = json.loads(json.dumps(document))
    invalid["artifact"]["license"] = "UNKNOWN"
    with pytest.raises(benchmark.BenchmarkBlocked, match="LICENSE"):
        benchmark._validate_manifest(invalid)


def test_dialogue_set_requires_100_synthetic_records_and_rejects_pii_patterns() -> None:
    documents = _dialogues()
    parsed = benchmark._validate_dialogues(documents, seed=20261215)
    assert len(parsed) == 100
    assert {item.expected_intent for item in parsed} == set(benchmark.INTENTS)

    too_short = dict(documents)
    too_short["dialogues"] = too_short["dialogues"][:-1]
    with pytest.raises(benchmark.BenchmarkBlocked, match="EXACTLY_100"):
        benchmark._validate_dialogues(too_short, seed=20261215)

    with_email = json.loads(json.dumps(documents))
    with_email["dialogues"][0]["prompt"] = "hello actual.user@example.invalid"
    with pytest.raises(benchmark.BenchmarkBlocked, match="PII"):
        benchmark._validate_dialogues(with_email, seed=20261215)

    with_phone = json.loads(json.dumps(documents))
    with_phone["dialogues"][0]["prompt"] = "call +43 660 123 4567"
    with pytest.raises(benchmark.BenchmarkBlocked, match="PII"):
        benchmark._validate_dialogues(with_phone, seed=20261215)

    malformed_refs = json.loads(json.dumps(documents))
    malformed_refs["dialogues"][0]["fact_reference_intents"] = {"fact-000": ["REASON", []]}
    with pytest.raises(benchmark.BenchmarkBlocked, match="SEMANTIC_ALLOWLIST"):
        benchmark._validate_dialogues(malformed_refs, seed=20261215)


def test_seeded_dialogue_order_is_repeatable_and_is_a_permutation() -> None:
    first = benchmark._seeded_dialogue_order(100, 20261215)
    second = benchmark._seeded_dialogue_order(100, 20261215)
    assert first == second
    assert sorted(first) == list(range(100))
    assert first != benchmark._seeded_dialogue_order(100, 20261216)
    with pytest.raises(ValueError):
        benchmark._seeded_dialogue_order(0, 1)


def test_cgroup_target_requires_2_to_2_5_gb_no_swap_and_zero_oom(tmp_path: Path) -> None:
    good = _write_cgroup(tmp_path / "cg-good", tmp_path / "proc-good")
    snapshot = good.assert_target(max_bytes=2_500_000_000)
    assert snapshot.memory_max_bytes == 2_500_000_000
    assert snapshot.memory_swap_max_bytes == 0
    assert snapshot.oom_count == snapshot.oom_kill_count == 0

    bad_cases = (
        (2_500_000_001, 0, 0, 0, "MEMORY_LIMIT"),
        (1_999_999_999, 0, 0, 0, "MEMORY_LIMIT"),
        (2_500_000_000, 1, 0, 0, "SWAP"),
        (2_500_000_000, 0, 1, 0, "OOM"),
        (2_500_000_000, 0, 0, 1, "OOM"),
    )
    for index, (memory, swap, oom, oom_kill, expected) in enumerate(bad_cases):
        inspector = _write_cgroup(
            tmp_path / f"cg-bad-{index}",
            tmp_path / f"proc-bad-{index}",
            memory_max=memory,
            swap_max=swap,
            oom=oom,
            oom_kill=oom_kill,
        )
        with pytest.raises(benchmark.BenchmarkBlocked, match=expected):
            inspector.assert_target(max_bytes=2_500_000_000)


def test_cgroup_inspector_fails_closed_for_wrong_child_membership(tmp_path: Path) -> None:
    inspector = _write_cgroup(
        tmp_path / "cg",
        tmp_path / "proc",
        child_membership="0::/worker-default\n",
    )
    with pytest.raises(benchmark.BenchmarkBlocked, match="DEDICATED_QWEN"):
        inspector.assert_target(max_bytes=2_500_000_000, pid=4242)


def test_frozen_benchmark_refuses_absent_manifest_before_verifier_or_process(
    tmp_path: Path,
) -> None:
    paths, cgroup = _fixture(tmp_path)
    paths = replace(paths, manifest=tmp_path / "missing-manifest.json")
    verifier, process_factory = FakeVerifier(), FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
        )
    assert verifier.calls == []
    assert process_factory.calls == []


def test_frozen_benchmark_refuses_empty_detached_signature_before_verifier_or_process(
    tmp_path: Path,
) -> None:
    paths, cgroup = _fixture(tmp_path)
    empty_signature = _write(tmp_path / "empty.sig", b"")
    paths = replace(paths, signature=empty_signature)
    verifier, process_factory = FakeVerifier(), FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked, match="SIGNATURE_MISSING"):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
            _unit_test_allow_synthetic_artifact=True,
        )
    assert verifier.calls == [] and process_factory.calls == []


def test_synthetic_placeholder_is_refused_by_default_even_with_fake_dependencies(
    tmp_path: Path,
) -> None:
    paths, cgroup = _fixture(tmp_path)
    verifier, process_factory = _verifier_for(paths), FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked, match="MODEL_TOO_SMALL"):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
        )
    assert verifier.calls == []
    assert process_factory.calls == []


def test_frozen_benchmark_refuses_missing_target_cgroup_before_verifier_or_process(
    tmp_path: Path,
) -> None:
    paths, _ = _fixture(tmp_path)
    missing_cgroup = benchmark.CgroupInspector(
        cgroup_root=tmp_path / "absent-cgroup-root",
        proc_root=tmp_path / "proc",
    )
    verifier, process_factory = FakeVerifier(), FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked, match="CGROUP"):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=missing_cgroup,
            _unit_test_allow_synthetic_artifact=True,
        )
    assert verifier.calls == []
    assert process_factory.calls == []


def test_bad_signature_attestation_refuses_before_inference_process(tmp_path: Path) -> None:
    paths, cgroup = _fixture(tmp_path)
    verifier = _verifier_for(paths)
    verifier.mutate["revoked"] = True
    process_factory = FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked, match="REVOKED"):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
            _unit_test_allow_synthetic_artifact=True,
        )
    assert len(verifier.calls) == 1
    assert process_factory.calls == []


def test_bad_model_sha_refuses_before_trust_verifier_and_inference_process(
    tmp_path: Path,
) -> None:
    paths, cgroup = _fixture(tmp_path)
    verifier, process_factory = FakeVerifier(), FakeProcessFactory()
    _write(paths.model, b"GGUF altered synthetic bytes")
    with pytest.raises(benchmark.BenchmarkBlocked, match="SHA256_MISMATCH"):
        benchmark.run_benchmark(
            paths,
            verifier=verifier,
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
            _unit_test_allow_synthetic_artifact=True,
        )
    assert verifier.calls == []
    assert process_factory.calls == []


def test_fake_authorized_run_reports_100_turns_latency_memory_fallback_and_hashes(
    tmp_path: Path,
) -> None:
    paths, cgroup = _fixture(tmp_path)
    verifier, process_factory, http = _verifier_for(paths), FakeProcessFactory(), FakeHttp()
    report = benchmark.run_benchmark(
        paths,
        verifier=verifier,
        process_factory=process_factory,
        http=http,
        cgroup=cgroup,
        rss_reader=lambda _pid: 420_000_000,
        now=lambda: datetime(2026, 12, 15, 12, tzinfo=UTC),
        _unit_test_allow_synthetic_artifact=True,
    )
    assert report["status"] == "TEST_ONLY"
    assert report["technical_gate"] == "NOT_TESTED"
    assert report["evidence_class"] == "SYNTHETIC_TEST_DOUBLES_ONLY"
    acceptance = report["acceptance"]
    assert acceptance["SUP-009"] == "NOT_TESTED"
    assert all(value != "PASS" for value in acceptance.values())
    assert acceptance["A05"] == "PARTIAL"
    assert acceptance["R09"] == "BLOCKED"
    assert acceptance["V5-08"] == "BLOCKED"
    assert report["run"]["turn_count"] == 100
    assert report["run"]["concurrency"] == 4
    assert report["run"]["warm_latency_ms"]["count"] == 100
    assert report["run"]["queue_wait_ms"]["count"] == 100
    assert report["run"]["warm_latency_ms"]["p50_ms"] is not None
    assert report["run"]["warm_latency_ms"]["p95_ms"] is not None
    assert report["run"]["warm_latency_ms"]["p99_ms"] is not None
    assert report["outcomes"] == {
        "accepted_qwen": 80,
        "rejected_plans": 10,
        "transport_errors": 10,
        "fallback_required": 20,
        "template_fallbacks_executed": None,
        "fallback_execution_status": "NOT_EXECUTED_NO_TEMPLATE_RENDERER",
        "fallback_rate": 0.2,
    }
    assert report["quality_metrics_descriptive_only"]["support_by_class"] == {
        label: 25 for label in benchmark.INTENTS
    }
    assert report["quality_metrics_descriptive_only"]["usefulness_rate_on_answerable"] is None
    assert (
        report["quality_metrics_descriptive_only"]["unjustified_refusal_rate_on_answerable"] is None
    )
    memory = report["memory"]
    assert memory["cgroup_memory_max_bytes"] == 2_500_000_000
    assert memory["sampled_child_rss_peak_bytes"] == 420_000_000
    assert memory["swap_max_bytes"] == 0
    assert memory["oom_events"] == memory["oom_kill_events"] == 0
    assert memory["rss_samples"] > 0 and memory["cgroup_samples"] > 0
    assert report["lifecycle"]["process_launches"] == 1
    assert report["lifecycle"]["restart_count"] == 0
    assert report["lifecycle"]["shutdown_clean"] is True
    identity = report["identity"]
    assert identity["git_sha"] == benchmark._git_sha(paths.repo_root)
    assert identity["model_sha256"] == paths.expected_model_sha256
    assert identity["dialogue_set_sha256"] == paths.expected_dialogues_sha256
    assert identity["config_sha256"] == paths.expected_config_sha256
    assert re.fullmatch(r"[0-9a-f]{64}", identity["harness_sha256"])
    assert report["hardware"]["architecture"]
    assert http.max_active <= 4
    assert http.max_active > 1
    assert process_factory.process.terminated is True
    assert paths.report is not None and paths.report.is_file()
    assert stat.S_IMODE(paths.report.stat().st_mode) == 0o600
    report_json = paths.report.read_text(encoding="utf-8")
    assert "synthetic-private-marker@example.invalid" not in report_json
    assert "Synthetic benchmark question" not in report_json
    assert '"turn-000"' not in report_json
    assert str(paths.model) not in report_json


def test_frozen_plan_pins_signature_and_build_identity(tmp_path: Path) -> None:
    paths, _ = _fixture(tmp_path)
    document = json.loads(paths.plan.read_text(encoding="utf-8"))
    document["signature_sha256"] = "0" * 64
    _write(paths.plan, _json_bytes(document))
    changed_paths = replace(paths, expected_plan_sha256=_sha(paths.plan.read_bytes()))
    verifier, factory = FakeVerifier(), FakeProcessFactory()
    with pytest.raises(benchmark.BenchmarkBlocked, match="PLAN_PIN_MISMATCH"):
        benchmark.run_benchmark(
            changed_paths,
            verifier=verifier,
            process_factory=factory,
            http=FakeHttp(),
            cgroup=_write_cgroup(tmp_path / "cg2", tmp_path / "proc2"),
            _unit_test_allow_synthetic_artifact=True,
        )
    assert verifier.calls == [] and factory.calls == []


def test_attestation_requires_authorized_signer_scope_and_current_expiry() -> None:
    attestation = {
        "status": "AUTHORIZED",
        "signature_valid": True,
        "signer_id": "owner",
        "signer_role": "MODEL_OWNER",
        "key_id": "key-1",
        "revoked": False,
        "not_before": "2026-12-01T00:00:00+00:00",
        "expires_at": "2027-01-01T00:00:00+00:00",
        "manifest_sha256": "a" * 64,
        "model_sha256": "b" * 64,
        "model_size_bytes": 800_000_000,
        "llama_cpp_build_id": "build-1",
        "llama_server_sha256": "c" * 64,
        "chat_template_sha256": "d" * 64,
        "scope": "QWEN_CPU_BENCHMARK",
        "environment": "LOCAL_QWEN_CPU_BENCHMARK",
        "license": "Apache-2.0",
        "upstream_revision": "revision-1",
    }
    expected = {
        key: value
        for key, value in attestation.items()
        if key
        in {
            "signer_id",
            "signer_role",
            "key_id",
            "manifest_sha256",
            "model_sha256",
            "model_size_bytes",
            "llama_cpp_build_id",
            "llama_server_sha256",
            "chat_template_sha256",
            "scope",
            "environment",
        }
    }
    benchmark._validate_attestation(
        attestation,
        expected=expected,
        now=datetime(2026, 12, 15, tzinfo=UTC),
    )
    for key, value, message in (
        ("revoked", True, "REVOKED"),
        ("scope", "GENERAL", "SCOPE"),
        ("signer_id", "other", "MISMATCH"),
        ("expires_at", "2026-12-15T00:00:00+00:00", "NOT_CURRENT"),
    ):
        invalid = dict(attestation)
        invalid[key] = value
        with pytest.raises(benchmark.BenchmarkBlocked, match=message):
            benchmark._validate_attestation(
                invalid,
                expected=expected,
                now=datetime(2026, 12, 15, tzinfo=UTC),
            )


def test_percentiles_use_deterministic_nearest_rank_aggregation() -> None:
    values = [float(value) for value in range(1, 101)]
    assert benchmark._percentile(values, 0.50) == 50.0
    assert benchmark._percentile(values, 0.95) == 95.0
    assert benchmark._percentile(values, 0.99) == 99.0
    assert benchmark._percentile([], 0.95) is None
    assert benchmark._latency_summary(values)["count"] == 100


def test_cli_without_manifest_refuses_and_writes_blocked_report(tmp_path: Path) -> None:
    paths, _ = _fixture(tmp_path)
    args = [
        "--repo-root",
        str(paths.repo_root),
        "--manifest",
        str(tmp_path / "missing.json"),
        "--signature",
        str(paths.signature),
        "--model",
        str(paths.model),
        "--model-sha256",
        paths.expected_model_sha256,
        "--verifier",
        str(paths.verifier),
        "--verifier-sha256",
        paths.expected_verifier_sha256,
        "--trusted-signer-id",
        paths.expected_signer_id,
        "--plan",
        str(paths.plan),
        "--plan-sha256",
        paths.expected_plan_sha256,
        "--dialogues",
        str(paths.dialogues),
        "--dialogues-sha256",
        paths.expected_dialogues_sha256,
        "--config",
        str(paths.config),
        "--config-sha256",
        paths.expected_config_sha256,
        "--prompt-template",
        str(paths.prompt_template),
        "--prompt-template-sha256",
        paths.expected_prompt_template_sha256,
        "--llama-server",
        str(paths.llama_server),
        "--llama-binary-sha256",
        paths.expected_llama_binary_sha256,
        "--llama-build-id",
        paths.expected_llama_build_id,
        "--report",
        str(tmp_path / "refusal-report.json"),
    ]
    assert benchmark.main(args) == 2
    refusal = json.loads((tmp_path / "refusal-report.json").read_text(encoding="utf-8"))
    assert refusal["status"] == "BLOCKED"
    assert refusal["technical_gate"] == "NOT_RUN"
    assert refusal["process_launches"] == 0
    assert refusal["model_metrics"] is None
    assert all(value != "PASS" for value in refusal["acceptance"].values())


def test_default_cli_refuses_synthetic_placeholder_before_running_verifier_or_llama(
    tmp_path: Path,
) -> None:
    paths, _ = _fixture(tmp_path)
    report_path = tmp_path / "placeholder-refusal.json"
    args = [
        "--repo-root",
        str(paths.repo_root),
        "--manifest",
        str(paths.manifest),
        "--signature",
        str(paths.signature),
        "--model",
        str(paths.model),
        "--model-sha256",
        paths.expected_model_sha256,
        "--verifier",
        str(paths.verifier),
        "--verifier-sha256",
        paths.expected_verifier_sha256,
        "--trusted-signer-id",
        paths.expected_signer_id,
        "--plan",
        str(paths.plan),
        "--plan-sha256",
        paths.expected_plan_sha256,
        "--dialogues",
        str(paths.dialogues),
        "--dialogues-sha256",
        paths.expected_dialogues_sha256,
        "--config",
        str(paths.config),
        "--config-sha256",
        paths.expected_config_sha256,
        "--prompt-template",
        str(paths.prompt_template),
        "--prompt-template-sha256",
        paths.expected_prompt_template_sha256,
        "--llama-server",
        str(paths.llama_server),
        "--llama-binary-sha256",
        paths.expected_llama_binary_sha256,
        "--llama-build-id",
        paths.expected_llama_build_id,
        "--report",
        str(report_path),
    ]
    assert benchmark.main(args) == 2
    refusal = json.loads(report_path.read_text(encoding="utf-8"))
    assert refusal["status"] == "BLOCKED"
    assert refusal["reason_code"] == "GGUF_MODEL_TOO_SMALL_FOR_QWEN3_1_7B"
    assert refusal["process_launches"] == 0
    assert refusal["model_metrics"] is None
    assert all(value != "PASS" for value in refusal["acceptance"].values())


def test_subprocess_verifier_adapter_passes_all_exact_pins_without_using_a_shell(
    tmp_path: Path,
) -> None:
    attestation = {
        "status": "AUTHORIZED",
        "signature_valid": True,
        "signer_id": "owner-1",
        "signer_role": "MODEL_OWNER",
        "key_id": "key-1",
        "revoked": False,
        "not_before": "2026-01-01T00:00:00+00:00",
        "expires_at": "2027-01-01T00:00:00+00:00",
        "manifest_sha256": "a" * 64,
        "model_sha256": "b" * 64,
        "llama_cpp_build_id": "llama-build-1",
        "llama_server_sha256": "c" * 64,
        "chat_template_sha256": "d" * 64,
        "scope": "QWEN_CPU_BENCHMARK",
        "environment": "LOCAL_QWEN_CPU_BENCHMARK",
        "license": "Apache-2.0",
        "upstream_revision": "revision-1",
    }
    captured: dict[str, object] = {}

    def fake_runner(args: list[str], **kwargs: object) -> SimpleNamespace:
        captured["args"] = args
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout=json.dumps(attestation), stderr="")

    result = benchmark.SubprocessArtifactVerifier(runner=fake_runner).verify(
        verifier_path=tmp_path / "verifier",
        manifest_path=tmp_path / "manifest.json",
        signature_path=tmp_path / "manifest.sig",
        expected_signer_id="owner-1",
        expected_manifest_sha256="a" * 64,
        expected_signature_sha256="e" * 64,
        expected_model_sha256="b" * 64,
        expected_model_size_bytes=800_000_000,
        expected_llama_build_id="llama-build-1",
        expected_llama_server_sha256="c" * 64,
        expected_chat_template_sha256="d" * 64,
    )
    assert result["signature_valid"] is True
    args = cast(list[str], captured["args"])
    assert args[1] == "verify-qwen-gguf"
    assert "--expected-model-sha256" in args
    assert "--expected-signature-sha256" in args
    assert "--expected-llama-build-id" in args
    assert "shell" not in captured
    assert captured["env"] == {"LANG": "C", "LC_ALL": "C"}
    assert captured["timeout"] == 15.0


def test_cgroup_change_caused_by_verifier_blocks_before_model_process(tmp_path: Path) -> None:
    paths, cgroup = _fixture(tmp_path)
    process_factory = FakeProcessFactory()

    class OomVerifier(FakeVerifier):
        def verify(self, **kwargs: object) -> dict[str, object]:
            attestation = super().verify(**kwargs)
            events_path = tmp_path / "cgroup" / "creditshield-qwen" / "memory.events"
            _write(events_path, "low 0\nhigh 0\nmax 0\noom 1\noom_kill 0\n")
            return attestation

    with pytest.raises(benchmark.BenchmarkBlocked, match="OOM"):
        benchmark.run_benchmark(
            paths,
            verifier=OomVerifier(
                mutate={
                    "manifest_sha256": benchmark.sha256_file(paths.manifest),
                    "model_sha256": benchmark.sha256_file(paths.model),
                    "model_size_bytes": paths.model.stat().st_size,
                    "llama_server_sha256": benchmark.sha256_file(paths.llama_server),
                }
            ),
            process_factory=process_factory,
            http=FakeHttp(),
            cgroup=cgroup,
            _unit_test_allow_synthetic_artifact=True,
        )
    assert process_factory.calls == []
