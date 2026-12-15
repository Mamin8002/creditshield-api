from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.jobs import ClaimedExplanationJob
from creditshield.adapters.qwen import (
    IntentSource,
    PromptMessage,
    QwenIntentPlan,
    QwenIntentResolution,
    QwenUnavailable,
    RuntimeState,
    RuntimeStatus,
)
from creditshield.adapters.qwen.tokens import TokenBudget
from creditshield.worker.qwen_executor import QwenJobExecutor, QwenPromptContext
from creditshield.worker.runtime import PermanentJobFailure


class _Supervisor:
    def __init__(self) -> None:
        self.status = RuntimeStatus(RuntimeState.READY, "health check passed", 123)
        self.stopped = False

    def stop(self):
        self.stopped = True


class _Client:
    def __init__(
        self, *, after_generate=None, resolution: QwenIntentResolution | None = None
    ) -> None:
        self.messages = None
        self.fact_reference_intents = None
        self.catalog_fragment_intents = None
        self.after_generate = after_generate
        self.resolution = resolution or QwenIntentResolution.accepted_by_local_llm(
            QwenIntentPlan(
                intent="REASON",
                fact_reference_ids=("fact-1",),
                catalog_fragment_ids=("fragment-1",),
                clarification_code="NONE",
            )
        )

    async def generate_plan(
        self,
        messages,
        *,
        allowed_fact_reference_ids,
        allowed_catalog_fragment_ids,
        fact_reference_intents,
        catalog_fragment_intents,
    ):
        self.messages = messages
        assert allowed_fact_reference_ids == {"fact-1"}
        assert allowed_catalog_fragment_ids == {"fragment-1"}
        self.fact_reference_intents = fact_reference_intents
        self.catalog_fragment_intents = catalog_fragment_intents
        if self.after_generate is not None:
            self.after_generate()
        return self.resolution


class _Store:
    def __init__(self) -> None:
        self.persisted = None
        self.revision_id = uuid4()
        self.policy_version = "policy-v1"
        self.context_loads = 0
        self.persist_arguments = None

    async def load_prompt_context(self, session, job):
        assert session is not None
        self.context_loads += 1
        return QwenPromptContext(
            messages=[
                PromptMessage("system", "strict policy", mandatory=True),
                PromptMessage("user", "old turn", history=True),
                PromptMessage("user", "current question", mandatory=True),
            ],
            allowed_fact_reference_ids=frozenset({"fact-1"}),
            allowed_catalog_fragment_ids=frozenset({"fragment-1"}),
            fact_reference_intents={"fact-1": frozenset({"REASON"})},
            catalog_fragment_intents={"fragment-1": frozenset({"REASON"})},
            revision_id=self.revision_id,
            revision_current=True,
            policy_version=self.policy_version,
            policy_current=True,
            evidence_validated=True,
            catalog_validated=True,
        )

    async def persist_intent_plan(
        self, session, job, plan, *, expected_revision_id, expected_policy_version
    ):
        assert session is not None
        self.persisted = plan
        self.persist_arguments = (expected_revision_id, expected_policy_version)
        return uuid4()


