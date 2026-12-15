from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

import pytest

from creditshield.adapters.qwen.client import QwenUnavailable
from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.manifest import QwenArtifactPin
from creditshield.adapters.qwen.supervisor import (
    CgroupV2MemoryGate,
    LlamaServerSupervisor,
    RuntimeState,
)


class _Gate:
    def __init__(self, authorized: bool = True) -> None:
        self.authorized = authorized

    def assert_authorized(self) -> None:
        if not self.authorized:
            raise PermissionError("manifest is not trusted")

    def assert_artifact_authorized(
        self, *, model_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None:
        if (
            not self.authorized
            or not model_path.is_file()
            or len(expected_sha256) != 64
            or expected_sha256 != pin.model_sha256
        ):
            raise PermissionError("manifest does not authorize this exact artifact")

    def assert_runtime_authorized(
        self, *, server_path: Path, expected_sha256: str, pin: QwenArtifactPin
    ) -> None:
        if (
            not self.authorized
            or not server_path.is_file()
            or expected_sha256 != pin.llama_server_sha256
        ):
            raise PermissionError("manifest does not authorize this exact runtime")


class _MemoryGate:
    def __init__(self) -> None:
        self.checked_limit: int | None = None
        self.checked_pids: list[int | None] = []

    def assert_isolated(self, *, memory_limit_bytes: int, pid: int | None = None) -> None:
        self.checked_limit = memory_limit_bytes
        self.checked_pids.append(pid)


def _cgroup_gate(
    tmp_path: Path,
    *,
    memory_max: str = "2500000000",
    swap_max: str = "0",
    oom_count: str = "0",
    membership: str = "0::/creditshield-qwen\n",
    child_membership: str | None = None,
) -> CgroupV2MemoryGate:
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "cgroup-root"
    memberships_to_create = [membership]
    if child_membership is not None:
        memberships_to_create.append(child_membership)
    for current_membership in memberships_to_create:
        member_path = current_membership.partition("::")[2].strip()
        relative = Path(member_path.lstrip("/")) if member_path.startswith("/") else Path()
        if not relative.parts or ".." in relative.parts:
            continue
        group = root / relative
        group.mkdir(parents=True, exist_ok=True)
        (group / "memory.max").write_text(memory_max, encoding="ascii")
        (group / "memory.swap.max").write_text(swap_max, encoding="ascii")
        (group / "memory.peak").write_text("1024", encoding="ascii")
        (group / "memory.events").write_text(
            f"low 0\nhigh 0\nmax 0\noom {oom_count}\noom_kill 0\n", encoding="ascii"
        )
    membership_file = tmp_path / "self-cgroup"
    membership_file.write_text(membership, encoding="ascii")
    proc_root = tmp_path / "proc"
    if child_membership is not None:
        child_membership_file = proc_root / "123" / "cgroup"
        child_membership_file.parent.mkdir(parents=True)
        child_membership_file.write_text(child_membership, encoding="ascii")
    return CgroupV2MemoryGate(
        cgroup_root=root,
        membership_file=membership_file,
        proc_root=proc_root,
    )


class _Process:
    pid = 123

    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return self.returncode or 0


def _config(model_path: Path, **overrides: Any) -> QwenRuntimeConfig:
    return QwenRuntimeConfig(enabled=True, model_path=str(model_path), **overrides)


def _server_binary(tmp_path: Path) -> Path:
    binary = tmp_path / "llama-server"
    binary.write_bytes(b"synthetic pinned llama-server")
    binary.chmod(0o700)
    return binary


def _artifact_pin(model: Path, binary: Path) -> QwenArtifactPin:
    model.chmod(0o600)
    return QwenArtifactPin(
        upstream_revision="a" * 40,
        model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),
        model_size_bytes=model.stat().st_size,
        llama_cpp_build_id="llama.cpp-b1234",
        llama_server_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        chat_template_sha256="b" * 64,
        manifest_sha256="c" * 64,
        signature_sha256="d" * 64,
        signer_id="model-owner",
        signer_role="MODEL_OWNER",
        key_id="qwen-key-1",
        verifier_sha256="e" * 64,
    )


def test_supervisor_requires_manifest_gate_before_process_start(tmp_path: Path) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"valid model bytes")
    pin = _artifact_pin(model, _server_binary(tmp_path))
    starts: list[object] = []
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(False),
        artifact_pin=pin,
        popen=lambda *args, **kwargs: starts.append(args) or _Process(),
        health_check=lambda *_: True,
    )
    status = supervisor.start()
    assert status.state is RuntimeState.UNAVAILABLE
    assert starts == []


