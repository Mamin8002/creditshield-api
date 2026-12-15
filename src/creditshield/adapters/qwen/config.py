"""Bounded settings for the optional local Qwen3 llama.cpp service."""

from __future__ import annotations

import ipaddress
import math
from contextlib import suppress
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class QwenRuntimeConfig:
    """The conservative §9 runtime profile; disabled until artifacts are trusted."""

    enabled: bool = False
    base_url: str = "http://127.0.0.1:8080"
    model: str = "qwen3-1.7b-q4_k_m"
    context_tokens: int = 2048
    max_output_tokens: int = 256
    temperature: float = 0.3
    cpu_threads: int = 4
    parallel_slots: int = 1
    gpu_layers: int = 0
    timeout_seconds: float = 8.0
    max_response_bytes: int = 32_768
    allow_non_loopback: bool = False
    allowed_internal_hosts: tuple[str, ...] = ()
    auth_token: str | None = None
    model_path: str = ""
    server_binary: str = "llama-server"
    memory_limit_bytes: int = 2_500_000_000
    startup_timeout_seconds: float = 20.0

    def __post_init__(self) -> None:
        for name in ("enabled", "allow_non_loopback"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"Qwen {name} must be a boolean")
        integer_fields = (
            "context_tokens",
            "max_output_tokens",
            "cpu_threads",
            "parallel_slots",
            "gpu_layers",
            "max_response_bytes",
            "memory_limit_bytes",
        )
        for name in integer_fields:
            if type(getattr(self, name)) is not int:
                raise ValueError(f"Qwen {name} must be an integer")
        for name in ("temperature", "timeout_seconds", "startup_timeout_seconds"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"Qwen {name} must be finite numeric value")
        if not isinstance(self.base_url, str):
            raise ValueError("Qwen base_url must be text")
        if not isinstance(self.allowed_internal_hosts, tuple) or any(
            not isinstance(item, str) or not item.strip() for item in self.allowed_internal_hosts
        ):
            raise ValueError("Qwen allowed_internal_hosts must be a tuple of non-empty host names")
        if self.auth_token is not None and not isinstance(self.auth_token, str):
            raise ValueError("Qwen auth_token must be text or None")
        try:
            parsed = urlsplit(self.base_url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Qwen base_url has an invalid port or authority") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or port == 0
        ):
            raise ValueError("Qwen base_url must be an HTTP(S) origin without credentials or query")
        host = parsed.hostname.rstrip(".").lower()
        loopback = host == "localhost"
        with suppress(ValueError):
            loopback = loopback or ipaddress.ip_address(host).is_loopback
        if not loopback:
            if not self.allow_non_loopback:
                raise ValueError("Qwen service must use loopback unless internal access is enabled")
            allowed = {item.rstrip(".").lower() for item in self.allowed_internal_hosts}
            if host not in allowed:
                try:
                    address = ipaddress.ip_address(host)
                except ValueError:
                    address = None
                if address is None or not (address.is_private or address.is_link_local):
                    raise ValueError(
                        "Qwen non-loopback host must be private and explicitly allowlisted"
                    )
                raise ValueError("Qwen private host must be explicitly allowlisted")
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                address = None
            if address is not None and not (address.is_private or address.is_link_local):
                raise ValueError("Qwen allowlisted IP must be private or link-local")
            if address is None and not host.endswith((".internal", ".local")):
                raise ValueError("Qwen allowlisted DNS host must use an internal/local suffix")
            if not self.auth_token or not self.auth_token.strip():
                raise ValueError("Qwen non-loopback endpoint requires authentication")
        if not isinstance(self.model, str) or not self.model.strip() or len(self.model) > 128:
            raise ValueError("Qwen model identifier must contain 1..128 characters")
        if not 1 <= self.context_tokens <= 2048:
            raise ValueError("Qwen context_tokens must be in 1..2048")
        if not 1 <= self.max_output_tokens <= 256:
            raise ValueError("Qwen max_output_tokens must be in 1..256")
        if self.max_output_tokens >= self.context_tokens:
            raise ValueError("Qwen output reservation must be smaller than the context")
        if not 0.0 <= self.temperature <= 0.3:
            raise ValueError("Qwen temperature must be in 0..0.3")
        if not 1 <= self.cpu_threads <= 4:
            raise ValueError("Qwen cpu_threads must be in 1..4")
        if self.parallel_slots != 1:
            raise ValueError("Qwen parallel_slots is fixed at 1")
        if self.gpu_layers != 0:
            raise ValueError("Qwen GPU offload is disabled; gpu_layers must be 0")
        if not 0.1 <= self.timeout_seconds <= 30.0:
            raise ValueError("Qwen timeout_seconds must be in 0.1..30")
        if not 256 <= self.max_response_bytes <= 131_072:
            raise ValueError("Qwen max_response_bytes must be in 256..131072")
        if not 1_000_000_000 <= self.memory_limit_bytes <= 2_500_000_000:
            raise ValueError("Qwen memory_limit_bytes must be in 1e9..2.5e9")
        if not 1.0 <= self.startup_timeout_seconds <= 60.0:
            raise ValueError("Qwen startup_timeout_seconds must be in 1..60")
        if not isinstance(self.server_binary, str) or not self.server_binary.strip():
            raise ValueError("Qwen server_binary must be non-empty text")
        if not isinstance(self.model_path, str):
            raise ValueError("Qwen model_path must be text")

    @property
    def prompt_token_limit(self) -> int:
        """Maximum prompt tokens after reserving the configured completion budget."""

        return self.context_tokens - self.max_output_tokens
