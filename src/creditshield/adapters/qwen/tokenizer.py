"""Exact Qwen chat-template token counting through llama-server."""

from __future__ import annotations

from collections.abc import Sequence

from creditshield.adapters.qwen.client import ArtifactAuthorizationGate, _validate_messages
from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.errors import QwenUnavailable
from creditshield.adapters.qwen.transport import LlamaServerHttpTransport


class LlamaServerTokenizer:
    """Count the fully rendered model template, including parsed special tokens.

    The supervisor pins the server binary and starts it with
    ``enable_thinking=false``. `/apply-template` therefore uses the same server
    template settings as the subsequent completion request.
    """

    def __init__(
        self,
        config: QwenRuntimeConfig,
        *,
        artifact_gate: ArtifactAuthorizationGate | None = None,
    ) -> None:
        self._config = config
        self._artifact_gate = artifact_gate
        self._transport = LlamaServerHttpTransport(config)

    def __call__(self, messages: Sequence[dict[str, str]]) -> int:
        if not self._config.enabled:
            raise QwenUnavailable("Qwen tokenizer is disabled")
        if self._artifact_gate is None:
            raise QwenUnavailable("Qwen tokenizer artifact authorization is unavailable")
        try:
            self._artifact_gate.assert_authorized()
        except Exception as exc:
            raise QwenUnavailable("Qwen tokenizer artifact authorization failed") from exc
        _validate_messages(messages)
        applied = self._transport.post_json("/apply-template", {"messages": list(messages)})
        prompt = applied.get("prompt")
        if set(applied) != {"prompt"} or not isinstance(prompt, str):
            raise QwenUnavailable("llama-server returned an invalid applied chat template")
        try:
            prompt_bytes = prompt.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise QwenUnavailable("llama-server chat template is not valid UTF-8") from exc
        if not prompt_bytes or len(prompt_bytes) > 65_536:
            raise QwenUnavailable("llama-server rendered template is empty or oversized")
        tokenized = self._transport.post_json(
            "/tokenize",
            {
                "content": prompt,
                "add_special": False,
                "parse_special": True,
                "with_pieces": False,
            },
        )
        tokens = tokenized.get("tokens")
        if (
            set(tokenized) != {"tokens"}
            or not isinstance(tokens, list)
            or any(type(token) is not int or token < 0 for token in tokens)
        ):
            raise QwenUnavailable("llama-server returned an invalid tokenization result")
        return len(tokens)