def test_supervisor_binds_manifest_authorization_to_exact_path_and_sha(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"signed synthetic model")
    expected_sha256 = hashlib.sha256(model.read_bytes()).hexdigest()
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)

    class RecordingGate(_Gate):
        authorized_artifact: tuple[Path, str] | None = None

        def assert_artifact_authorized(
            self, *, model_path: Path, expected_sha256: str, pin: QwenArtifactPin
        ) -> None:
            super().assert_artifact_authorized(
                model_path=model_path, expected_sha256=expected_sha256, pin=pin
            )
            self.authorized_artifact = (model_path, expected_sha256)

    gate = RecordingGate()
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=gate,
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: _Process(),
        health_check=lambda *_: True,
    )
    assert supervisor.start().state is RuntimeState.READY
    assert gate.authorized_artifact == (model.resolve(), expected_sha256)
    supervisor.stop()


def test_supervisor_fails_closed_when_signed_manifest_rejects_artifact(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"synthetic model")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)
    starts: list[bool] = []

    class RejectingArtifactGate(_Gate):
        def assert_artifact_authorized(
            self, *, model_path: Path, expected_sha256: str, pin: QwenArtifactPin
        ) -> None:
            del model_path, expected_sha256, pin
            raise PermissionError("artifact digest is absent from signed manifest")

    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=RejectingArtifactGate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    status = supervisor.start()
    assert status.state is RuntimeState.UNAVAILABLE
    assert "signed artifact manifest does not authorize" in status.reason
    assert starts == []


def test_supervisor_missing_or_mismatched_gguf_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "missing.gguf"
    original = tmp_path / "source.gguf"
    original.write_bytes(b"original model bytes")
    pin = _artifact_pin(original, _server_binary(tmp_path))
    starts: list[bool] = []
    supervisor = LlamaServerSupervisor(
        _config(missing),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    assert supervisor.start().state is RuntimeState.UNAVAILABLE
    assert starts == []


def test_supervisor_missing_llama_server_binary_stays_unavailable(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"valid model bytes")
    pin = _artifact_pin(model, _server_binary(tmp_path))
    starts: list[bool] = []
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: None)
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    status = supervisor.start()
    assert status.state is RuntimeState.UNAVAILABLE
    assert "binary is unavailable" in status.reason
    assert starts == []

    model.write_bytes(b"tampered")
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    assert supervisor.start().state is RuntimeState.UNAVAILABLE
    assert starts == []


def test_supervisor_rejects_runtime_binary_that_differs_from_signed_pin(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"valid model bytes")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)
    binary.write_bytes(b"substituted llama-server")
    starts: list[bool] = []
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    status = supervisor.start()
    assert status.state is RuntimeState.UNAVAILABLE
    assert "binary SHA-256" in status.reason
    assert starts == []


def test_supervisor_launches_cpu_only_with_bounds_health_checks_and_stops(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"valid model bytes")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)
    process = _Process()
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def fake_popen(*args: object, **kwargs: object) -> _Process:
        calls.append((args, kwargs))
        return process

    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    memory_gate = _MemoryGate()
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=memory_gate,
        popen=fake_popen,
        health_check=lambda url, timeout: url.endswith("/health"),
    )
    status = supervisor.start()
    assert status.state is RuntimeState.READY
    assert status.pid == process.pid
    command = calls[0][0][0]
    assert "--n-gpu-layers" in command and command[command.index("--n-gpu-layers") + 1] == "0"
    assert command[command.index("--parallel") + 1] == "1"
    assert command[command.index("--threads") + 1] == "4"
    assert command[command.index("--threads-batch") + 1] == "4"
    assert command[command.index("--ctx-size") + 1] == "2048"
    assert "--jinja" in command
    assert command[command.index("--chat-template-kwargs") + 1] == '{"enable_thinking":false}'
    assert command[command.index("--alias") + 1] == "qwen3-1.7b-q4_k_m"
    assert calls[0][1]["start_new_session"] is True
    assert "preexec_fn" not in calls[0][1]
    assert calls[0][1]["env"] == {"LANG": "C", "LC_ALL": "C"}
    assert memory_gate.checked_pids == [None, process.pid]
    assert supervisor.stop().state is RuntimeState.STANDBY
    assert process.terminated


def test_supervisor_health_timeout_terminates_process(tmp_path: Path, monkeypatch) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"valid model bytes")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)
    process = _Process()
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    ticks = iter([0.0, 0.0, 2.0])
    supervisor = LlamaServerSupervisor(
        _config(model, startup_timeout_seconds=1.0),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: process,
        health_check=lambda *_: False,
        monotonic=lambda: next(ticks),
        sleep=lambda _: None,
    )
    assert supervisor.start().state is RuntimeState.UNAVAILABLE
    assert process.terminated


