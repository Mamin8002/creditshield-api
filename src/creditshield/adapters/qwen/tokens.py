"""Exact template-token budgeting with mandatory-message preservation."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

MessageRole = Literal["system", "user", "assistant"]
TokenCounter = Callable[[Sequence[dict[str, str]]], int]
MAX_PROMPT_MESSAGES = 32


class QuestionTooLong(ValueError):
    """The current question and mandatory prompt cannot fit the model context."""


@dataclass(frozen=True, slots=True)
class PromptMessage:
    role: MessageRole
    content: str
    mandatory: bool = False
    history: bool = False

    def __post_init__(self) -> None:
        if self.role not in ("system", "user", "assistant"):
            raise ValueError("prompt message role is unsupported")
        if type(self.content) is not str or not self.content:
            raise ValueError("prompt message content must be non-empty text")
        try:
            self.content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("prompt message content must be valid UTF-8 text") from exc
        if type(self.mandatory) is not bool or type(self.history) is not bool:
            raise ValueError("prompt message flags must be booleans")

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True, slots=True)
class TokenBudget:
    context_tokens: int = 2048
    reserved_completion_tokens: int = 256

    def __post_init__(self) -> None:
        if (
            type(self.context_tokens) is not int
            or type(self.reserved_completion_tokens) is not int
            or not 2 <= self.context_tokens <= 2048
            or not 1 <= self.reserved_completion_tokens <= 256
        ):
            raise ValueError("token budget must use context 2..2048 and completion 1..256")
        if self.reserved_completion_tokens >= self.context_tokens:
            raise ValueError("completion reservation must be smaller than context")

    @property
    def prompt_limit(self) -> int:
        return self.context_tokens - self.reserved_completion_tokens


def fit_prompt(
    messages: Sequence[PromptMessage],
    *,
    budget: TokenBudget,
    count_template_tokens: TokenCounter,
) -> list[dict[str, str]]:
    """Fit exact post-template tokens, dropping only oldest optional history turns.

    The injected counter must count the fully rendered llama.cpp/Qwen chat template,
    including its special tokens. There is deliberately no approximate fallback.
    """

    if not messages:
        raise ValueError("prompt must contain at least one message")
    if not callable(count_template_tokens):
        raise TypeError("a template-aware token counter is required")

    retained = list(messages)
    if any(not isinstance(message, PromptMessage) for message in retained):
        raise TypeError("prompt messages must be PromptMessage instances")
    while True:
        rendered = [message.as_dict() for message in retained]
        token_count = count_template_tokens(rendered)
        if isinstance(token_count, bool) or not isinstance(token_count, int) or token_count < 0:
            raise ValueError("template token counter must return a non-negative integer")
        if token_count <= budget.prompt_limit and len(rendered) <= MAX_PROMPT_MESSAGES:
            return rendered
        removable_turns = _optional_history_turns(retained)
        if not removable_turns:
            raise QuestionTooLong(
                "question and mandatory context exceed the token or message budget"
            )
        remove_indexes = set(removable_turns[0])
        retained = [
            message for index, message in enumerate(retained) if index not in remove_indexes
        ]


def _optional_history_turns(messages: Sequence[PromptMessage]) -> list[list[int]]:
    """Return oldest-first removable user/assistant history turns.

    A user turn and its assistant response are removed together, preventing a
    truncated prompt from retaining an answer whose question was discarded.
    Mandatory messages and non-history messages always split removable groups.
    """

    groups: list[list[int]] = []
    current: list[int] = []
    for index, message in enumerate(messages):
        removable = message.history and not message.mandatory
        if not removable:
            if current:
                groups.append(current)
                current = []
            continue
        if message.role == "user" and current:
            groups.append(current)
            current = []
        current.append(index)
    if current:
        groups.append(current)
    return groups
