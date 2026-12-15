from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from creditshield.adapters.qwen import (
    IntentSource,
    LlamaCppClient,
    PromptMessage,
    QuestionTooLong,
    QwenIntentResolution,
    QwenRuntimeConfig,
    QwenUnavailable,
    TokenBudget,
    fit_prompt,
    validate_intent_plan,
)
from creditshield.adapters.qwen.client import _extract_content
from creditshield.adapters.qwen.plans import InvalidIntentPlan


def _plan_json(**overrides: Any) -> str:
    value: dict[str, Any] = {
        "intent": "REASON",
        "fact_reference_ids": ["fact-1"],
        "catalog_fragment_ids": ["reason-unknown"],
        "clarification_code": "NONE",
    }
    value.update(overrides)
    return json.dumps(value)


def _intent_map(identifiers: set[str] | frozenset[str]) -> dict[str, frozenset[str]]:
    return {
        identifier: frozenset({"REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA"})
        for identifier in identifiers
    }


def test_qwen_runtime_defaults_match_conservative_cpu_profile_and_are_disabled() -> None:
    config = QwenRuntimeConfig()
    assert config.enabled is False
    assert config.context_tokens == 2048
    assert config.max_output_tokens == 256
    assert config.temperature == 0.3
    assert config.cpu_threads == 4
    assert config.parallel_slots == 1
    assert config.gpu_layers == 0
    assert config.prompt_token_limit == 1792


