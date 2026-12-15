"""Infrastructure ports consumed by application and transport layers."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from creditshield.core.explanations import ClientProjection


class DatabaseHealthPort(Protocol):
    """Minimal readiness contract; it exposes no SQLAlchemy types to callers."""

    async def check(self) -> None:
        """Return normally when the required database is reachable."""


class AsyncClosePort(Protocol):
    """Resource lifecycle contract for adapters owned by a process."""

    async def close(self) -> None:
        """Release adapter resources."""


class MetricsPort(Protocol):
    def observe_request(self, method: str, route: str, outcome: str, seconds: float) -> None: ...

    def observe_dependency(self, dependency: str, outcome: str) -> None: ...

    def render(self) -> str: ...


@dataclass(frozen=True, slots=True)
class ContextReservation:
    resource_id: UUID
    replayed: bool


@dataclass(frozen=True, slots=True)
class DecisionContextRecord:
    context_id: UUID
    context_version: int
    data_hash: str
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]
    created_at: datetime


class DecisionContextGatewayPort(Protocol):
    """Persistence operations required by the context registration use case."""

    async def reserve(
        self,
        *,
        resource_id: UUID,
        idempotency_key: str,
        payload: dict[str, Any],
        expires_at: datetime,
    ) -> ContextReservation:
        """Reserve the operation key in the caller's transaction."""

    async def get(self, context_id: UUID) -> DecisionContextRecord:
        """Read a context under current service and subject permissions."""

    async def next_version(self, operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]) -> int:
        """Allocate the next subject-scoped immutable context version."""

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
        """Persist the immutable context and audit event in the same transaction."""


@dataclass(frozen=True, slots=True)
class ContextRegistrationResult:
    context_id: UUID
    context_version: int
    data_hash: str
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]
    created_at: datetime
    replayed: bool


class AuthenticatedContextRegistrationPort(Protocol):
    async def register_authenticated_context(
        self,
        *,
        service_token: str,
        subject_ref: str,
        subject_binding_ref: str,
        idempotency_key: str,
        payload: dict[str, Any],
        related_decision_id: UUID | None,
    ) -> ContextRegistrationResult: ...


@dataclass(frozen=True, slots=True)
class DecisionWriteResult:
    decision_id: UUID
    revision_id: UUID
    revision_version: int
    data_hash: str
    previous_revision_id: UUID | None = None


class DecisionWriteGatewayPort(Protocol):
    async def create_decision(
        self,
        *,
        service_token: str,
        context_id: UUID,
        idempotency_key: str,
        feature_snapshot: dict[str, Any],
        data_hash: str,
    ) -> DecisionWriteResult: ...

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
    ) -> DecisionWriteResult: ...


@dataclass(frozen=True, slots=True)
class ExplanationRecord:
    explanation_id: UUID
    decision_id: UUID
    revision_id: UUID
    revision_version: int
    status: str
    result_version: int
    projection_id: UUID | None
    created_at: datetime
    projection: ClientProjection | None = None


@dataclass(frozen=True, slots=True)
class ScenarioRecord:
    scenario_id: UUID
    decision_id: UUID
    revision_id: UUID
    base_version: int
    explanation: str


class ExplanationGatewayPort(Protocol):
    async def enqueue_explanation(
        self, *, service_token: str, decision_id: UUID, idempotency_key: str
    ) -> ExplanationRecord: ...

    async def read_explanation(
        self, *, service_token: str, explanation_id: UUID
    ) -> ExplanationRecord: ...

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
    ) -> ScenarioRecord: ...
