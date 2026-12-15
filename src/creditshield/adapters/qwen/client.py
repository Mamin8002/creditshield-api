"""Small optional HTTP client for a separately managed local llama-server."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence, Set
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.plans import (
    QwenIntentResolution,
    validate_intent_plan,
)


class ArtifactAuthorizationGate(Protocol):
    """A trusted artifact subsystem must authorize the pinned signed GGUF manifest."""

    def assert_authorized(self) -> None: ...


class PinnedArtifactAuthorizationGate(ArtifactAuthorizationGate, Protocol):
    """Also bind the signed manifest decision to the exact local file and digest."""

    def assert_artifact_authorized(self, *, model_path: Path, expected_sha256: str) -> None: ...


class QwenUnavailable(RuntimeError):
    """Qwen is disabled, untrusted, unreachable, or returned an invalid response."""


class _RejectRedirectHandler(HTTPRedirectHandler):
    """Prevent prompt-bearing requests from being replayed to redirect targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class LlamaCppClient:
    """Calls only the local OpenAI-compatible chat-completions endpoint.

    No artifact verifier exists in this package. A caller must supply a gate backed
    by the trusted signed-manifest verification flow before any network request.
    """

    def __init__(
        self,
        config: QwenRuntimeConfig,
        *,
        artifact_gate: ArtifactAuthorizationGate | None = None,
    ) -> None:
        self._config = config
        self._artifact_gate = artifact_gate

    async def generate_plan(
        self,
        messages: Sequence[dict[str, str]],
        *,
        allowed_fact_reference_ids: set[str] | frozenset[str],
        allowed_catalog_fragment_ids: set[str] | frozenset[str],
        fact_reference_intents: Mapping[str, Set[str]],
        catalog_fragment_intents: Mapping[str, Set[str]],
    ) -> QwenIntentResolution:
        if not self._config.enabled:
            raise QwenUnavailable("Qwen runtime is disabled")
        if self._artifact_gate is None:
            raise QwenUnavailable("Qwen artifact authorization is unavailable")
        try:
            self._artifact_gate.assert_authorized()
        except Exception as exc:
            raise QwenUnavailable("Qwen artifact authorization failed") from exc

        _validate_messages(messages)

        payload = {
            "model": self._config.model,
            "messages": list(messages),
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_output_tokens,
            "stream": False,
            "response_format": {"type": "json_object"},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        try:
            response = await asyncio.to_thread(self._post_json, payload)
            returned_model = response.get("model")
            if not isinstance(returned_model, str) or returned_model != self._config.model:
                raise QwenUnavailable("llama-server returned a different model identity")
            content = _extract_content(response)
            plan = validate_intent_plan(
                content,
                allowed_fact_reference_ids=allowed_fact_reference_ids,
                allowed_catalog_fragment_ids=allowed_catalog_fragment_ids,
                fact_reference_intents=fact_reference_intents,
                catalog_fragment_intents=catalog_fragment_intents,
            )
            return QwenIntentResolution.accepted_by_local_llm(plan)
        except QwenUnavailable:
            raise
        except Exception as exc:
            raise QwenUnavailable("Qwen completion was unavailable or invalid") from exc

    def _post_json(self, payload: dict[str, object]) -> dict[str, object]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = Request(
            f"{self._config.base_url.rstrip('/')}/v1/chat/completions",
            data=body,
            headers=_request_headers(self._config.auth_token),
            method="POST",
        )
        try:
            # Prompts contain private explanation context. Ignore environment proxy
            # variables so a local endpoint cannot silently route through a proxy.
            opener = build_opener(ProxyHandler({}), _RejectRedirectHandler)
            with opener.open(request, timeout=self._config.timeout_seconds) as response:
                if response.status != 200:
                    raise QwenUnavailable("llama-server returned a non-success status")
                raw = response.read(self._config.max_response_bytes + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise QwenUnavailable("llama-server request failed") from exc
        if len(raw) > self._config.max_response_bytes:
            raise QwenUnavailable("llama-server response exceeded the configured limit")
        try:
            decoded = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise QwenUnavailable("llama-server returned malformed JSON") from exc
        if not isinstance(decoded, dict):
            raise QwenUnavailable("llama-server response must be a JSON object")
        return decoded


def _extract_content(response: dict[str, object]) -> str:
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise ValueError("completion response must contain exactly one choice")
    choice = choices[0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("completion did not finish normally")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ValueError("completion response has no message")
    if set(message) != {"role", "content"} or message.get("role") != "assistant":
        raise ValueError("completion message contains an unsupported field or role")
    content = message.get("content")
    if not isinstance(content, str) or not content:
        raise ValueError("completion content must be non-empty text")
    return content


def _request_headers(auth_token: str | None) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    return headers


def _validate_messages(messages: Sequence[dict[str, str]]) -> None:
    if not messages or len(messages) > 32:
        raise QwenUnavailable("Qwen prompt must contain 1..32 messages")
    total_bytes = 0
    for message in messages:
        if type(message) is not dict or set(message) != {"role", "content"}:
            raise QwenUnavailable("Qwen prompt messages must contain only role and content")
        if type(message["role"]) is not str or message["role"] not in {
            "system",
            "user",
            "assistant",
        }:
            raise QwenUnavailable("Qwen prompt contains an unsupported message role")
        if type(message["content"]) is not str or not message["content"]:
            raise QwenUnavailable("Qwen prompt message content must be non-empty text")
        try:
            total_bytes += len(message["content"].encode("utf-8"))
        except UnicodeEncodeError as exc:
            raise QwenUnavailable("Qwen prompt contains invalid Unicode text") from exc
    if total_bytes > 32_768:
        raise QwenUnavailable("Qwen prompt exceeds the 32 KiB transport limit")
