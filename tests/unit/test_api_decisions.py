from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
from fastapi import FastAPI

from creditshield.adapters.config import Settings
from creditshield.adapters.persistence.explanation_workflows import SQLAlchemyExplanationGateway
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.api.main import create_app
from creditshield.application.decisions import IdempotencyMismatch, validate_context_binding
from creditshield.application.ports import (
    DecisionContextRecord,
    DecisionWriteResult,
    ExplanationRecord,
)
from creditshield.core.explanations import (
    ClientCapabilities,
    ClientProjection,
    DisclosurePolicy,
    ExplanationMode,
    ExplanationStatus,
)
from creditshield.core.explanations import FactProjection as CoreFactProjection
from creditshield.core.explanations import ModelApplicability as CoreModelApplicability
from creditshield.core.explanations import OfficialReasonProjection as CoreOfficialReasonProjection


class SessionStub:
    def __init__(self) -> None:
        self.info = {
            "creditshield_service_identity": ServiceIdentity(
                organization_id=uuid4(),
                integration_id=uuid4(),
                credential_id=uuid4(),
                environment="test",
                permissions=frozenset({"contexts:write"}),
            )
        }


class DatabaseStub:
    def __init__(self) -> None:
        self.session = SessionStub()
        self.transaction_arguments: dict[str, object] | None = None

    async def check(self) -> None:
        return None

    async def check_schema(self) -> None:
        return None

    @asynccontextmanager
    async def tenant_transaction(self, **kwargs: object) -> AsyncIterator[SessionStub]:
        self.transaction_arguments = kwargs
        yield self.session


def build_app(database: DatabaseStub) -> FastAPI:
    return create_app(
        Settings(_env_file=None, environment="test"),
        database_health=database,  # type: ignore[arg-type]
        database=database,
        recovery_quarantine=SimpleNamespace(quarantined=False),
    )


def post_context(app: FastAPI, headers: dict[str, str], body: dict[str, object]) -> httpx.Response:
    async def scenario() -> httpx.Response:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.post("/v1/decision-contexts", headers=headers, json=body)

    return asyncio.run(scenario())


def post_json(
    app: FastAPI, path: str, headers: dict[str, str], body: dict[str, object]
) -> httpx.Response:
    async def scenario() -> httpx.Response:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.post(path, headers=headers, json=body)

    return asyncio.run(scenario())


def _body() -> dict[str, object]:
    return {
        "schema_version": "decision-context.v1",
        "data_hash": "a" * 64,
        "subject_ref": "bank-subject-01",
        "subject_binding_ref": "binding-01",
        "product_code": "CASH_LOAN",
        "profile_version": "profile-v1",
        "target_operation": "REGISTER_DECISION",
        "trusted_metadata": {
            "decision_outcome": "DECLINED",
            "source_system": "bank-core",
            "external_decision_id": "bank-decision-01",
        },
    }


def test_context_route_requires_bearer_authentication() -> None:
    response = post_context(build_app(DatabaseStub()), {"Idempotency-Key": "key"}, _body())
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_decision_payload_must_match_exact_immutable_context_hash() -> None:
    context = DecisionContextRecord(uuid4(), 1, "a" * 64, "REGISTER_DECISION", datetime.now(UTC))
    validate_context_binding(context, data_hash="a" * 64, operation="REGISTER_DECISION")

    for data_hash, operation in (("b" * 64, "REGISTER_DECISION"), ("a" * 64, "REVISE_DECISION")):
        try:
            validate_context_binding(context, data_hash=data_hash, operation=operation)
        except ValueError:
            continue
        raise AssertionError("a mismatched context must be rejected")