def test_executor_fits_template_tokens_and_persists_only_structured_plan() -> None:
    supervisor, client, store = _Supervisor(), _Client(), _Store()
    executor = QwenJobExecutor(
        supervisor=supervisor,
        client=client,
        store=store,
        tokenizer=lambda messages: sum(len(item["content"]) for item in messages),
        budget=TokenBudget(context_tokens=46, reserved_completion_tokens=16),
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    receipt = asyncio.run(executor.execute(object(), job))
    assert receipt.output_persisted is True
    assert receipt.source == "local_llm"
    assert receipt.result_kind == "intent_plan"
    assert isinstance(store.persisted, QwenIntentPlan)
    assert store.persist_arguments == (store.revision_id, "policy-v1")
    assert store.context_loads == 2
    assert client.fact_reference_intents == {"fact-1": frozenset({"REASON"})}
    assert client.catalog_fragment_intents == {"fragment-1": frozenset({"REASON"})}
    assert [message["content"] for message in client.messages] == [
        "strict policy",
        "current question",
    ]
    assert not hasattr(store.persisted, "content")
    executor.close()
    assert supervisor.stopped


def test_executor_refuses_to_call_model_when_runtime_is_not_ready() -> None:
    supervisor = SimpleNamespace(status=RuntimeStatus(RuntimeState.STANDBY, "missing GGUF"))
    client, store = _Client(), _Store()
    executor = QwenJobExecutor(
        supervisor=supervisor,
        client=client,
        store=store,
        tokenizer=lambda messages: 1,
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    with pytest.raises(QwenUnavailable, match="not ready"):
        asyncio.run(executor.execute(object(), job))
    assert client.messages is None
    assert store.persisted is None


def test_executor_refuses_stale_policy_or_unvalidated_evidence_before_model_call() -> None:
    class StalePolicyStore(_Store):
        async def load_prompt_context(self, session, job):
            context = await super().load_prompt_context(session, job)
            return QwenPromptContext(
                messages=context.messages,
                allowed_fact_reference_ids=context.allowed_fact_reference_ids,
                allowed_catalog_fragment_ids=context.allowed_catalog_fragment_ids,
                fact_reference_intents=context.fact_reference_intents,
                catalog_fragment_intents=context.catalog_fragment_intents,
                revision_id=context.revision_id,
                revision_current=True,
                policy_version=context.policy_version,
                policy_current=False,
                evidence_validated=True,
                catalog_validated=True,
            )

    client, store = _Client(), StalePolicyStore()
    executor = QwenJobExecutor(
        supervisor=_Supervisor(),
        client=client,
        store=store,
        tokenizer=lambda messages: 1,
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    with pytest.raises(PermanentJobFailure, match="TYPED_CONTEXT_UNAVAILABLE"):
        asyncio.run(executor.execute(object(), job))
    assert client.messages is None
    assert store.persisted is None


def test_executor_rechecks_revision_and_policy_after_model_response() -> None:
    class ChangedContextStore(_Store):
        async def load_prompt_context(self, session, job):
            if self.context_loads == 1:
                self.policy_version = "policy-v2"
            return await super().load_prompt_context(session, job)

    supervisor, client, store = _Supervisor(), _Client(), ChangedContextStore()
    executor = QwenJobExecutor(
        supervisor=supervisor,
        client=client,
        store=store,
        tokenizer=lambda messages: 1,
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    with pytest.raises(PermanentJobFailure, match="TYPED_CONTEXT_UNAVAILABLE"):
        asyncio.run(executor.execute(object(), job))
    assert store.context_loads == 2
    assert store.persisted is None


def test_executor_rechecks_runtime_authorization_after_inference() -> None:
    supervisor = _Supervisor()

    def revoke_runtime() -> None:
        supervisor.status = RuntimeStatus(RuntimeState.UNAVAILABLE, "process exited")

    client, store = _Client(after_generate=revoke_runtime), _Store()
    executor = QwenJobExecutor(
        supervisor=supervisor,
        client=client,
        store=store,
        tokenizer=lambda messages: 1,
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    with pytest.raises(QwenUnavailable, match="became unavailable"):
        asyncio.run(executor.execute(object(), job))
    assert store.context_loads == 1
    assert store.persisted is None


def test_executor_never_persists_template_fallback_as_qwen_success() -> None:
    supervisor = _Supervisor()
    template_client = _Client(resolution=QwenIntentResolution.template_fallback())
    store = _Store()
    executor = QwenJobExecutor(
        supervisor=supervisor,
        client=template_client,
        store=store,
        tokenizer=lambda messages: 1,
    )
    job = ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)
    with pytest.raises(QwenUnavailable, match="template fallback"):
        asyncio.run(executor.execute(object(), job))
    assert store.persisted is None
    assert template_client.resolution.intent_source is IntentSource.TEMPLATE
