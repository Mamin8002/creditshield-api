"""Bounded loopback HTTP transport shared by the Qwen client and tokenizer."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.errors import QwenUnavailable

_REQUEST_SLOT = threading.BoundedSemaphore(1)


class _RejectRedirectHandler(HTTPRedirectHandler):
    """Prevent prompt-bearing requests from being replayed to redirect targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class LlamaServerHttpTransport:
    """POST bounded JSON only to the small allowlist of local llama-server APIs."""

    _ALLOWED_ENDPOINTS = frozenset({"/v1/chat/completions", "/apply-template", "/tokenize"})

    def __init__(self, config: QwenRuntimeConfig) -> None:
        self._config = config
        self._opener = build_opener(ProxyHandler({}), _RejectRedirectHandler)

    def post_json(self, endpoint: str, payload: Mapping[str, object]) -> dict[str, object]:
        if endpoint not in self._ALLOWED_ENDPOINTS:
            raise QwenUnavailable("llama-server endpoint is not allowed")
        try:
            body = json.dumps(
                dict(payload), ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8", errors="strict")
        except (TypeError, ValueError, UnicodeEncodeError) as exc:
            raise QwenUnavailable("llama-server request is not valid bounded JSON") from exc
        if len(body) > 65_536:
            raise QwenUnavailable("llama-server request exceeded the 64 KiB transport limit")
        request = Request(
            f"{self._config.base_url.rstrip('/')}{endpoint}",
            data=body,
            headers=_request_headers(self._config.auth_token),
            method="POST",
        )
        deadline = time.monotonic() + self._config.timeout_seconds
        if not _REQUEST_SLOT.acquire(timeout=self._config.timeout_seconds):
            raise QwenUnavailable("Qwen inference request queue is full")
        try:
            # Explanation prompts are private. Ignore ambient proxy variables and
            # never forward content to a redirect target.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise QwenUnavailable("Qwen inference request queue timed out")
            with self._opener.open(request, timeout=remaining) as response:
                if response.status != 200:
                    raise QwenUnavailable("llama-server returned a non-success status")
                raw = response.read(self._config.max_response_bytes + 1)
        except QwenUnavailable:
            raise
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise QwenUnavailable("llama-server request failed") from exc
        finally:
            _REQUEST_SLOT.release()
        if time.monotonic() > deadline:
            raise QwenUnavailable("llama-server request exceeded the configured timeout")
        if len(raw) > self._config.max_response_bytes:
            raise QwenUnavailable("llama-server response exceeded the configured limit")
        try:
            decoded = json.loads(
                raw,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise QwenUnavailable("llama-server returned malformed JSON") from exc
        if not isinstance(decoded, dict):
            raise QwenUnavailable("llama-server response must be a JSON object")
        return cast(dict[str, object], decoded)


def _request_headers(auth_token: str | None) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    return headers


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object keys are forbidden")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> None:
    raise ValueError(f"non-finite JSON value is forbidden: {value}")