def test_context_route_requires_idempotency_key() -> None:
    response = post_context(build_app(DatabaseStub()), {"Authorization": "Bearer token"}, _body())
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_context_route_binds_subject_and_returns_created_resource(monkeypatch) -> None:
    database = DatabaseStub()
    app = build_app(database)
    context_id = uuid4()
    created_at = datetime.now(UTC)
    captured: dict[str, object] = {}

    async def register_context(_gateway, **kwargs):
        captured.update(kwargs)
        captured["gateway_type"] = type(_gateway).__name__
        return SimpleNamespace(
            context_id=context_id,
            context_version=4,
            data_hash="a" * 64,
            operation="REGISTER_DECISION",
            created_at=created_at,
            replayed=False,
        )

    monkeypatch.setattr(
        "creditshield.api.decisions.register_authenticated_context", register_context
    )
    response = post_context(
        app,
        {"Authorization": "Bearer cs_test_example", "Idempotency-Key": "retry-01"},
        _body(),
    )

    assert response.status_code == 201
    assert "location" not in response.headers
    assert response.headers["api-version"] == "1"
    assert response.json()["context_version"] == 4
    assert response.json()["subject_binding_status"] == "VERIFIED"
    assert captured["service_token"] == "cs_test_example"
    assert captured["subject_ref"] == "bank-subject-01"
    assert captured["subject_binding_ref"] == "binding-01"
    assert captured["gateway_type"] == "SQLAlchemyAuthenticatedContextGateway"


