"""Atomic persistence workflows for decision contexts, snapshots and revisions."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.audit import append_audit_event
from creditshield.adapters.persistence.feature_evidence import build_feature_evidence_records
from creditshield.adapters.persistence.idempotency import reserve_idempotency
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    ExplanationJob,
)
from creditshield.adapters.persistence.scope import ServiceIdentity, TenantScope
from creditshield.application.ports import ContextReservation, DecisionContextRecord
from creditshield.domain.canonical_json import decision_data_hash
from creditshield.domain.features import FEATURE_KEYS

COUNT_FEATURE_KEYS = frozenset(
    {
        "age",
        "NumberOfTime30-59DaysPastDueNotWorse",
        "NumberOfOpenCreditLinesAndLoans",
        "NumberOfTimes90DaysLate",
        "NumberRealEstateLoansOrLines",
        "NumberOfTime60-89DaysPastDueNotWorse",
        "NumberOfDependents",
    }
)
NULLABLE_FEATURE_KEYS = frozenset({"MonthlyIncome", "NumberOfDependents"})


class RevisionConflict(Exception):
    """The caller's expected decision version is no longer current."""


class DuplicateDecision(Exception):
    """The bank decision reference is already registered for this integration."""


class DuplicateDecisionContext(Exception):
    """The subject already has the contract's single context slot for this operation."""


@dataclass(frozen=True, slots=True)
class StoredDecision:
    decision_id: UUID
    revision_id: UUID
    explanation_id: UUID
    job_id: UUID
    version: int


class SQLAlchemyDecisionContextGateway:
    """SQLAlchemy implementation of the application decision-context port."""

    def __init__(
        self, session: AsyncSession, *, identity: ServiceIdentity, idempotency_pepper: str
    ) -> None:
        self._session = session
        self._identity = identity
        self._idempotency_pepper = idempotency_pepper

    async def reserve(
        self,
        *,
        resource_id: UUID,
        idempotency_key: str,
        payload: dict[str, Any],
        expires_at: datetime,
    ) -> ContextReservation:
        scope = await _verified_scope(self._session, self._identity, permission="contexts:write")
        reservation = await reserve_idempotency(
            self._session,
            organization_id=scope.organization_id,
            integration_id=scope.integration_id,
            subject_id=scope.subject_id,
            operation_id="registerDecisionContext",
            target_key="collection",
            idempotency_key=idempotency_key,
            payload=payload,
            resource_type="decision_context",
            resource_id=resource_id,
            response_status=201,
            expires_at=expires_at,
            pepper=self._idempotency_pepper,
            profile_version=str(payload["profile_version"]),
        )
        return ContextReservation(reservation.resource_id, reservation.replayed)

    async def get(self, context_id: UUID) -> DecisionContextRecord:
        context = await get_decision_context(
            self._session, identity=self._identity, context_id=context_id
        )
        return DecisionContextRecord(
            context_id=context.id,
            context_version=context.context_version,
            data_hash=context.data_hash,
            operation=cast(Literal["REGISTER_DECISION", "REVISE_DECISION"], context.operation),
            created_at=context.created_at,
        )

    async def next_version(self, operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]) -> int:
        return await next_decision_context_version(
            self._session, identity=self._identity, operation=operation
        )

    async def create(
        self,
        *,
        context_id: UUID,
        context_version: int,
        operation: Literal["REGISTER_DECISION", "REVISE_DECISION"],
        related_decision_id: UUID | None,
        subject_binding_ref_hash: bytes,
        product_code: str,
        profile_version: str,
        trusted_metadata: dict[str, Any],
        data_hash: str,
    ) -> UUID:
        return await register_decision_context(
            self._session,
            identity=self._identity,
            context_id=context_id,
            context_version=context_version,
            operation=operation,
            related_decision_id=related_decision_id,
            subject_binding_ref_hash=subject_binding_ref_hash,
            product_code=product_code,
            profile_version=profile_version,
            trusted_metadata=trusted_metadata,
            data_hash=data_hash,
        )


