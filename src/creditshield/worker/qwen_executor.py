"""Worker adapter that persists validated Qwen intent plans through injected ports."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol
from uuid import UUID

from creditshield.adapters.persistence.jobs import ClaimedExplanationJob
from creditshield.adapters.qwen import (
    LlamaCppClient,
    PromptMessage,
    QuestionTooLong,
    QwenIntentPlan,
    QwenIntentResolution,
    QwenUnavailable,
    TokenBudget,
    fit_prompt,
)
from creditshield.adapters.qwen.plans import IntentSource, QwenIntent
from creditshield.adapters.qwen.supervisor import LlamaServerSupervisor, RuntimeState
from creditshield.adapters.qwen.tokens import TokenCounter
from creditshield.worker.runtime import JobExecutionReceipt, PermanentJobFailure


@dataclass(frozen=True, slots=True)
class QwenPromptContext:
    messages: Sequence[PromptMessage]
    allowed_fact_reference_ids: frozenset[str]
    allowed_catalog_fragment_ids: frozenset[str]
    fact_reference_intents: Mapping[str, frozenset[QwenIntent]]
    catalog_fragment_intents: Mapping[str, frozenset[QwenIntent]]
    revision_id: UUID
    revision_current: bool
    policy_version: str
    policy_current: bool
    evidence_validated: bool
    catalog_validated: bool

    def __post_init__(self) -> None:
        if not isinstance(self.revision_id, UUID):
            raise ValueError("Qwen context requires the persisted revision ID")
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("Qwen context requires a current disclosure policy version")
        if (
            not isinstance(self.messages, Sequence)
            or not self.messages
            or any(not isinstance(message, PromptMessage) for message in self.messages)
        ):
            raise ValueError("Qwen context requires typed prompt messages")
        object.__setattr__(self, "messages", tuple(self.messages))
        for field_name in ("allowed_fact_reference_ids", "allowed_catalog_fragment_ids"):
            identifiers = getattr(self, field_name)
            if not isinstance(identifiers, frozenset) or any(
                type(item) is not str or not item or len(item) > 96 for item in identifiers
            ):
                raise ValueError(f"Qwen context {field_name} must be a frozen set of IDs")
        object.__setattr__(
            self,
            "fact_reference_intents",
            _freeze_semantic_allowlist(
                self.allowed_fact_reference_ids, self.fact_reference_intents, "fact"
            ),
        )
        object.__setattr__(
            self,
            "catalog_fragment_intents",
            _freeze_semantic_allowlist(
                self.allowed_catalog_fragment_ids,
                self.catalog_fragment_intents,
                "catalog",
            ),
        )
        if any(
            type(value) is not bool
            for value in (
                self.revision_current,
                self.policy_current,
                self.evidence_validated,
                self.catalog_validated,
            )
        ):
            raise ValueError("Qwen context validation results must be booleans")


class QwenExecutionStore(Protocol):
    async def load_prompt_context(
        self, session: object, job: ClaimedExplanationJob
    ) -> QwenPromptContext: ...

    async def persist_intent_plan(
        self,
        session: object,
        job: ClaimedExplanationJob,
        plan: QwenIntentPlan,
        *,
        expected_revision_id: UUID,
        expected_policy_version: str,
    ) -> UUID: ...


class QwenJobExecutor:
    """Runs only structured intent recognition; Core remains responsible for client text."""

    def __init__(
        self,
        *,
        supervisor: LlamaServerSupervisor,
        client: LlamaCppClient,
        store: QwenExecutionStore,
        tokenizer: TokenCounter,
        budget: TokenBudget | None = None,
    ) -> None:
        self._supervisor = supervisor
        self._client = client
        self._store = store
        self._tokenizer = tokenizer
        self._budget = budget or TokenBudget()

    def is_authorized(self) -> bool:
        return self._supervisor.status.state is RuntimeState.READY

    def close(self) -> None:
        """Stop the shared local model process when the worker is shutting down."""

        self._supervisor.stop()

    async def execute(self, session: object, job: ClaimedExplanationJob) -> JobExecutionReceipt:
        if not self.is_authorized():
            raise QwenUnavailable("Qwen runtime is not ready")
        context = await self._store.load_prompt_context(session, job)
        _assert_context_is_current(context)
        try:
            messages = await asyncio.to_thread(
                fit_prompt,
                context.messages,
                budget=self._budget,
                count_template_tokens=self._tokenizer,
            )
        except QuestionTooLong as exc:
            raise PermanentJobFailure("PROMPT_BUDGET_EXCEEDED") from exc
        resolution = await self._client.generate_plan(
            messages,
            allowed_fact_reference_ids=context.allowed_fact_reference_ids,
            allowed_catalog_fragment_ids=context.allowed_catalog_fragment_ids,
            fact_reference_intents=context.fact_reference_intents,
            catalog_fragment_intents=context.catalog_fragment_intents,
        )
        if (
            not isinstance(resolution, QwenIntentResolution)
            or resolution.intent_source is not IntentSource.LOCAL_LLM
            or resolution.plan is None
        ):
            raise QwenUnavailable("template fallback is not a successful Qwen intent result")
        if not self.is_authorized():
            raise QwenUnavailable("Qwen runtime became unavailable during inference")
        fresh_context = await self._store.load_prompt_context(session, job)
        _assert_context_is_current(fresh_context)
        if not _same_execution_context(context, fresh_context):
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        output_id = await self._store.persist_intent_plan(
            session,
            job,
            resolution.plan,
            expected_revision_id=context.revision_id,
            expected_policy_version=context.policy_version,
        )
        # A Qwen intent plan is useful structured internal output, but it is not a
        # verified client projection. The lifecycle gate will fail this explanation
        # closed until typed evidence, catalog and current-policy projection support
        # is provided by a trusted persistence adapter.
        return JobExecutionReceipt(
            output_id=output_id,
            output_persisted=True,
            source="local_llm",
            result_kind="intent_plan",
        )


def _freeze_semantic_allowlist(
    allowed_ids: frozenset[str],
    compatibility: Mapping[str, frozenset[QwenIntent]],
    label: str,
) -> Mapping[str, frozenset[QwenIntent]]:
    if not isinstance(compatibility, Mapping) or set(compatibility) != set(allowed_ids):
        raise ValueError(f"every allowed Qwen {label} ID needs semantic compatibility")
    allowed_intents = {"REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA"}
    frozen: dict[str, frozenset[QwenIntent]] = {}
    for identifier, intents in compatibility.items():
        if (
            type(identifier) is not str
            or not identifier
            or len(identifier) > 96
            or not isinstance(intents, (set, frozenset))
            or not intents
            or not set(intents).issubset(allowed_intents)
        ):
            raise ValueError(f"Qwen {label} semantic compatibility is malformed")
        frozen[identifier] = frozenset(intents)
    return MappingProxyType(frozen)


def _assert_context_is_current(context: QwenPromptContext) -> None:
    if not all(
        (
            context.revision_current,
            context.policy_current,
            context.evidence_validated,
            context.catalog_validated,
        )
    ):
        raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")


def _same_execution_context(left: QwenPromptContext, right: QwenPromptContext) -> bool:
    return (
        left.revision_id == right.revision_id
        and left.policy_version == right.policy_version
        and tuple(left.messages) == tuple(right.messages)
        and left.allowed_fact_reference_ids == right.allowed_fact_reference_ids
        and left.allowed_catalog_fragment_ids == right.allowed_catalog_fragment_ids
        and dict(left.fact_reference_intents) == dict(right.fact_reference_intents)
        and dict(left.catalog_fragment_intents) == dict(right.catalog_fragment_intents)
    )