def test_context_route_maps_changed_idempotency_payload_to_conflict(monkeypatch) -> None:
    database = DatabaseStub()
    app = build_app(database)

    async def conflicting_registration(*_args, **_kwargs):
        raise IdempotencyMismatch("fingerprint mismatch")

    monkeypatch.setattr(
        "creditshield.api.decisions.register_authenticated_context", conflicting_registration
    )
    response = post_context(
        app,
        {"Authorization": "Bearer cs_test_example", "Idempotency-Key": "retry-01"},
        _body(),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert "fingerprint mismatch" not in response.text


def test_context_route_maps_missing_current_permission_to_forbidden(monkeypatch) -> None:
    database = DatabaseStub()
    app = build_app(database)

    async def denied_binding(*_args, **_kwargs):
        raise PermissionError("contexts:write is not granted")

    monkeypatch.setattr("creditshield.api.decisions.register_authenticated_context", denied_binding)
    response = post_context(
        app,
        {"Authorization": "Bearer cs_test_example", "Idempotency-Key": "retry-01"},
        _body(),
    )

    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert "contexts:write is not granted" not in response.text


def test_decision_route_delegates_transaction_and_preserves_canonical_hash(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    decision_id, revision_id = uuid4(), uuid4()
    captured: dict[str, object] = {}

    async def create(_gateway, **kwargs):
        captured.update(kwargs)
        return DecisionWriteResult(decision_id, revision_id, 1, "d" * 64)

    monkeypatch.setattr("creditshield.api.decisions.register_decision_usecase", create)
    features = {
        "RevolvingUtilizationOfUnsecuredLines": 0.94,
        "age": 34,
        "NumberOfTime30-59DaysPastDueNotWorse": 3,
        "DebtRatio": 0.72,
        "MonthlyIncome": 85000,
        "NumberOfOpenCreditLinesAndLoans": 7,
        "NumberOfTimes90DaysLate": 1,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 2,
        "NumberOfDependents": 2,
    }
    context_id = uuid4()
    response = post_json(
        app,
        "/v1/decisions",
        {
            "Authorization": "Bearer cs_test_example",
            "Decision-Context-Id": str(context_id),
            "Idempotency-Key": "decision-create-1",
        },
        features,
    )
    assert response.status_code == 201
    assert response.json()["id"] == str(decision_id)
    assert captured["context_id"] == context_id
    snapshot = captured["feature_snapshot"]
    assert isinstance(snapshot, dict)
    assert snapshot.keys() == features.keys()
    assert snapshot["RevolvingUtilizationOfUnsecuredLines"] == Decimal("0.94")
    assert snapshot["DebtRatio"] == Decimal("0.72")
    assert "data_hash" not in captured
    assert response.json()["data_hash"] == "d" * 64


def test_revision_route_delegates_optimistic_version_and_context(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    decision_id, context_id = uuid4(), uuid4()
    previous_revision_id, revision_id = uuid4(), uuid4()
    captured: dict[str, object] = {}

    async def revise(_gateway, **kwargs):
        captured.update(kwargs)
        return DecisionWriteResult(decision_id, revision_id, 2, "e" * 64, previous_revision_id)

    monkeypatch.setattr("creditshield.api.decisions.revise_decision_usecase", revise)
    body = {
        "previous_revision_id": str(previous_revision_id),
        "expected_version": 1,
        "reason_code": "CORRECTED_DATA",
        "features": {
            "RevolvingUtilizationOfUnsecuredLines": 0.91,
            "age": 34,
            "NumberOfTime30-59DaysPastDueNotWorse": 3,
            "DebtRatio": 0.72,
            "MonthlyIncome": 85000,
            "NumberOfOpenCreditLinesAndLoans": 7,
            "NumberOfTimes90DaysLate": 1,
            "NumberRealEstateLoansOrLines": 1,
            "NumberOfTime60-89DaysPastDueNotWorse": 2,
            "NumberOfDependents": 2,
        },
    }
    response = post_json(
        app,
        f"/v1/decisions/{decision_id}/revisions",
        {
            "Authorization": "Bearer cs_test_example",
            "Decision-Context-Id": str(context_id),
            "Idempotency-Key": "decision-revision-1",
        },
        body,
    )
    assert response.status_code == 201
    assert response.json()["revision_version"] == 2
    assert response.json()["superseded_revision_id"] == str(previous_revision_id)
    assert response.json()["data_hash"] == "e" * 64
    assert captured["context_id"] == context_id
    assert captured["decision_id"] == decision_id
    assert captured["expected_version"] == 1
    assert captured["previous_revision_id"] == previous_revision_id


def test_explanation_enqueue_delegates_to_application_gateway(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    decision_id, explanation_id, revision_id = uuid4(), uuid4(), uuid4()
    captured: dict[str, object] = {}

    async def enqueue(_gateway, **kwargs):
        captured.update(kwargs)
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            3,
            "QUEUED",
            0,
            None,
            datetime.now(UTC),
        )

    monkeypatch.setattr("creditshield.api.decisions.enqueue_explanation_usecase", enqueue)
    response = post_json(
        app,
        f"/v1/decisions/{decision_id}/explanations",
        {"Authorization": "Bearer cs_test_example", "Idempotency-Key": "explanation-1"},
        {},
    )
    assert response.status_code == 202
    assert response.json()["id"] == str(explanation_id)
    assert response.json()["revision_version"] == 3
    assert captured["decision_id"] == decision_id


def _client_projection(
    *,
    status: ExplanationStatus = ExplanationStatus.COMPLETED,
    mode: ExplanationMode | None = ExplanationMode.FACTS_ONLY,
    value: Decimal = Decimal("123.4500"),
) -> ClientProjection:
    return ClientProjection(
        status=status,
        mode=mode,
        official_reasons=(),
        official_reason_status="UNAVAILABLE",
        risk_factors=(),
        facts=(
            CoreFactProjection(
                "RevolvingUtilizationOfUnsecuredLines",
                value,
                "currency",
                "Income",
                "Verified income",
            ),
        )
        if mode is not None
        else (),
        model_status=("UNAVAILABLE" if status is ExplanationStatus.LIMITED else "NOT_APPLICABLE"),
        model_applicability=(
            CoreModelApplicability.UNAVAILABLE
            if status is ExplanationStatus.LIMITED
            else CoreModelApplicability.NOT_APPLICABLE
        ),
        summary=(
            "Объяснение сейчас недоступно."
            if mode is None
            else "Показан разрешённый подтверждённый факт."
        ),
        recommendations=(),
        capabilities=ClientCapabilities(risk_simulation=False, bank_decision_simulation=False),
    )


def _get_explanation(app: FastAPI, explanation_id) -> httpx.Response:
    async def scenario() -> httpx.Response:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.get(
                    f"/v1/explanations/{explanation_id}",
                    headers={"Authorization": "Bearer cs_test_example"},
                )

    return asyncio.run(scenario())


def test_completed_explanation_returns_core_projection_and_numeric_decimal(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())

    async def reject_delivery_issue(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("GET must not issue or persist a delivery token")

    async def read(_gateway, **_kwargs):
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            2,
            "COMPLETED",
            4,
            projection_id,
            datetime.now(UTC),
            _client_projection(),
        )

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    monkeypatch.setattr(
        "creditshield.adapters.persistence.delivery_workflows.SQLAlchemyDeliveryWorkflowGateway.issue_delivery_envelope",
        reject_delivery_issue,
    )
    response = _get_explanation(app, explanation_id)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["projection"]["status"] == "COMPLETED"
    assert body["projection"]["mode"] == "FACTS_ONLY"
    assert body["projection"]["facts"] == [
        {"field": "RevolvingUtilizationOfUnsecuredLines", "value": 123.45}
    ]
    assert body["projection"]["summary"] == "Показан разрешённый подтверждённый факт."
    assert "evidence" not in body["projection"]
    assert body["delivery"] is None


def test_get_explanation_maps_limited_with_mode_and_without_mode(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    current = {"projection": _client_projection(status=ExplanationStatus.LIMITED)}

    async def read(_gateway, **_kwargs):
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            2,
            "LIMITED",
            4,
            projection_id,
            datetime.now(UTC),
            current["projection"],
        )

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    with_mode = _get_explanation(app, explanation_id)
    assert with_mode.status_code == 200
    assert with_mode.json()["status"] == "LIMITED"
    assert with_mode.json()["projection"]["mode"] == "FACTS_ONLY"
    assert with_mode.json()["projection"]["applicability"]["status"] == "NOT_EVALUATED"

    current["projection"] = _client_projection(status=ExplanationStatus.LIMITED, mode=None)
    without_mode = _get_explanation(app, explanation_id)
    assert without_mode.status_code == 200
    assert without_mode.json()["status"] == "LIMITED"
    assert without_mode.json()["projection"]["mode"] is None
    assert without_mode.json()["projection"]["facts"] == []


def test_get_explanation_reapplies_the_current_projection_on_each_read(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    projections = iter(
        (
            _client_projection(),
            _client_projection(status=ExplanationStatus.LIMITED, mode=None),
        )
    )

    async def read(_gateway, **_kwargs):
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            2,
            "COMPLETED",
            4,
            projection_id,
            datetime.now(UTC),
            next(projections),
        )

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    first = _get_explanation(app, explanation_id)
    second = _get_explanation(app, explanation_id)
    assert first.json()["projection"]["facts"]
    assert second.json()["projection"]["facts"] == []
    assert second.json()["projection"]["summary"] == "Объяснение сейчас недоступно."


def test_persistence_gateway_rebuilds_projection_with_fresh_policy_on_each_get(monkeypatch) -> None:
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    explanation = SimpleNamespace(
        id=explanation_id,
        decision_id=decision_id,
        revision_id=revision_id,
        status="COMPLETED",
        current=True,
        result_version=3,
        created_at=datetime.now(UTC),
    )
    revision = SimpleNamespace(
        id=revision_id,
        revision_version=2,
        data_hash="a" * 64,
        trusted_snapshot={"profile_version": "profile-v1"},
    )
    decision = SimpleNamespace(current_revision_id=revision_id, current_version=2)
    projection_row = SimpleNamespace(
        id=projection_id,
        mode="FACTS_ONLY",
        projection={"schema": "synthetic-untrusted-envelope"},
    )

    class ReadSession(SessionStub):
        def __init__(self) -> None:
            super().__init__()
            self.rows = iter((explanation, revision, decision, projection_row))

        async def scalar(self, _statement: Any) -> Any:
            return next(self.rows)

    session = ReadSession()
    database = DatabaseStub()
    gateway = SQLAlchemyExplanationGateway(database, idempotency_pepper="p" * 32)
    policies = [
        DisclosurePolicy(version="policy-v1"),
        DisclosurePolicy(version="policy-v2"),
    ]
    captured: list[dict[str, Any]] = []

    @asynccontextmanager
    async def transaction(_service_token: str):
        session.rows = iter((explanation, revision, decision, projection_row))
        yield session

    async def bind_resource(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def current_policy(_session: Any) -> DisclosurePolicy:
        return policies.pop(0)

    def build_projection(_payload: Any, **kwargs: Any) -> ClientProjection:
        captured.append(kwargs)
        return _client_projection()

    monkeypatch.setattr(gateway, "_transaction", transaction)
    monkeypatch.setattr(
        "creditshield.adapters.persistence.explanation_workflows.bind_client_resource",
        bind_resource,
    )
    monkeypatch.setattr(
        "creditshield.adapters.persistence.explanation_workflows._current_policy",
        current_policy,
    )
    monkeypatch.setattr(
        "creditshield.adapters.persistence.explanation_workflows.build_client_projection",
        build_projection,
    )

    async def scenario() -> None:
        first = await gateway.read_explanation(
            service_token="test-service-token", explanation_id=explanation_id
        )
        second = await gateway.read_explanation(
            service_token="test-service-token", explanation_id=explanation_id
        )
        assert first.projection is not None and second.projection is not None

    asyncio.run(scenario())
    assert [item["current_policy"].version for item in captured] == ["policy-v1", "policy-v2"]
    for item in captured:
        assert item["expected_decision_id"] == str(decision_id)
        assert item["expected_revision_id"] == str(revision_id)
        assert item["expected_revision_version"] == 2
        assert item["expected_profile_version"] == "profile-v1"
        assert item["expected_snapshot_hash"] == "a" * 64


def test_get_explanation_maps_official_reason_evidence_refs(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    projection = ClientProjection(
        status=ExplanationStatus.COMPLETED,
        mode=ExplanationMode.VERIFIED,
        official_reasons=(
            CoreOfficialReasonProjection(
                "BANK_REASON", "Bank reason", "Synthetic confirmed bank reason", ("evidence-1",)
            ),
        ),
        official_reason_status="CONFIRMED",
        risk_factors=(),
        facts=(),
        model_status="NOT_APPLICABLE",
        model_applicability=CoreModelApplicability.NOT_APPLICABLE,
        summary="Банк подтвердил указанное основание.",
        recommendations=(),
        capabilities=ClientCapabilities(risk_simulation=False, bank_decision_simulation=False),
    )

    async def read(_gateway, **_kwargs):
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            2,
            "COMPLETED",
            4,
            projection_id,
            datetime.now(UTC),
            projection,
        )

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    response = _get_explanation(app, explanation_id)
    assert response.status_code == 200
    assert response.json()["projection"]["official_reasons"] == [
        {
            "code": "BANK_REASON",
            "title": "Bank reason",
            "explanation": "Synthetic confirmed bank reason",
            "evidence_refs": ["evidence-1"],
        }
    ]


def test_get_explanation_fails_closed_when_core_output_lacks_model_version(monkeypatch) -> None:
    app = build_app(DatabaseStub())
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    projection = _client_projection()
    projection = ClientProjection(
        status=projection.status,
        mode=projection.mode,
        official_reasons=(),
        official_reason_status=projection.official_reason_status,
        risk_factors=projection.risk_factors,
        facts=projection.facts,
        model_status="AVAILABLE",
        model_applicability=CoreModelApplicability.APPLICABLE,
        summary=projection.summary,
        recommendations=projection.recommendations,
        capabilities=projection.capabilities,
    )

    async def read(_gateway, **_kwargs):
        return ExplanationRecord(
            explanation_id,
            decision_id,
            revision_id,
            2,
            "COMPLETED",
            4,
            projection_id,
            datetime.now(UTC),
            projection,
        )

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    response = _get_explanation(app, explanation_id)
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
