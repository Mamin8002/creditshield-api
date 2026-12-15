"""Fail-closed, CPU-only lifecycle manager for a local llama-server process."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import shutil
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.errors import QwenUnavailable
from creditshield.adapters.qwen.manifest import (
    QwenArtifactAuthorizationGate,
    QwenArtifactPin,
)


class RuntimeState(StrEnum):
    STANDBY = "standby"
    STARTING = "starting"
    READY = "ready"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class RuntimeStatus:
    state: RuntimeState
    reason: str
    pid: int | None = None


class ProcessLike(Protocol):
    pid: int

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class MemoryIsolationGate(Protocol):
    """Proves the supervisor process is already inside a bounded no-swap cgroup."""

    def assert_isolated(self, *, memory_limit_bytes: int, pid: int | None = None) -> None: ...


class CgroupV2MemoryGate:
    """Check the current cgroup v2 memory boundary before starting inference."""

    def __init__(
        self,
        *,
        cgroup_root: Path = Path("/sys/fs/cgroup"),
        membership_file: Path = Path("/proc/self/cgroup"),
        proc_root: Path = Path("/proc"),
        expected_cgroup_name: str = "creditshield-qwen",
    ) -> None:
        if not expected_cgroup_name or "/" in expected_cgroup_name:
            raise ValueError("expected Qwen cgroup name must be one path component")
        self._cgroup_root = cgroup_root
        self._membership_file = membership_file
        self._proc_root = proc_root
        self._expected_cgroup_name = expected_cgroup_name

    def assert_isolated(self, *, memory_limit_bytes: int, pid: int | None = None) -> None:
        if type(memory_limit_bytes) is not int or memory_limit_bytes <= 0:
            raise QwenUnavailable("Qwen cgroup memory limit is invalid")
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise QwenUnavailable("Qwen process ID is invalid for cgroup verification")
        try:
            membership_file = (
                self._proc_root / str(pid) / "cgroup" if pid is not None else self._membership_file
            )
            memberships = [
                line.partition("::")[2]
                for line in membership_file.read_text(encoding="ascii").splitlines()
                if line.startswith("0::")
            ]
            if len(memberships) != 1 or not memberships[0].startswith("/"):
                raise QwenUnavailable("unified cgroup v2 membership is unavailable")
            relative = Path(memberships[0].lstrip("/"))
            if not relative.parts or ".." in relative.parts:
                raise QwenUnavailable("dedicated cgroup membership path is invalid")
            root = self._cgroup_root.resolve(strict=True)
            cgroup = (root / relative).resolve(strict=True)
            if not cgroup.is_relative_to(root):
                raise QwenUnavailable("cgroup membership escapes the cgroup root")
            if cgroup.name != self._expected_cgroup_name:
                raise QwenUnavailable("process is outside the dedicated Qwen inference cgroup")
            memory_max = _read_cgroup_integer(cgroup / "memory.max")
            swap_max = _read_cgroup_integer(cgroup / "memory.swap.max")
            _read_cgroup_integer(cgroup / "memory.peak")
            # These files are required so operators can inspect the actual limit,
            # peak and OOM counters for this same cgroup.
            events = (cgroup / "memory.events").read_text(encoding="ascii").splitlines()
            event_counts: dict[str, int] = {}
            for line in events:
                parts = line.split()
                if len(parts) != 2 or not parts[1].isdecimal():
                    raise QwenUnavailable("cgroup memory OOM telemetry is malformed")
                event_counts[parts[0]] = int(parts[1])
            if not {"oom", "oom_kill"}.issubset(event_counts):
                raise QwenUnavailable("cgroup memory OOM telemetry is unavailable")
            if event_counts["oom"] or event_counts["oom_kill"]:
                raise QwenUnavailable("Qwen inference cgroup has recorded an OOM event")
            if memory_max < 2_000_000_000:
                raise QwenUnavailable("Qwen cgroup memory.max is below the 2 GB target minimum")
            if memory_max > memory_limit_bytes:
                raise QwenUnavailable("cgroup memory.max exceeds the configured Qwen ceiling")
            if swap_max != 0:
                raise QwenUnavailable("Qwen inference cgroup swap must be disabled")
        except QwenUnavailable:
            raise
        except (OSError, UnicodeError, ValueError) as exc:
            raise QwenUnavailable("Qwen cgroup v2 memory isolation could not be verified") from exc


def _read_cgroup_integer(path: Path) -> int:
    value = path.read_text(encoding="ascii").strip()
    if not value.isdecimal():
        raise QwenUnavailable("Qwen cgroup memory controller must have a finite numeric limit")
    return int(value)


class LlamaServerSupervisor:
    """Starts llama-server only after manifest authorization and a GGUF hash check."""

    def __init__(
        self,
        config: QwenRuntimeConfig,
        *,
        artifact_gate: QwenArtifactAuthorizationGate,
        artifact_pin: QwenArtifactPin,
        memory_gate: MemoryIsolationGate | None = None,
        popen: Callable[..., ProcessLike] = subprocess.Popen,
        health_check: Callable[[str, float], bool] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(artifact_pin, QwenArtifactPin):
            raise ValueError("a trusted immutable Qwen artifact pin is required")
        self._config = config
        self._gate = artifact_gate
        self._artifact_pin = artifact_pin
        self._memory_gate = memory_gate
        self._popen = popen
        self._health_check = health_check or _health_check
        self._monotonic = monotonic
        self._sleep = sleep
        self._process: ProcessLike | None = None
        self._status = RuntimeStatus(RuntimeState.STANDBY, "not started")
        self._lock = threading.RLock()

    @property
    def status(self) -> RuntimeStatus:
        with self._lock:
            process = self._process
            if process is not None:
                try:
                    exited = process.poll() is not None
                except OSError:
                    return self._set(
                        RuntimeState.UNAVAILABLE,
                        "llama-server process status could not be verified",
                        process.pid,
                    )
                if exited:
                    self._process = None
                    self._status = RuntimeStatus(RuntimeState.UNAVAILABLE, "llama-server exited")
            return self._status

    def start(self) -> RuntimeStatus:
        with self._lock:
            return self._start_locked()

    def _start_locked(self) -> RuntimeStatus:
        if not self._config.enabled:
            stopped = self.stop()
            if stopped.state is RuntimeState.UNAVAILABLE:
                return stopped
            return self._set(RuntimeState.STANDBY, "Qwen is disabled")
        if self._process is not None:
            try:
                process_running = self._process.poll() is None
            except OSError:
                return self._set(
                    RuntimeState.UNAVAILABLE,
                    "llama-server process status could not be verified",
                    self._process.pid,
                )
            if process_running:
                return self.status
            self._process = None
            self._status = RuntimeStatus(RuntimeState.UNAVAILABLE, "llama-server exited")
        try:
            self._gate.assert_authorized()
            if self._memory_gate is None:
                raise QwenUnavailable("dedicated cgroup v2 memory isolation is unavailable")
            self._memory_gate.assert_isolated(memory_limit_bytes=self._config.memory_limit_bytes)
            configured_model_path = Path(self._config.model_path).expanduser()
            if configured_model_path.is_symlink():
                raise QwenUnavailable("GGUF artifact path must not be a symbolic link")
            model_path = configured_model_path.resolve(strict=True)
            model_stat = model_path.stat()
            if not stat.S_ISREG(model_stat.st_mode) or model_stat.st_mode & 0o022:
                raise QwenUnavailable("GGUF artifact permissions or file type are unsafe")
            if model_stat.st_size != self._artifact_pin.model_size_bytes:
                raise QwenUnavailable("GGUF artifact is missing or empty")
            digest = hashlib.sha256()
            with model_path.open("rb") as artifact:
                for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != self._artifact_pin.model_sha256:
                raise QwenUnavailable("GGUF SHA-256 does not match the authorized pin")
            try:
                self._gate.assert_artifact_authorized(
                    model_path=model_path,
                    expected_sha256=self._artifact_pin.model_sha256,
                    pin=self._artifact_pin,
                )
            except Exception as exc:
                raise QwenUnavailable(
                    "signed artifact manifest does not authorize the pinned GGUF"
                ) from exc
            resolved_binary = shutil.which(self._config.server_binary)
            if resolved_binary is None:
                raise QwenUnavailable("llama-server binary is unavailable")
            binary_candidate = Path(resolved_binary)
            if binary_candidate.is_symlink():
                raise QwenUnavailable("llama-server binary path must not be a symbolic link")
            binary_path = binary_candidate.resolve(strict=True)
            binary_stat = binary_path.stat()
            if (
                not stat.S_ISREG(binary_stat.st_mode)
                or not binary_stat.st_mode & 0o111
                or binary_stat.st_mode & 0o022
            ):
                raise QwenUnavailable("llama-server binary permissions or file type are unsafe")
            binary_digest = hashlib.sha256()
            with binary_path.open("rb") as binary_stream:
                for chunk in iter(lambda: binary_stream.read(1024 * 1024), b""):
                    binary_digest.update(chunk)
            if binary_digest.hexdigest() != self._artifact_pin.llama_server_sha256:
                raise QwenUnavailable("llama-server binary SHA-256 does not match its signed pin")
            try:
                self._gate.assert_runtime_authorized(
                    server_path=binary_path,
                    expected_sha256=self._artifact_pin.llama_server_sha256,
                    pin=self._artifact_pin,
                )
            except Exception as exc:
                raise QwenUnavailable(
                    "signed artifact manifest does not authorize the llama-server runtime"
                ) from exc
            parsed_host = "127.0.0.1"
            port = _loopback_port(self._config.base_url)
            command = [
                str(binary_path),
                "--model",
                str(model_path),
                "--alias",
                self._config.model,
                "--host",
                parsed_host,
                "--port",
                str(port),
                "--ctx-size",
                str(self._config.context_tokens),
                "--threads",
                str(self._config.cpu_threads),
                "--threads-batch",
                str(self._config.cpu_threads),
                "--parallel",
                "1",
                "--n-gpu-layers",
                "0",
                "--jinja",
                "--chat-template-kwargs",
                json.dumps({"enable_thinking": False}, separators=(",", ":")),
                "--no-webui",
            ]
            self._set(RuntimeState.STARTING, "starting authorized local model")
            kwargs: dict[str, object] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
                "start_new_session": True,
                # The model server receives no API/DB credentials or arbitrary
                # environment inherited from the worker process.
                "env": {"LANG": "C", "LC_ALL": "C"},
            }
            self._process = self._popen(command, **kwargs)
            self._memory_gate.assert_isolated(
                memory_limit_bytes=self._config.memory_limit_bytes,
                pid=self._process.pid,
            )
            deadline = self._monotonic() + self._config.startup_timeout_seconds
            health_url = f"http://127.0.0.1:{port}/health"
            while self._monotonic() < deadline:
                if self._process.poll() is not None:
                    raise QwenUnavailable("llama-server exited during startup")
                if self._health_check(health_url, min(1.0, self._config.timeout_seconds)):
                    if self._process.poll() is not None:
                        raise QwenUnavailable("llama-server exited after its health check")
                    return self._set(RuntimeState.READY, "health check passed", self._process.pid)
                self._sleep(0.1)
            raise QwenUnavailable("llama-server health check timed out")
        except Exception as exc:
            cleanup = self.stop()
            if cleanup.state is RuntimeState.UNAVAILABLE and cleanup.pid is not None:
                return cleanup
            reason = str(exc) if isinstance(exc, QwenUnavailable) else "runtime startup failed"
            return self._set(RuntimeState.UNAVAILABLE, reason)

    def stop(self) -> RuntimeStatus:
        with self._lock:
            process = self._process
            if process is None:
                return self._set(RuntimeState.STANDBY, "stopped")
            try:
                running = process.poll() is None
            except OSError:
                return self._set(
                    RuntimeState.UNAVAILABLE,
                    "llama-server process status could not be verified during shutdown",
                    process.pid,
                )
            if running:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                except OSError:
                    return self._set(
                        RuntimeState.UNAVAILABLE,
                        "llama-server could not be sent a termination signal",
                        process.pid,
                    )
                try:
                    process.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    except OSError:
                        return self._set(
                            RuntimeState.UNAVAILABLE,
                            "llama-server could not be sent a kill signal",
                            process.pid,
                        )
                    try:
                        process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        return self._set(
                            RuntimeState.UNAVAILABLE,
                            "llama-server did not exit after forced termination",
                            process.pid,
                        )
                except OSError:
                    try:
                        still_running = process.poll() is None
                    except OSError:
                        still_running = True
                    if still_running:
                        return self._set(
                            RuntimeState.UNAVAILABLE,
                            "llama-server could not be reaped after termination",
                            process.pid,
                        )
            self._process = None
            return self._set(RuntimeState.STANDBY, "stopped")

    def _set(self, state: RuntimeState, reason: str, pid: int | None = None) -> RuntimeStatus:
        self._status = RuntimeStatus(state, reason, pid)
        return self._status


def _loopback_port(base_url: str) -> int:
    from urllib.parse import urlsplit

    parsed = urlsplit(base_url)
    try:
        host = parsed.hostname or ""
        if parsed.scheme != "http":
            raise ValueError
        if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
            raise ValueError
    except ValueError as exc:
        raise QwenUnavailable("llama-server supervisor binds loopback only") from exc
    return parsed.port or (443 if parsed.scheme == "https" else 80)


def _health_check(url: str, timeout: float) -> bool:
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(url, timeout=timeout) as response:
            return response.status == 200 and len(response.read(1024)) <= 1024
    except (OSError, URLError, TimeoutError):
        return False
