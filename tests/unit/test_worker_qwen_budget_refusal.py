from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast
from uuid import UUID, uuid4

import pytest

from creditshield.adapters.persistence.jobs import ClaimedExplanationJob
from creditshield.adapters.qwen import (
    LlamaCppClient,
    LlamaServerSupervisor,
    PromptMessage,
    QwenIntentPlan,
    QwenIntentResolution,
    RuntimeState,
    RuntimeStatus,
    TokenBudget,
)
from creditshield.adapters.qwen.tokens import QuestionTooLong, TokenCounter
from creditshield.worker import runtime
from creditshield.worker.qwen_executor import (
    QwenExecutionStore,
    QwenJobExecutor,
    QwenPromptContext,
)
from creditshield.worker.runtime import (
    JobExecutionReceipt,
    PermanentJobFailure,
    WorkerDatabase,
)


def _job() -> ClaimedExplanationJob:
    return ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), 1)


class _Supervisor:
    status = RuntimeStatus(RuntimeState.READY, "health check passed", 123)


class _Client:
    def __init__(self) -> None:
        self.generate_calls = 0

    async def generate_plan(self, *_args: object, **_kwargs: object) -> QwenIntentResolution:
        self.generate_calls += 1
        return QwenIntentResolution.accepted_by_local_llm(
            QwenIntentPlan(
                intent="REASON",
                fact_reference_ids=("fact-1",),
                catalog_fragment_ids=("fragment-1",),
                clarification_code="NONE",
            )
        )


class _Store:
    def __init__(self, messages: list[PromptMessage]) -> None:
        self.messages = messages
        self.persist_calls = 0
        self.revision_id = uuid4()

    async def load_prompt_context(
        self, _session: object, _job: ClaimedExplanationJob
    ) -> QwenPromptContext:
        return QwenPromptContext(
            messages=self.messages,
            allowed_fact_reference_ids=frozenset({"fact-1"}),
            allowed_catalog_fragment_ids=frozenset({"fragment-1"}),
            fact_reference_intents={"fact-1": frozenset({"REASON"})},
            catalog_fragment_intents={"fragment-1": frozenset({"REASON"})},
            revision_id=self.revision_id,
            revision_current=True,
            policy_version="policy-v1",
            policy_current=True,
            evidence_validated=True,
            catalog_validated=True,
        )

    async def persist_intent_plan(self, *_args: object, **_kwargs: object) -> UUID:
        self.persist_calls += 1
        return uuid4()


class _Database:
    @asynccontextmanager
    async def worker_transaction(self, *, job_id: object, worker_id: str) -> AsyncIterator[object]:
        assert job_id is not None
        assert worker_id == "budget-worker"
        yield object()


def _executor(
    messages: list[PromptMessage],
    *,
    counter: TokenCounter,
    budget: TokenBudget | None = None,
) -> tuple[QwenJobExecutor, _Client, _Store]:
    client, store = _Client(), _Store(messages)
    executor = QwenJobExecutor(
        supervisor=cast(LlamaServerSupervisor, _Supervisor()),
        client=cast(LlamaCppClient, client),
        store=cast(QwenExecutionStore, store),
        tokenizer=counter,
        budget=budget or TokenBudget(context_tokens=8, reserved_completion_tokens=2),
    )
    return executor, client, store


def test_mandatory_prompt_overflow_is_permanent_and_skips_model_and_persistence() -> None:
    executor, client, store = _executor(
        [PromptMessage("system", "mandatory policy", mandatory=True)],
        counter=lambda _messages: 7,
        budget=TokenBudget(context_tokens=8, reserved_completion_tokens=2),
    )
    with pytest.raises(PermanentJobFailure, match="PROMPT_BUDGET_EXCEEDED") as raised:
        asyncio.run(executor.execute(object(), _job()))
    assert isinstance(raised.value.__cause__, QuestionTooLong)
    assert client.generate_calls == 0
    assert store.persist_calls == 0


def test_message_count_overflow_is_permanent_and_skips_model_and_persistence() -> None:
    messages = [PromptMessage("user", f"mandatory-{index}", mandatory=True) for index in range(33)]
    executor, client, store = _executor(messages, counter=lambda _messages: 1)
    with pytest.raises(PermanentJobFailure, match="PROMPT_BUDGET_EXCEEDED"):
        asyncio.run(executor.execute(object(), _job()))
    assert client.generate_calls == 0
    assert store.persist_calls == 0


@pytest.mark.parametrize("invalid_count", [True, -1, 1.5, "4", None])
def test_invalid_token_counter_output_remains_value_error(invalid_count: object) -> None:
    executor, client, store = _executor(
        [PromptMessage("system", "mandatory policy", mandatory=True)],
        counter=cast(TokenCounter, lambda _messages: invalid_count),
    )
    with pytest.raises(ValueError, match="token counter") as raised:
        asyncio.run(executor.execute(object(), _job()))
    assert not isinstance(raised.value, PermanentJobFailure)
    assert client.generate_calls == 0
    assert store.persist_calls == 0


def test_under_budget_prompt_still_generates_and_persists_intent() -> None:
    executor, client, store = _executor(
        [
            PromptMessage("system", "policy", mandatory=True),
            PromptMessage("user", "current question", mandatory=True),
        ],
        counter=lambda _messages: 2,
    )
    receipt = asyncio.run(executor.execute(object(), _job()))
    assert isinstance(receipt, JobExecutionReceipt)
    assert receipt.output_persisted is True
    assert client.generate_calls == 1
    assert store.persist_calls == 1


def test_budget_refusal_completes_dead_once_without_retry_or_attempt_increment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor, client, store = _executor(
        [PromptMessage("system", "mandatory policy", mandatory=True)],
        counter=lambda _messages: 7,
        budget=TokenBudget(context_tokens=8, reserved_completion_tokens=2),
    )
    job = _job()
    completions: list[dict[str, object]] = []

    async def complete(_session: object, **kwargs: object) -> None:
        completions.append(kwargs)

    async def retry_path_must_not_run(*_args: object, **_kwargs: object) -> None:
        pytest.fail("permanent prompt-budget failure must not enter retry handling")

    monkeypatch.setattr(runtime, "complete_explanation_job", complete)
    monkeypatch.setattr(runtime, "_complete_if_retry_budget_exhausted", retry_path_must_not_run)

    completed = asyncio.run(
        runtime._process(
            cast(WorkerDatabase, _Database()),
            executor,
            job,
            worker_id="budget-worker",
            lease_seconds=30,
        )
    )

    assert completed is False
    assert len(completions) == 1
    assert completions[0]["job"] == job
    assert completions[0]["final_status"] == "DEAD"
    assert completions[0]["error_code"] == "PROMPT_BUDGET_EXCEEDED"
    assert job.fencing_token == 1
    assert client.generate_calls == 0
    assert store.persist_calls == 0