@pytest.mark.parametrize(
    "kwargs",
    [
        {"context_tokens": 1024},
        {"context_tokens": 2049},
        {"max_output_tokens": 128},
        {"max_output_tokens": 257},
        {"max_output_tokens": 2048},
        {"temperature": 0.2},
        {"temperature": 0.31},
        {"cpu_threads": 3},
        {"cpu_threads": 5},
        {"parallel_slots": 2},
        {"gpu_layers": 1},
        {"timeout_seconds": 31},
        {"base_url": "https://example.com"},
        {"base_url": "http://user:secret@127.0.0.1:8080"},
        {
            "base_url": "http://8.8.8.8:8080",
            "allow_non_loopback": True,
            "allowed_internal_hosts": ("8.8.8.8",),
            "auth_token": "secret",
        },
        {
            "base_url": "http://10.0.0.2:8080",
            "allow_non_loopback": True,
            "allowed_internal_hosts": ("10.0.0.3",),
            "auth_token": "secret",
        },
        {
            "base_url": "http://10.0.0.2:8080",
            "allow_non_loopback": True,
            "allowed_internal_hosts": ("10.0.0.2",),
        },
        {"base_url": "http://127.0.0.1:8080/path"},
        {"base_url": "http://127.0.0.1:99999"},
        {"base_url": "http://127.0.0.1:8080?token=x"},
        {"base_url": "http://127.0.0.1:8080#fragment"},
        {"model": "   "},
        {"model": "unapproved-model-alias"},
        {"memory_limit_bytes": 1_000_000_000},
        {"context_tokens": True},
        {"enabled": 1},
        {"temperature": float("nan")},
        {"timeout_seconds": float("inf")},
        {"cpu_threads": True},
    ],
)
def test_qwen_runtime_rejects_unsafe_or_unbounded_configuration(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        QwenRuntimeConfig(**kwargs)


def test_token_budget_counts_after_template_and_removes_only_oldest_optional_history() -> None:
    messages = [
        PromptMessage("system", "mandatory policy", mandatory=True),
        PromptMessage("user", "old question", history=True),
        PromptMessage("assistant", "old answer", history=True),
        PromptMessage("user", "current question", mandatory=True),
    ]

    def count_rendered_template(items: list[dict[str, str]]) -> int:
        return sum(len(item["content"]) for item in items) + 10

    fitted = fit_prompt(
        messages,
        budget=TokenBudget(context_tokens=62, reserved_completion_tokens=10),
        count_template_tokens=count_rendered_template,
    )
    assert [item["content"] for item in fitted] == [
        "mandatory policy",
        "current question",
    ]


def test_token_budget_fails_when_mandatory_context_does_not_fit() -> None:
    with pytest.raises(QuestionTooLong):
        fit_prompt(
            [PromptMessage("system", "policy" * 20, mandatory=True)],
            budget=TokenBudget(context_tokens=20, reserved_completion_tokens=5),
            count_template_tokens=lambda messages: len(messages[0]["content"]),
        )


def test_token_budget_rejects_approximate_or_invalid_counter_results() -> None:
    with pytest.raises(ValueError, match="non-negative integer"):
        fit_prompt(
            [PromptMessage("user", "hello")],
            budget=TokenBudget(),
            count_template_tokens=lambda _: True,
        )


@pytest.mark.parametrize("kwargs", [{"context_tokens": True}, {"reserved_completion_tokens": 257}])
def test_token_budget_rejects_bool_and_out_of_contract_limits(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        TokenBudget(**kwargs)


def test_token_budget_bounds_message_count_by_dropping_whole_oldest_turns() -> None:
    history = [
        message
        for index in range(17)
        for message in (
            PromptMessage("user", f"question-{index}", history=True),
            PromptMessage("assistant", f"answer-{index}", history=True),
        )
    ]
    history.append(PromptMessage("user", "current question", mandatory=True))
    fitted = fit_prompt(
        history,
        budget=TokenBudget(context_tokens=2048, reserved_completion_tokens=256),
        count_template_tokens=lambda _: 1,
    )
    assert len(fitted) <= 32
    assert fitted[0]["content"] == "question-2"
    assert fitted[1]["content"] == "answer-2"
    assert fitted[-1]["content"] == "current question"


def test_token_budget_rejects_surrogate_text_and_invalid_prompt_roles() -> None:
    with pytest.raises(ValueError, match="UTF-8"):
        PromptMessage("user", "\ud800")
    with pytest.raises(ValueError, match="role"):
        PromptMessage("tool", "hello")  # type: ignore[arg-type]


def test_intent_plan_accepts_only_current_allowlisted_references() -> None:
    plan = validate_intent_plan(
        _plan_json(),
        allowed_fact_reference_ids={"fact-1"},
        allowed_catalog_fragment_ids={"reason-unknown"},
        fact_reference_intents={"fact-1": frozenset({"REASON"})},
        catalog_fragment_intents={"reason-unknown": frozenset({"REASON"})},
    )
    assert plan.intent == "REASON"
    assert plan.fact_reference_ids == ("fact-1",)


@pytest.mark.parametrize(
    "raw",
    [
        _plan_json(extra="not allowed"),
        _plan_json(intent="FREE_TEXT"),
        _plan_json(fact_reference_ids=["foreign-fact"]),
        _plan_json(catalog_fragment_ids=["foreign-fragment"]),
        _plan_json(fact_reference_ids=["fact-1", "fact-1"]),
        _plan_json(clarification_code="ASK_WHICH_FIELD"),
        "```json\n" + _plan_json() + "\n```",
        '{"intent":"REASON","intent":"ACTIONS","fact_reference_ids":[],"catalog_fragment_ids":[]}',
    ],
)
def test_intent_plan_rejects_invalid_json_schema_and_semantic_references(raw: str) -> None:
    with pytest.raises(InvalidIntentPlan):
        validate_intent_plan(
            raw,
            allowed_fact_reference_ids={"fact-1"},
            allowed_catalog_fragment_ids={"reason-unknown"},
            fact_reference_intents={"fact-1": frozenset({"REASON"})},
            catalog_fragment_intents={"reason-unknown": frozenset({"REASON"})},
        )


def test_intent_plan_rejects_non_object_and_oversized_json() -> None:
    for raw in ("[]", '"text"', " " * 16_385):
        with pytest.raises(InvalidIntentPlan):
            validate_intent_plan(
                raw,
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )


def test_intent_plan_reference_arrays_are_bounded_and_immutable() -> None:
    raw = _plan_json(
        fact_reference_ids=[f"fact-{index}" for index in range(17)],
        catalog_fragment_ids=[],
    )
    identifiers = {f"fact-{index}" for index in range(17)}
    semantics = {identifier: frozenset({"REASON"}) for identifier in identifiers}
    with pytest.raises(InvalidIntentPlan):
        validate_intent_plan(
            raw,
            allowed_fact_reference_ids=identifiers,
            allowed_catalog_fragment_ids=set(),
            fact_reference_intents=semantics,
            catalog_fragment_intents={},
        )


def test_intent_plan_rejects_existing_but_semantically_incompatible_fact_or_catalog_ref() -> None:
    with pytest.raises(InvalidIntentPlan, match="fact reference with incompatible semantics"):
        validate_intent_plan(
            _plan_json(intent="ACTIONS"),
            allowed_fact_reference_ids={"fact-1"},
            allowed_catalog_fragment_ids={"reason-unknown"},
            fact_reference_intents={"fact-1": frozenset({"REASON"})},
            catalog_fragment_intents={"reason-unknown": frozenset({"ACTIONS"})},
        )
    with pytest.raises(InvalidIntentPlan, match="catalog fragment with incompatible semantics"):
        validate_intent_plan(
            _plan_json(fact_reference_ids=[]),
            allowed_fact_reference_ids=set(),
            allowed_catalog_fragment_ids={"reason-unknown"},
            fact_reference_intents={},
            catalog_fragment_intents={"reason-unknown": frozenset({"ACTIONS"})},
        )


def test_intent_plan_requires_semantics_for_every_allowed_reference() -> None:
    with pytest.raises(InvalidIntentPlan, match="exact semantic compatibility"):
        validate_intent_plan(
            _plan_json(),
            allowed_fact_reference_ids={"fact-1"},
            allowed_catalog_fragment_ids={"reason-unknown"},
            fact_reference_intents={},
            catalog_fragment_intents={"reason-unknown": frozenset({"REASON"})},
        )


def test_intent_plan_without_grounding_must_request_clarification() -> None:
    with pytest.raises(InvalidIntentPlan, match="must request clarification"):
        validate_intent_plan(
            _plan_json(fact_reference_ids=[], catalog_fragment_ids=[]),
            allowed_fact_reference_ids=set(),
            allowed_catalog_fragment_ids=set(),
            fact_reference_intents={},
            catalog_fragment_intents={},
        )


@pytest.mark.parametrize(
    "response",
    [
        {"choices": []},
        {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"role": "assistant", "content": "{}"},
                }
            ]
        },
        {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "{}", "tool_calls": []},
                }
            ]
        },
        {"choices": [{"finish_reason": "stop", "message": {"role": "user", "content": "{}"}}]},
        {
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}},
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}},
            ]
        },
    ],
)
def test_client_rejects_noncanonical_completion_envelopes(response: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _extract_content(response)


def test_intent_resolution_keeps_template_fallback_distinct_from_llm_success() -> None:
    template = QwenIntentResolution.template_fallback()
    assert template.intent_source is IntentSource.TEMPLATE
    assert template.plan is None
    plan = validate_intent_plan(
        _plan_json(),
        allowed_fact_reference_ids={"fact-1"},
        allowed_catalog_fragment_ids={"reason-unknown"},
        fact_reference_intents={"fact-1": frozenset({"REASON"})},
        catalog_fragment_intents={"reason-unknown": frozenset({"REASON"})},
    )
    accepted = QwenIntentResolution.accepted_by_local_llm(plan)
    assert accepted.intent_source is IntentSource.LOCAL_LLM
    assert accepted.plan is plan
    with pytest.raises(ValueError, match="requires an accepted"):
        QwenIntentResolution(IntentSource.LOCAL_LLM, None)
    with pytest.raises(ValueError, match="cannot carry"):
        QwenIntentResolution(IntentSource.TEMPLATE, plan)


def test_client_fails_closed_when_disabled_or_without_artifact_gate() -> None:
    messages = [{"role": "user", "content": "Почему?"}]
    with pytest.raises(QwenUnavailable, match="disabled"):
        asyncio.run(
            LlamaCppClient(QwenRuntimeConfig()).generate_plan(
                messages,
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )
        )

    with pytest.raises(QwenUnavailable, match="authorization is unavailable"):
        asyncio.run(
            LlamaCppClient(QwenRuntimeConfig(enabled=True)).generate_plan(
                messages,
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )
        )


def test_client_requires_artifact_gate_before_network_request() -> None:
    class RejectingGate:
        def assert_authorized(self) -> None:
            raise PermissionError("manifest is not trusted")

    client = LlamaCppClient(QwenRuntimeConfig(enabled=True), artifact_gate=RejectingGate())
    with pytest.raises(QwenUnavailable, match="authorization failed"):
        asyncio.run(
            client.generate_plan(
                [{"role": "user", "content": "Почему?"}],
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )
        )


def test_client_sends_thinking_disabled_and_accepts_only_valid_plan() -> None:
    response_body = {
        "model": "qwen3-1.7b-q4_k_m",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": _plan_json()},
            }
        ],
    }
    captured: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
            captured["path"] = self.path
            captured["headers"] = dict(self.headers.items())
            captured["payload"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            encoded = json.dumps(response_body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    class AcceptingGate:
        def assert_authorized(self) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = QwenRuntimeConfig(
            enabled=True,
            base_url=f"http://127.0.0.1:{server.server_port}",
            auth_token="test-bearer-token",
        )
        plan = asyncio.run(
            LlamaCppClient(config, artifact_gate=AcceptingGate()).generate_plan(
                [{"role": "user", "content": "Почему?"}],
                allowed_fact_reference_ids={"fact-1"},
                allowed_catalog_fragment_ids={"reason-unknown"},
                fact_reference_intents={"fact-1": frozenset({"REASON"})},
                catalog_fragment_intents={"reason-unknown": frozenset({"REASON"})},
            )
        )
        assert plan.intent_source is IntentSource.LOCAL_LLM
        assert plan.plan is not None and plan.plan.intent == "REASON"
        assert captured["path"] == "/v1/chat/completions"
        assert captured["payload"]["chat_template_kwargs"] == {"enable_thinking": False}
        assert captured["payload"]["response_format"] == {"type": "json_object"}
        assert captured["payload"]["max_tokens"] == 256
        assert captured["payload"]["stream"] is False
        assert captured["headers"]["Authorization"] == "Bearer test-bearer-token"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_non_loopback_internal_endpoint_requires_allowlist_and_bearer_auth() -> None:
    config = QwenRuntimeConfig(
        enabled=True,
        base_url="http://10.20.0.8:8080",
        allow_non_loopback=True,
        allowed_internal_hosts=("10.20.0.8",),
        auth_token="internal-secret",
    )
    client = LlamaCppClient(config)
    assert client._config.auth_token == "internal-secret"


def test_client_rejects_response_with_different_model_identity() -> None:
    class MismatchClient(LlamaCppClient):
        def _post_json(self, payload: dict[str, object]) -> dict[str, object]:
            return {"model": "some-other-model", "choices": []}

    class AcceptingGate:
        def assert_authorized(self) -> None:
            return

    client = MismatchClient(QwenRuntimeConfig(enabled=True), artifact_gate=AcceptingGate())
    with pytest.raises(QwenUnavailable, match="different model identity"):
        asyncio.run(
            client.generate_plan(
                [{"role": "user", "content": "question"}],
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )
        )


def test_client_rejects_response_without_model_identity() -> None:
    class MissingIdentityClient(LlamaCppClient):
        def _post_json(self, payload: dict[str, object]) -> dict[str, object]:
            return {"choices": []}

    class AcceptingGate:
        def assert_authorized(self) -> None:
            return

    client = MissingIdentityClient(QwenRuntimeConfig(enabled=True), artifact_gate=AcceptingGate())
    with pytest.raises(QwenUnavailable, match="different model identity"):
        asyncio.run(
            client.generate_plan(
                [{"role": "user", "content": "question"}],
                allowed_fact_reference_ids=set(),
                allowed_catalog_fragment_ids=set(),
                fact_reference_intents={},
                catalog_fragment_intents={},
            )
        )


def test_client_rejects_redirect_without_forwarding_prompt_to_redirect_target() -> None:
    redirected_request = threading.Event()

    class RedirectTargetHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
            redirected_request.set()
            self.send_response(200)
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            return

    target_server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectTargetHandler)
    target_thread = threading.Thread(target=target_server.serve_forever, daemon=True)
    target_thread.start()

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header(
                "Location",
                f"http://127.0.0.1:{target_server.server_port}/capture",
            )
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            return

    redirect_server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    redirect_thread = threading.Thread(target=redirect_server.serve_forever, daemon=True)
    redirect_thread.start()
    try:
        config = QwenRuntimeConfig(
            enabled=True,
            base_url=f"http://127.0.0.1:{redirect_server.server_port}",
        )

        class AcceptingGate:
            def assert_authorized(self) -> None:
                return

        with pytest.raises(QwenUnavailable, match="request failed"):
            asyncio.run(
                LlamaCppClient(config, artifact_gate=AcceptingGate()).generate_plan(
                    [{"role": "user", "content": "sensitive prompt facts"}],
                    allowed_fact_reference_ids=set(),
                    allowed_catalog_fragment_ids=set(),
                    fact_reference_intents={},
                    catalog_fragment_intents={},
                )
            )
        assert not redirected_request.wait(timeout=0.2)
    finally:
        redirect_server.shutdown()
        redirect_server.server_close()
        redirect_thread.join(timeout=2)
        target_server.shutdown()
        target_server.server_close()
        target_thread.join(timeout=2)
