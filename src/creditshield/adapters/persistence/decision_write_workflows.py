"""Atomic SQLAlchemy gateways for decision creation and revision workflows."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import select, text

from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.authorization import bind_client_context
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.decisions import (
    DuplicateDecision,
    RevisionConflict,
    append_decision_revision,
    get_decision_context,
)
from creditshield.adapters.persistence.decisions import register_decision as persist_decision
from creditshield.adapters.persistence.idempotency import IdempotencyConflict, reserve_idempotency
from creditshield.adapters.persistence.models import Decision, DecisionRevision, Explanation
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import (
    AuthenticationFailure,
    DecisionAlreadyExists,
    IdempotencyMismatch,
    RevisionConflictError,
    validate_context_binding,
)
from creditshield.application.ports import DecisionContextRecord, DecisionWriteResult


class SQLAlchemyDecisionWriteGateway:
    """Owns tenant transactions, resource binding, idempotency and state writes."""

    def __init__(
        self,
        database: SQLAlchemyDatabase,
        *,
        decision_reference_pepper: str,
        idempotency_pepper: str,
    ) -> None:
        self._database = database
        self._decision_reference_pepper = decision_reference_pepper
        self._idempotency_pepper = idempotency_pepper

    async def create_decision(
        self,
        *,
        service_token: str,
        context_id: UUID,
        idempotency_key: str,
        feature_snapshot: dict[str, Any],
        data_hash: str,
    ) -> DecisionWriteResult:
        try:
            async with self._database.tenant_transaction(service_token=service_token) as session:
                identity = _identity(session)
                await bind_client_context(
                    session,
                    identity=identity,
                    service_token=service_token,
                    context_id=context_id,
                    permission="decisions:write",
                )
                context = await get_decision_context(
                    session,
                    identity=identity,
                    context_id=context_id,
                    permission="decisions:write",
                )
                validate_context_binding(
                    DecisionContextRecord(
                        context.id,
                        context.context_version,
                        context.data_hash,
                        cast(Literal["REGISTER_DECISION", "REVISE_DECISION"], context.operation),
                        context.created_at,
                    ),
                    data_hash=data_hash,
                    operation="REGISTER_DECISION",
                )
                external_ref = context.trusted_metadata.get("external_decision_id")
                if not isinstance(external_ref, str) or not external_ref:
                    raise ValueError("trusted context does not contain external_decision_id")
                external_hash = _decision_reference_hash(
                    external_ref, self._decision_reference_pepper, identity.organization_id
                )
                decision_id, revision_id = uuid4(), uuid4()
                subject_id = cast(
                    UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
                )
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createDecision",
                    target_key="collection",
                    idempotency_key=idempotency_key,
                    payload=feature_snapshot,
                    resource_type="decision_revision",
                    resource_id=revision_id,
                    response_status=201,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    context_ref=(str(context.id), context.context_version),
                    profile_version=context.profile_version,
                )
                if reservation.replayed:
                    revision = await session.scalar(
                        select(DecisionRevision).where(
                            DecisionRevision.id == reservation.resource_id
                        )
                    )
                    if revision is None:
                        raise PermissionError("idempotent decision resource is unavailable")
                    stored = await session.scalar(
                        select(Decision).where(Decision.id == revision.decision_id)
                    )
                    explanation = await session.scalar(
                        select(Explanation).where(Explanation.revision_id == revision.id)
                    )
                    if stored is None or explanation is None:
                        raise RuntimeError("decision registration result is incomplete")
                    return DecisionWriteResult(
                        stored.id, revision.id, revision.revision_version, revision.data_hash
                    )
                result = await persist_decision(
                    session,
                    identity=identity,
                    external_decision_ref_hash=external_hash,
                    context_id=context_id,
                    feature_snapshot=feature_snapshot,
                    data_hash=data_hash,
                    decision_id=decision_id,
                    revision_id=revision_id,
                )
                return DecisionWriteResult(
                    result.decision_id, result.revision_id, result.version, data_hash
                )
        except InvalidServiceCredential as exc:
            raise AuthenticationFailure from exc
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc
        except DuplicateDecision as exc:
            raise DecisionAlreadyExists from exc

    async def create_revision(
        self,
        *,
        service_token: str,
        context_id: UUID,
        decision_id: UUID,
        idempotency_key: str,
        payload: dict[str, Any],
        feature_snapshot: dict[str, Any],
        data_hash: str,
        expected_version: int,
        previous_revision_id: UUID,
        reason_code: str,
    ) -> DecisionWriteResult:
        try:
            async with self._database.tenant_transaction(service_token=service_token) as session:
                identity = _identity(session)
                await bind_client_context(
                    session,
                    identity=identity,
                    service_token=service_token,
                    context_id=context_id,
                    permission="decisions:revise",
                )
                context = await get_decision_context(
                    session,
                    identity=identity,
                    context_id=context_id,
                    permission="decisions:revise",
                )
                validate_context_binding(
                    DecisionContextRecord(
                        context.id,
                        context.context_version,
                        context.data_hash,
                        cast(
                            Literal["REGISTER_DECISION", "REVISE_DECISION"],
                            context.operation,
                        ),
                        context.created_at,
                    ),
                    data_hash=data_hash,
                    operation="REVISE_DECISION",
                )
                if context.related_decision_id != decision_id:
                    raise PermissionError("revision context does not belong to this decision")
                revision_id = uuid4()
                subject_id = cast(
                    UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
                )
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createDecisionRevision",
                    target_key=str(decision_id),
                    idempotency_key=idempotency_key,
                    payload=payload,
                    resource_type="decision_revision",
                    resource_id=revision_id,
                    response_status=201,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    fingerprint_target=str(decision_id),
                    context_ref=(str(context.id), context.context_version),
                    profile_version=context.profile_version,
                )
                if reservation.replayed:
                    revision = await session.scalar(
                        select(DecisionRevision).where(
                            DecisionRevision.id == reservation.resource_id
                        )
                    )
                    if revision is None:
                        raise PermissionError("idempotent revision resource is unavailable")
                    return DecisionWriteResult(
                        revision.decision_id,
                        revision.id,
                        revision.revision_version,
                        revision.data_hash,
                        revision.previous_revision_id,
                    )
                result = await append_decision_revision(
                    session,
                    identity=identity,
                    decision_id=decision_id,
                    expected_version=expected_version,
                    previous_revision_id=previous_revision_id,
                    reason_code=reason_code,
                    context_id=context_id,
                    feature_snapshot=feature_snapshot,
                    data_hash=data_hash,
                    revision_id=revision_id,
                )
                return DecisionWriteResult(
                    result.decision_id,
                    result.revision_id,
                    result.version,
                    data_hash,
                    previous_revision_id,
                )
        except InvalidServiceCredential as exc:
            raise AuthenticationFailure from exc
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc
        except RevisionConflict as exc:
            raise RevisionConflictError from exc


def _identity(session: Any) -> ServiceIdentity:
    identity = session.info.get("creditshield_service_identity")
    if not isinstance(identity, ServiceIdentity):
        raise PermissionError("authenticated service identity is required")
    return identity


def _decision_reference_hash(reference: str, pepper: str, organization_id: UUID) -> bytes:
    if not reference or len(reference) > 160 or len(pepper) < 32:
        raise ValueError("trusted external decision reference is invalid")
    message = (
        b"creditshield.decision-reference.v1\x00"
        + organization_id.bytes
        + b"\x00"
        + reference.encode()
    )
    return hmac.new(pepper.encode(), message, hashlib.sha256).digest()
