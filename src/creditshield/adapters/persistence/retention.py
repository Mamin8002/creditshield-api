"""Fail-closed, tenant-scoped retention and deletion-request workflow helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from creditshield.adapters.persistence.audit import append_audit_event
from creditshield.adapters.persistence.models import (
    Conversation,
    ConversationMessage,
    Decision,
    DecisionContext,
    DecisionRevision,
    DeletionRequest,
    DeliveryReceipt,
    DeliveryToken,
    EvidenceRecord,
    Explanation,
    ExplanationJob,
    IdempotencyRecord,
    OutboxEvent,
    Projection,
    RetentionPolicy,
    Review,
    ReviewEvent,
    Scenario,
    UsageOperation,
)
from creditshield.adapters.persistence.scope import TenantScope

RetentionAction = Literal["DELETE", "ANONYMIZE"]
ExecutionStatus = Literal["BLOCKED", "NOT_FOUND", "UNCHANGED"]
AuditActorType = Literal["SERVICE", "WORKER", "SYSTEM", "ADMIN"]
SubjectScopedRecord = (
    DecisionContext
    | Decision
    | DecisionRevision
    | Explanation
    | ExplanationJob
    | EvidenceRecord
    | Projection
    | Scenario
    | Conversation
    | ConversationMessage
    | Review
    | ReviewEvent
    | IdempotencyRecord
    | DeliveryToken
    | DeliveryReceipt
    | UsageOperation
    | OutboxEvent
)


@dataclass(frozen=True, slots=True)
class RetentionEligibility:
    """Configured action only; the model does not define the retention start event."""

    action: RetentionAction | None
    retention_days: int | None
    policy_id: UUID | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class LegalPrerequisites:
    """Trusted attestations supplied by the owning legal/operations workflow."""

    legal_basis_reference: str | None = None
    approval_reference: str | None = None
    subject_authority_verified: bool = False
    external_scope_verified: bool = False
    recovery_and_journal_ready: bool = False

    @property
    def satisfied(self) -> bool:
        return bool(
            self.legal_basis_reference
            and self.approval_reference
            and self.subject_authority_verified
            and self.external_scope_verified
            and self.recovery_and_journal_ready
        )


@dataclass(frozen=True, slots=True)
class DeletionExecutionResult:
    """A workflow outcome; this module deliberately performs no destructive writes."""

    status: ExecutionStatus
    reason: str | None
    request_id: UUID | None
    executed: bool = False


# Categories use stable model/table identifiers. Immutable evidence and snapshot
# categories are queryable for assessment but never eligible for destructive work.
_SUBJECT_MODELS: dict[str, type[SubjectScopedRecord]] = {
    "decision_contexts": DecisionContext,
    "decisions": Decision,
    "decision_revisions": DecisionRevision,
    "explanations": Explanation,
    "explanation_jobs": ExplanationJob,
    "evidence_records": EvidenceRecord,
    "projections": Projection,
    "scenarios": Scenario,
    "conversations": Conversation,
    "conversation_messages": ConversationMessage,
    "reviews": Review,
    "review_events": ReviewEvent,
    "idempotency_records": IdempotencyRecord,
    "delivery_tokens": DeliveryToken,
    "delivery_receipts": DeliveryReceipt,
    "usage_operations": UsageOperation,
    "outbox_events": OutboxEvent,
}
_IMMUTABLE_CATEGORIES = frozenset(
    {
        "decision_contexts",
        "decision_revisions",
        "evidence_records",
        "projections",
        "review_events",
        "delivery_receipts",
        "usage_operations",
    }
)


async def _require_tenant_session(session: AsyncSession, scope: TenantScope) -> None:
    """Validate scope against protected transaction rows exposed by SECURITY DEFINER APIs."""

    if scope.subject_id is None:
        raise ValueError("retention operations require a subject-bound tenant scope")
    result = await session.execute(
        text(
            "SELECT creditshield.current_organization_id() AS organization_id, "
            "creditshield.current_subject_id() AS subject_id, "
            "creditshield.current_integration_id() AS integration_id"
        )
    )
    row = result.mappings().one_or_none()
    if row is None or (
        row["organization_id"] != scope.organization_id
        or row["subject_id"] != scope.subject_id
        or row["integration_id"] != scope.integration_id
    ):
        raise PermissionError("retention operation requires the matching tenant-scoped session")


async def create_deletion_request(
    session: AsyncSession,
    *,
    scope: TenantScope,
    category: str,
    reason_code: str,
    actor_type: AuditActorType,
    actor_id: str,
) -> DeletionRequest:
    """Create a request and its audit event in the caller-owned transaction."""

    await _require_tenant_session(session, scope)
    if not category or len(category) > 60 or not reason_code or len(reason_code) > 80:
        raise ValueError("category and reason code must be non-empty and within model limits")
    if not actor_id or len(actor_id) > 160:
        raise ValueError("a valid audit actor identifier is required")

    request = DeletionRequest(
        id=uuid4(),
        organization_id=scope.organization_id,
        integration_id=scope.integration_id,
        subject_id=scope.subject_id,
        category=category,
        status="PENDING",
        reason_code=reason_code,
    )
    session.add(request)
    await session.flush()
    await append_audit_event(
        session,
        organization_id=scope.organization_id,
        subject_id=scope.subject_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="DELETION_REQUEST_CREATED",
        resource_type="deletion_request",
        resource_id=str(request.id),
        check_result="ALLOWED",
        metadata_safe={"category": category, "reason_code": reason_code},
    )
    return request


async def evaluate_retention_eligibility(
    session: AsyncSession,
    *,
    organization_id: UUID,
    category: str,
) -> RetentionEligibility:
    """Return the configured action, without guessing a retention start timestamp."""

    current_organization_id = await session.scalar(
        text("SELECT creditshield.current_organization_id()")
    )
    if current_organization_id != organization_id:
        raise PermissionError("retention policy lookup requires the matching organization scope")
    policy = await session.scalar(
        select(RetentionPolicy).where(
            RetentionPolicy.organization_id == organization_id,
            RetentionPolicy.category == category,
        )
    )
    if policy is None:
        return RetentionEligibility(None, None, None, "POLICY_MISSING")
    if not policy.enabled:
        return RetentionEligibility(None, policy.retention_days, policy.id, "POLICY_DISABLED")
    if policy.legal_hold:
        return RetentionEligibility(None, policy.retention_days, policy.id, "LEGAL_HOLD_ACTIVE")
    if policy.retention_days is None:
        return RetentionEligibility(None, None, policy.id, "RETENTION_PERIOD_UNDEFINED")
    if policy.action == "RESTRICT":
        return RetentionEligibility(None, policy.retention_days, policy.id, "POLICY_RESTRICTS")
    if policy.action not in {"DELETE", "ANONYMIZE"}:
        return RetentionEligibility(None, policy.retention_days, policy.id, "POLICY_ACTION_INVALID")
    return RetentionEligibility(
        cast(RetentionAction, policy.action), policy.retention_days, policy.id, None
    )


async def select_candidate_subject_records(
    session: AsyncSession,
    *,
    scope: TenantScope,
    category: str,
) -> list[SubjectScopedRecord]:
    """Select category records using a verified tenant session and explicit subject scope."""

    await _require_tenant_session(session, scope)
    model = _SUBJECT_MODELS.get(category)
    if model is None:
        raise ValueError("category is not a supported subject-scoped persistence table")
    statement = select(model).where(
        model.organization_id == scope.organization_id,
        model.subject_id == scope.subject_id,
    )
    return list(await session.scalars(statement))


async def execute_deletion_request(
    session: AsyncSession,
    *,
    scope: TenantScope,
    request_id: UUID,
    legal_prerequisites: LegalPrerequisites | None = None,
) -> DeletionExecutionResult:
    """Fail closed; never delete or anonymize records in this incomplete workflow.

    The current schema has no legal-basis approval, per-store verification or independent
    journal model, and this module has no approved destructive executor. The request is
    therefore marked BLOCKED rather than claiming completion or partially erasing data.
    """

    await _require_tenant_session(session, scope)
    # Lock through a narrow SECURITY DEFINER function. The API role intentionally
    # has no direct UPDATE privilege, which PostgreSQL otherwise requires for
    # SELECT FOR UPDATE.
    lock_result = await session.execute(
        text("SELECT creditshield.lock_deletion_request(:request_id)"),
        {"request_id": request_id},
    )
    if lock_result.scalar_one() is not True:
        return DeletionExecutionResult("NOT_FOUND", "REQUEST_NOT_FOUND", None)
    request = await session.scalar(
        select(DeletionRequest)
        .where(
            DeletionRequest.id == request_id,
            DeletionRequest.organization_id == scope.organization_id,
            DeletionRequest.subject_id == scope.subject_id,
        )
        .execution_options(populate_existing=True)
    )
    if request is None:
        return DeletionExecutionResult("NOT_FOUND", "REQUEST_NOT_FOUND", None)
    if request.status != "PENDING":
        # IN_PROGRESS is owned by another workflow; BLOCKED is terminal and its
        # persisted reason is authoritative. Never re-audit or invent a new one.
        return DeletionExecutionResult("UNCHANGED", request.reason_code, request.id)

    eligibility = await evaluate_retention_eligibility(
        session,
        organization_id=scope.organization_id,
        category=request.category,
    )
    if eligibility.action is None:
        block_reason = eligibility.reason or "RETENTION_POLICY_UNAVAILABLE"
    elif request.category in _IMMUTABLE_CATEGORIES:
        block_reason = "IMMUTABLE_RECORDS_REQUIRE_SEPARATE_APPROVED_HANDLING"
    elif legal_prerequisites is None or not legal_prerequisites.satisfied:
        block_reason = "LEGAL_PREREQUISITES_UNSATISFIED"
    else:
        block_reason = "DELETION_EXECUTOR_NOT_CONFIGURED"

    blocked = await session.scalar(
        text("SELECT creditshield.block_deletion_request(:request_id, :reason_code)"),
        {"request_id": request.id, "reason_code": block_reason},
    )
    if blocked is not True:
        raise PermissionError("deletion request could not be blocked in the verified subject scope")
    set_committed_value(request, "status", "BLOCKED")
    set_committed_value(request, "reason_code", block_reason)
    await append_audit_event(
        session,
        organization_id=scope.organization_id,
        subject_id=scope.subject_id,
        actor_type="WORKER",
        actor_id="retention-workflow",
        action="DELETION_REQUEST_BLOCKED",
        resource_type="deletion_request",
        resource_id=str(request.id),
        check_result="DENIED",
        metadata_safe={"category": request.category, "reason_code": block_reason},
    )
    return DeletionExecutionResult("BLOCKED", block_reason, request.id)