async def _verified_scope(
    session: AsyncSession, identity: ServiceIdentity, *, permission: str
) -> TenantScope:
    if session.info.get("creditshield_service_identity") != identity:
        raise PermissionError(
            "service identity is not bound to the active authenticated transaction"
        )
    identity.require(permission)
    row = (
        (
            await session.execute(
                text(
                    "SELECT creditshield.current_organization_id() AS organization_id, "
                    "creditshield.current_integration_id() AS integration_id, "
                    "creditshield.current_subject_id() AS subject_id, "
                    "creditshield.current_credential_id() AS credential_id"
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["subject_id"] is None:
        raise PermissionError("verified organization, integration and client scope are required")
    scope = TenantScope(
        organization_id=cast(UUID, row["organization_id"]),
        integration_id=cast(UUID, row["integration_id"]),
        subject_id=cast(UUID, row["subject_id"]),
    )
    if (
        scope.organization_id != identity.organization_id
        or scope.integration_id != identity.integration_id
        or row["credential_id"] != identity.credential_id
    ):
        raise PermissionError("service identity does not match the active database scope")
    return scope


async def _lock_context_version_scope(
    session: AsyncSession,
    *,
    scope: TenantScope,
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"],
) -> None:
    """Serialize context-version allocation without granting UPDATE on subjects."""

    lock_key = (
        f"decision-context-version:{scope.organization_id}:"
        f"{scope.integration_id}:{scope.subject_id}:{operation}"
    )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    )


def _validate_hash(value: str, name: str) -> None:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{name} must be a lowercase SHA-256 hex digest")


def _validate_features(features: dict[str, Any]) -> None:
    if set(features) != set(FEATURE_KEYS):
        raise ValueError("feature snapshot must contain exactly the ten contract feature keys")
    for key, value in features.items():
        if value is None:
            if key not in NULLABLE_FEATURE_KEYS:
                raise ValueError(f"feature {key} cannot be null")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
            raise ValueError(f"feature {key} must be an exact integer or Decimal number")
        try:
            finite = value.is_finite() if isinstance(value, Decimal) else math.isfinite(value)
        except OverflowError as exc:
            raise ValueError(f"feature {key} is outside the supported numeric range") from exc
        if not finite:
            raise ValueError(f"feature {key} must be finite")
        if key in COUNT_FEATURE_KEYS:
            is_integer = isinstance(value, int) or (
                isinstance(value, Decimal) and value == value.to_integral_value()
            )
            if not is_integer or value < 0:
                raise ValueError(f"feature {key} must be a non-negative integer")


async def _load_context(
    session: AsyncSession,
    *,
    scope: TenantScope,
    context_id: UUID,
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"],
) -> DecisionContext:
    context = await session.scalar(
        select(DecisionContext).where(
            DecisionContext.id == context_id,
            DecisionContext.organization_id == scope.organization_id,
            DecisionContext.integration_id == scope.integration_id,
            DecisionContext.subject_id == scope.subject_id,
            DecisionContext.operation == operation,
        )
    )
    if context is None:
        raise PermissionError("trusted decision context is unavailable in the active client scope")
    return context


async def register_decision_context(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    context_id: UUID | None = None,
    context_version: int,
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"],
    related_decision_id: UUID | None = None,
    subject_binding_ref_hash: bytes,
    product_code: str,
    profile_version: str,
    trusted_metadata: dict[str, Any],
    data_hash: str,
) -> UUID:
    """Persist an immutable bank-trusted context under the active client scope."""

    scope = await _verified_scope(session, identity, permission="contexts:write")
    await _lock_context_version_scope(session, scope=scope, operation=operation)
    occupied = await session.scalar(
        select(DecisionContext.id).where(
            DecisionContext.organization_id == scope.organization_id,
            DecisionContext.integration_id == scope.integration_id,
            DecisionContext.subject_id == scope.subject_id,
            DecisionContext.operation == operation,
            DecisionContext.context_version == context_version,
        )
    )
    if occupied is not None:
        raise DuplicateDecisionContext(
            "the decision context slot for this subject and operation is already occupied"
        )
    if context_version < 1:
        raise ValueError("context_version must be positive")
    if (
        not product_code
        or len(product_code) > 80
        or not profile_version
        or len(profile_version) > 96
    ):
        raise ValueError(
            "product_code and profile_version are required and limited to 80 characters"
        )
    _validate_hash(data_hash, "data_hash")
    if len(subject_binding_ref_hash) != 32:
        raise ValueError("subject binding reference hash must be 32 bytes")
    if operation == "REGISTER_DECISION" and related_decision_id is not None:
        raise ValueError("REGISTER_DECISION context cannot reference an existing decision")
    if operation == "REVISE_DECISION" and related_decision_id is None:
        raise ValueError("REVISE_DECISION context requires related_decision_id")
    if related_decision_id is not None:
        related_decision = await session.scalar(
            select(Decision.id).where(
                Decision.id == related_decision_id,
                Decision.organization_id == scope.organization_id,
                Decision.integration_id == scope.integration_id,
                Decision.subject_id == scope.subject_id,
                Decision.status == "ACTIVE",
            )
        )
        if related_decision is None:
            raise PermissionError("related decision is unavailable in the active client scope")
    context = DecisionContext(
        id=context_id,
        organization_id=scope.organization_id,
        integration_id=scope.integration_id,
        subject_id=cast(UUID, scope.subject_id),
        context_version=context_version,
        operation=operation,
        related_decision_id=related_decision_id,
        subject_binding_ref_hash=subject_binding_ref_hash,
        product_code=product_code,
        profile_version=profile_version,
        trusted_metadata=trusted_metadata,
        data_hash=data_hash,
    )
    session.add(context)
    await session.flush()
    await append_audit_event(
        session,
        organization_id=scope.organization_id,
        subject_id=scope.subject_id,
        actor_type="SERVICE",
        actor_id=str(identity.credential_id),
        action="DECISION_CONTEXT_REGISTERED",
        resource_type="decision_context",
        resource_id=str(context.id),
        resource_version=str(context_version),
        check_result="ALLOWED",
        metadata_safe={"operation": operation, "data_hash": data_hash},
    )
    return context.id


async def get_decision_context(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    context_id: UUID,
    permission: str = "contexts:write",
) -> DecisionContext:
    """Read an immutable context only inside the currently authenticated subject scope."""

    scope = await _verified_scope(session, identity, permission=permission)
    context = await session.scalar(
        select(DecisionContext).where(
            DecisionContext.id == context_id,
            DecisionContext.organization_id == scope.organization_id,
            DecisionContext.integration_id == scope.integration_id,
            DecisionContext.subject_id == scope.subject_id,
        )
    )
    if context is None:
        raise PermissionError("decision context is unavailable in the active client scope")
    return context


async def next_decision_context_version(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"],
) -> int:
    """Lock the subject and allocate the next context version without races."""

    scope = await _verified_scope(session, identity, permission="contexts:write")
    await _lock_context_version_scope(session, scope=scope, operation=operation)
    current = await session.scalar(
        select(func.max(DecisionContext.context_version)).where(
            DecisionContext.organization_id == scope.organization_id,
            DecisionContext.integration_id == scope.integration_id,
            DecisionContext.subject_id == scope.subject_id,
            DecisionContext.operation == operation,
        )
    )
    return int(current or 0) + 1


async def register_decision(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    external_decision_ref_hash: bytes,
    context_id: UUID,
    feature_snapshot: dict[str, Any],
    data_hash: str,
    decision_id: UUID | None = None,
    revision_id: UUID | None = None,
    max_attempts: int = 5,
) -> StoredDecision:
    """Atomically create a decision, immutable revision, explanation and durable job."""

    scope = await _verified_scope(session, identity, permission="decisions:write")
    if len(external_decision_ref_hash) != 32:
        raise ValueError("external decision reference hash must be 32 bytes")
    if not 1 <= max_attempts <= 20:
        raise ValueError("max_attempts must be between 1 and 20")
    _validate_features(feature_snapshot)
    _validate_hash(data_hash, "data_hash")
    schema_version = "creditshield.decision-features.v1"
    expected_data_hash = decision_data_hash(
        schema_version=schema_version,
        operation="REGISTER_DECISION",
        body=feature_snapshot,
    )
    if data_hash != expected_data_hash:
        raise ValueError("data_hash does not match the canonical feature snapshot")
    context = await _load_context(
        session,
        scope=scope,
        context_id=context_id,
        operation="REGISTER_DECISION",
    )
    if (
        context.related_decision_id is not None
        or context.subject_binding_ref_hash is None
        or context.data_hash != expected_data_hash
    ):
        raise ValueError("trusted context is not bound to this exact feature snapshot")
    existing = await session.scalar(
        select(Decision.id).where(
            Decision.organization_id == scope.organization_id,
            Decision.integration_id == scope.integration_id,
            Decision.external_decision_ref_hash == external_decision_ref_hash,
        )
    )
    if existing is not None:
        raise DuplicateDecision("external decision reference is already registered")

    decision = Decision(
        id=decision_id,
        organization_id=scope.organization_id,
        integration_id=scope.integration_id,
        subject_id=cast(UUID, scope.subject_id),
        external_decision_ref_hash=external_decision_ref_hash,
        current_version=0,
        status="ACTIVE",
    )
    session.add(decision)
    await session.flush()

    revision = DecisionRevision(
        id=revision_id,
        organization_id=scope.organization_id,
        decision_id=decision.id,
        integration_id=scope.integration_id,
        subject_id=cast(UUID, scope.subject_id),
        context_id=context.id,
        revision_version=1,
        schema_version=schema_version,
        feature_snapshot=feature_snapshot,
        trusted_snapshot={
            "context_id": str(context.id),
            "context_version": context.context_version,
            "product_code": context.product_code,
            "profile_version": context.profile_version,
            "subject_binding_ref_hash": context.subject_binding_ref_hash.hex(),
            "trusted_metadata": context.trusted_metadata,
        },
        data_hash=data_hash,
    )
    session.add(revision)
    await session.flush()
    evidence_records = build_feature_evidence_records(
        organization_id=scope.organization_id,
        subject_id=cast(UUID, scope.subject_id),
        revision_id=revision.id,
        feature_snapshot=feature_snapshot,
        trusted_metadata=context.trusted_metadata,
    )
    session.add_all(evidence_records)
    decision.current_revision_id = revision.id
    decision.current_version = 1

    explanation = Explanation(
        organization_id=scope.organization_id,
        decision_id=decision.id,
        revision_id=revision.id,
        subject_id=cast(UUID, scope.subject_id),
        status="QUEUED",
        result_version=0,
        current=True,
    )
    session.add(explanation)
    await session.flush()
    job = ExplanationJob(
        organization_id=scope.organization_id,
        subject_id=cast(UUID, scope.subject_id),
        explanation_id=explanation.id,
        status="QUEUED",
        attempts=0,
        max_attempts=max_attempts,
    )
    session.add(job)
    await session.flush()
    await append_audit_event(
        session,
        organization_id=scope.organization_id,
        subject_id=scope.subject_id,
        actor_type="SERVICE",
        actor_id=str(identity.credential_id),
        action="DECISION_REGISTERED",
        resource_type="decision",
        resource_id=str(decision.id),
        resource_version="1",
        check_result="ALLOWED",
        metadata_safe={"revision_id": str(revision.id), "data_hash": data_hash},
    )
    return StoredDecision(decision.id, revision.id, explanation.id, job.id, 1)


async def append_decision_revision(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    decision_id: UUID,
    expected_version: int,
    previous_revision_id: UUID,
    reason_code: str,
    context_id: UUID,
    feature_snapshot: dict[str, Any],
    data_hash: str,
    revision_id: UUID | None = None,
    max_attempts: int = 5,
) -> StoredDecision:
    """Append a revision with optimistic version checking and supersede the prior result."""

    scope = await _verified_scope(session, identity, permission="decisions:revise")
    if expected_version < 1:
        raise ValueError("expected_version must be positive")
    if not reason_code or len(reason_code) > 96:
        raise ValueError("reason_code is required and limited to 96 characters")
    if not 1 <= max_attempts <= 20:
        raise ValueError("max_attempts must be between 1 and 20")
    _validate_features(feature_snapshot)
    _validate_hash(data_hash, "data_hash")
    schema_version = "creditshield.decision-revision.v1"
    revision_body = {
        "previous_revision_id": str(previous_revision_id),
        "expected_version": expected_version,
        "reason_code": reason_code,
        "features": feature_snapshot,
    }
    expected_data_hash = decision_data_hash(
        schema_version=schema_version,
        operation="REVISE_DECISION",
        body=revision_body,
    )
    if data_hash != expected_data_hash:
        raise ValueError("data_hash does not match the canonical revision request")
    context = await _load_context(
        session,
        scope=scope,
        context_id=context_id,
        operation="REVISE_DECISION",
    )
    decision = await session.scalar(
        select(Decision)
        .where(
            Decision.id == decision_id,
            Decision.organization_id == scope.organization_id,
            Decision.integration_id == scope.integration_id,
            Decision.subject_id == scope.subject_id,
        )
        .with_for_update()
    )
    if decision is None:
        raise PermissionError("decision is unavailable in the active client scope")
    if decision.status != "ACTIVE":
        raise PermissionError("only an active decision can receive a new revision")
    if decision.current_version != expected_version or decision.current_revision_id is None:
        raise RevisionConflict("decision version has changed; reload the current revision")
    if decision.current_revision_id != previous_revision_id:
        raise RevisionConflict("previous_revision_id is no longer the current decision revision")
    if (
        context.related_decision_id != decision.id
        or context.subject_binding_ref_hash is None
        or context.data_hash != expected_data_hash
    ):
        raise PermissionError(
            "revision context is not bound to this decision and exact revision body"
        )

    new_version = decision.current_version + 1
    revision = DecisionRevision(
        id=revision_id,
        organization_id=scope.organization_id,
        decision_id=decision.id,
        integration_id=scope.integration_id,
        subject_id=cast(UUID, scope.subject_id),
        context_id=context.id,
        previous_revision_id=decision.current_revision_id,
        revision_version=new_version,
        schema_version=schema_version,
        feature_snapshot=feature_snapshot,
        trusted_snapshot={
            "context_id": str(context.id),
            "context_version": context.context_version,
            "product_code": context.product_code,
            "profile_version": context.profile_version,
            "subject_binding_ref_hash": context.subject_binding_ref_hash.hex(),
            "trusted_metadata": context.trusted_metadata,
        },
        data_hash=data_hash,
        reason_code=reason_code,
    )
    session.add(revision)
    await session.flush()
    evidence_records = build_feature_evidence_records(
        organization_id=scope.organization_id,
        subject_id=cast(UUID, scope.subject_id),
        revision_id=revision.id,
        feature_snapshot=feature_snapshot,
        trusted_metadata=context.trusted_metadata,
    )
    session.add_all(evidence_records)

    await session.execute(
        update(Explanation)
        .where(
            Explanation.organization_id == scope.organization_id,
            Explanation.decision_id == decision.id,
            Explanation.current.is_(True),
        )
        .values(status="SUPERSEDED", current=False)
    )
    decision.current_revision_id = revision.id
    decision.current_version = new_version

    explanation = Explanation(
        organization_id=scope.organization_id,
        decision_id=decision.id,
        revision_id=revision.id,
        subject_id=cast(UUID, scope.subject_id),
        status="QUEUED",
        result_version=0,
        current=True,
    )
    session.add(explanation)
    await session.flush()
    job = ExplanationJob(
        organization_id=scope.organization_id,
        subject_id=cast(UUID, scope.subject_id),
        explanation_id=explanation.id,
        status="QUEUED",
        attempts=0,
        max_attempts=max_attempts,
    )
    session.add(job)
    await session.flush()
    await append_audit_event(
        session,
        organization_id=scope.organization_id,
        subject_id=scope.subject_id,
        actor_type="SERVICE",
        actor_id=str(identity.credential_id),
        action="DECISION_REVISION_APPENDED",
        resource_type="decision",
        resource_id=str(decision.id),
        resource_version=str(new_version),
        check_result="ALLOWED",
        metadata_safe={"revision_id": str(revision.id), "data_hash": data_hash},
    )
    return StoredDecision(decision.id, revision.id, explanation.id, job.id, new_version)