def test_supervisor_refuses_to_start_without_a_cgroup_memory_gate(tmp_path: Path) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"synthetic model bytes")
    pin = _artifact_pin(model, _server_binary(tmp_path))
    starts: list[bool] = []
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        popen=lambda *args, **kwargs: starts.append(True) or _Process(),
    )
    status = supervisor.start()
    assert status.state is RuntimeState.UNAVAILABLE
    assert "cgroup v2 memory isolation is unavailable" in status.reason
    assert starts == []


def test_supervisor_refuses_start_when_memory_or_swap_limit_is_unsafe(tmp_path: Path) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"synthetic model bytes")
    pin = _artifact_pin(model, _server_binary(tmp_path))
    starts: list[bool] = []

    class BinaryAvailable:
        def __call__(self, *_args: object, **_kwargs: object) -> _Process:
            starts.append(True)
            return _Process()

    cases = (
        _cgroup_gate(tmp_path / "over-limit", memory_max="2500000001"),
        _cgroup_gate(tmp_path / "swap-enabled", swap_max="1"),
    )
    for memory_gate in cases:
        supervisor = LlamaServerSupervisor(
            _config(model),
            artifact_gate=_Gate(),
            artifact_pin=pin,
            memory_gate=memory_gate,
            popen=BinaryAvailable(),
        )
        assert supervisor.start().state is RuntimeState.UNAVAILABLE
    assert starts == []


def test_cgroup_v2_memory_gate_checks_finite_limit_no_swap_and_safe_path(tmp_path: Path) -> None:
    _cgroup_gate(tmp_path).assert_isolated(memory_limit_bytes=2_500_000_000)
    with pytest.raises(QwenUnavailable, match="memory.max exceeds"):
        _cgroup_gate(tmp_path / "high", memory_max="2500000001").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="swap must be disabled"):
        _cgroup_gate(tmp_path / "swap", swap_max="1").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="finite numeric limit"):
        _cgroup_gate(tmp_path / "unlimited", memory_max="max").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="membership path is invalid"):
        _cgroup_gate(tmp_path / "traversal", membership="0::/../../etc\n").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="2 GB target minimum"):
        _cgroup_gate(tmp_path / "too-small", memory_max="1999999999").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="dedicated cgroup"):
        _cgroup_gate(tmp_path / "root", membership="0::/\n").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )
    with pytest.raises(QwenUnavailable, match="recorded an OOM"):
        _cgroup_gate(tmp_path / "oom", oom_count="1").assert_isolated(
            memory_limit_bytes=2_500_000_000
        )


def test_cgroup_v2_gate_verifies_child_pid_membership(tmp_path: Path) -> None:
    gate = _cgroup_gate(
        tmp_path,
        child_membership="0::/creditshield-qwen\n",
    )
    gate.assert_isolated(memory_limit_bytes=2_500_000_000)
    gate.assert_isolated(memory_limit_bytes=2_500_000_000, pid=123)
    wrong_group = _cgroup_gate(
        tmp_path / "wrong-child",
        child_membership="0::/worker-default\n",
    )
    with pytest.raises(QwenUnavailable, match="dedicated Qwen inference cgroup"):
        wrong_group.assert_isolated(memory_limit_bytes=2_500_000_000, pid=123)


def test_supervisor_force_kills_process_that_does_not_stop_on_terminate(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"synthetic model bytes")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)

    class HungProcess(_Process):
        def __init__(self) -> None:
            super().__init__()
            self.killed = False

        def wait(self, timeout: float | None = None) -> int:
            if self.killed:
                self.returncode = -9
                return -9
            raise subprocess.TimeoutExpired("llama-server", timeout)

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

    process = HungProcess()
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: process,
        health_check=lambda *_: True,
    )
    assert supervisor.start().state is RuntimeState.READY
    assert supervisor.stop().state is RuntimeState.STANDBY
    assert process.killed


def test_supervisor_retains_unresponsive_process_reference_after_failed_kill(
    tmp_path: Path, monkeypatch
) -> None:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"synthetic model bytes")
    binary = _server_binary(tmp_path)
    pin = _artifact_pin(model, binary)

    class UnresponsiveProcess(_Process):
        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            return

        def wait(self, timeout: float | None = None) -> int:
            raise subprocess.TimeoutExpired("llama-server", timeout)

    process = UnresponsiveProcess()
    monkeypatch.setattr("creditshield.adapters.qwen.supervisor.shutil.which", lambda _: str(binary))
    supervisor = LlamaServerSupervisor(
        _config(model),
        artifact_gate=_Gate(),
        artifact_pin=pin,
        memory_gate=_MemoryGate(),
        popen=lambda *args, **kwargs: process,
        health_check=lambda *_: True,
    )
    assert supervisor.start().state is RuntimeState.READY
    stopped = supervisor.stop()
    assert stopped.state is RuntimeState.UNAVAILABLE
    assert stopped.pid == process.pid
    assert supervisor.status.pid == process.pid
