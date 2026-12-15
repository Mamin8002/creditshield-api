"""Atomic persistence gateways for explanation reads, enqueue and scenarios."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select, text

from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.audit import append_audit_event
from creditshield.adapters.persistence.authorization import (
    bind_client_resource,
    current_disclosure_policy,
)
from creditshield.adapters.persistence.client_projection import (
    UntrustedProjectionMaterial,
    build_client_projection,
)
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.idempotency import IdempotencyConflict, reserve_idempotency
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionRevision,
    Explanation,
    Projection,
    Scenario,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import (
    AuthenticationFailure,
    IdempotencyMismatch,
    RevisionConflictError,
)
from creditshield.application.ports import ExplanationRecord, ScenarioRecord
from creditshield.core.explanations import DisclosurePolicy


class SQLAlchemyExplanationGateway:
    """Owns auth transaction, resource scope, policy and explanation persistence."""

    def __init__(self, database: SQLAlchemyDatabase, *, idempotency_pepper: str) -> None:
        self._database = database
        self._idempotency_pepper = idempotency_pepper

    @asynccontextmanager
    async def _transaction(self, service_token: str) -> AsyncIterator[Any]:
        try:
            async with self._database.tenant_transaction(service_token=service_token) as session:
                yield session
        except InvalidServiceCredential as exc:
            raise AuthenticationFailure from exc

    async def enqueue_explanation(
        self, *, service_token: str, decision_id: UUID, idempotency_key: str
    ) -> ExplanationRecord:
        try:
            async with self._transaction(service_token) as session:
                identity = _identity(session)
                await bind_client_resource(
                    session,
                    identity=identity,
                    service_token=service_token,
                    resource_type="DECISION",
                    resource_id=decision_id,
                    permission="explanations:create",
                )
                await _current_policy(session)
                decision = await session.scalar(select(Decision).where(Decision.id == decision_id))
                if decision is None or decision.current_revision_id is None:
                    raise PermissionError("decision is unavailable")
                explanation = await session.scalar(
                    select(Explanation).where(
                        Explanation.decision_id == decision_id,
                        Explanation.revision_id == decision.current_revision_id,
                        Explanation.current.is_(True),
                    )
                )
                if explanation is None:
                    raise PermissionError("current explanation is unavailable")
                revision = await session.scalar(
                    select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
                )
                if (
                    revision is None
                    or revision.id != decision.current_revision_id
                    or revision.revision_version != decision.current_version
                ):
                    raise RuntimeError("current explanation revision is inconsistent")
                subject_id = cast(
                    UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
                )
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createExplanation",
                    target_key=str(decision_id),
                    idempotency_key=idempotency_key,
                    payload={"decision_id": str(decision_id)},
                    resource_type="explanation",
                    resource_id=explanation.id,
                    response_status=202,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    profile_version=None,
                )
                if not reservation.replayed and explanation.status != "QUEUED":
                    raise RuntimeError("the current explanation is not enqueueable")
                return ExplanationRecord(
                    explanation.id,
                    explanation.decision_id,
                    explanation.revision_id,
                    revision.revision_version,
                    explanation.status,
                    explanation.result_version,
                    None,
                    explanation.created_at,
                )
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc

    async def read_explanation(
        self, *, service_token: str, explanation_id: UUID
    ) -> ExplanationRecord:
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="EXPLANATION",
                resource_id=explanation_id,
                permission="explanations:read",
            )
            current_policy = await _current_policy(session)
            explanation = await session.scalar(
                select(Explanation).where(Explanation.id == explanation_id)
            )
            if explanation is None:
                raise PermissionError("explanation is unavailable")
            revision = await session.scalar(
                select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
            )
            if revision is None:
                raise PermissionError("explanation revision is unavailable")
            decision = await session.scalar(
                select(Decision).where(Decision.id == explanation.decision_id)
            )
            if decision is None:
                raise PermissionError("explanation decision is unavailable")
            is_current = (
                explanation.current
                and decision.current_revision_id == revision.id
                and decision.current_version == revision.revision_version
            )
            effective_status = explanation.status if is_current else "SUPERSEDED"
            projection_id: UUID | None = None
            client_projection = None
            if effective_status in {"COMPLETED", "LIMITED"}:
                if explanation.result_version < 1:
                    raise RuntimeError("explanation state is inconsistent")
                projection = await session.scalar(
                    select(Projection).where(
                        Projection.explanation_id == explanation.id,
                        Projection.result_version == explanation.result_version,
                    )
                )
                if projection is None:
                    raise RuntimeError("completed explanation projection is unavailable")
                projection_id = projection.id
                try:
                    if not isinstance(projection.projection, Mapping):
                        raise UntrustedProjectionMaterial("projection payload must be a mapping")
                    if not isinstance(revision.trusted_snapshot, Mapping):
                        raise RuntimeError("decision revision trusted snapshot is unavailable")
                    profile_version = revision.trusted_snapshot.get("profile_version")
                    if not isinstance(profile_version, str) or not profile_version:
                        raise RuntimeError("decision revision profile binding is unavailable")
                    client_projection = build_client_projection(
                        projection.projection,
                        expected_decision_id=str(explanation.decision_id),
                        expected_revision_id=str(revision.id),
                        expected_revision_version=revision.revision_version,
                        expected_profile_version=profile_version,
                        expected_snapshot_hash=revision.data_hash,
                        current_policy=current_policy,
                    )
                except (
                    UntrustedProjectionMaterial,
                    TypeError,
                    ValueError,
                    KeyError,
                    RuntimeError,
                ) as exc:
                    if not (effective_status == "LIMITED" and projection.mode is None):
                        raise RuntimeError("completed explanation projection is invalid") from exc
                    # The database explicitly records a terminal neutral LIMITED result.
                    from creditshield.core.explanations import (
                        ClientCapabilities,
                        ClientProjection,
                        ExplanationStatus,
                        ModelApplicability,
                    )

                    client_projection = ClientProjection(
                        status=ExplanationStatus.LIMITED,
                        mode=None,
                        official_reasons=(),
                        official_reason_status="UNAVAILABLE",
                        risk_factors=(),
                        facts=(),
                        model_status="UNAVAILABLE",
                        model_applicability=ModelApplicability.UNAVAILABLE,
                        summary="Объяснение сейчас недоступно.",
                        recommendations=(),
                        capabilities=ClientCapabilities(
                            risk_simulation=False, bank_decision_simulation=False
                        ),
                    )
            elif effective_status not in {"QUEUED", "RUNNING", "SUPERSEDED", "FAILED"}:
                raise RuntimeError("explanation state is inconsistent")
            return ExplanationRecord(
                explanation.id,
                explanation.decision_id,
                explanation.revision_id,
                revision.revision_version,
                effective_status,
                explanation.result_version,
                projection_id,
                explanation.created_at,
                client_projection,
            )

    async def create_unsupported_scenario(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, Any],
        base_revision_id: UUID,
        base_version: int,
        changes: dict[str, Any],
    ) -> ScenarioRecord:
        try:
            async with self._transaction(service_token) as session:
                identity = _identity(session)
                await bind_client_resource(
                    session,
                    identity=identity,
                    service_token=service_token,
                    resource_type="EXPLANATION",
                    resource_id=explanation_id,
                    permission="scenarios:write",
                )
                await _current_policy(session)
                explanation = await session.scalar(
                    select(Explanation).where(Explanation.id == explanation_id)
                )
                if explanation is None:
                    raise PermissionError("explanation is unavailable")
                revision = await session.scalar(
                    select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
                )
                decision = await session.scalar(
                    select(Decision).where(Decision.id == explanation.decision_id)
                )
                if (
                    revision is None
                    or decision is None
                    or not explanation.current
                    or decision.current_revision_id != revision.id
                    or decision.current_version != revision.revision_version
                    or revision.id != base_revision_id
                    or revision.revision_version != base_version
                ):
                    raise RevisionConflictError
                subject_id = cast(
                    UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
                )
                scenario_id = uuid4()
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createScenario",
                    target_key=str(explanation_id),
                    idempotency_key=idempotency_key,
                    payload=payload,
                    resource_type="scenario",
                    resource_id=scenario_id,
                    response_status=201,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    context_ref=None,
                    profile_version=revision.trusted_snapshot.get("profile_version"),
                )
                if reservation.replayed:
                    scenario = await session.scalar(
                        select(Scenario).where(Scenario.id == reservation.resource_id)
                    )
                    if scenario is None:
                        raise PermissionError("idempotent scenario is unavailable")
                else:
                    scenario = Scenario(
                        id=scenario_id,
                        organization_id=identity.organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation.id,
                        decision_id=explanation.decision_id,
                        base_revision_id=revision.id,
                        base_version=revision.revision_version,
                        patch=changes,
                        result={
                            "code": "SCENARIO_UNSUPPORTED",
                            "explanation": (
                                "Для этих изменений недостаточно согласованных данных "
                                "или разрешений."
                            ),
                            "changed_fields": [],
                        },
                        status="UNSUPPORTED",
                    )
                    session.add(scenario)
                    await session.flush()
                    await append_audit_event(
                        session,
                        organization_id=identity.organization_id,
                        subject_id=subject_id,
                        actor_type="SERVICE",
                        actor_id=str(identity.credential_id),
                        action="SCENARIO_CREATED",
                        resource_type="scenario",
                        resource_id=str(scenario.id),
                        resource_version=str(scenario.base_version),
                        check_result="ALLOWED",
                        metadata_safe={"status": "UNSUPPORTED"},
                    )
                result = scenario.result or {}
                return ScenarioRecord(
                    scenario.id,
                    scenario.decision_id,
                    scenario.base_revision_id,
                    scenario.base_version,
                    str(
                        result.get(
                            "explanation",
                            "Для этих изменений недостаточно согласованных данных или разрешений.",
                        )
                    ),
                )
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc


def _identity(session: Any) -> ServiceIdentity:
    identity = session.info.get("creditshield_service_identity")
    if not isinstance(identity, ServiceIdentity):
        raise PermissionError("authenticated service identity is required")
    return identity


async def _current_policy(session: Any) -> DisclosurePolicy:
    row = await current_disclosure_policy(session)
    if row is None:
        raise RuntimeError("no active disclosure policy is available")
    try:
        return disclosure_policy_from_json(dict(row["policy_json"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("the active disclosure policy is invalid") from exc
