"""Authenticated transaction gateway for immutable decision contexts."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.authorization import (
    bind_client_reference,
    subject_binding_reference_hash,
)
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.decisions import (
    DuplicateDecisionContext,
    SQLAlchemyDecisionContextGateway,
)
from creditshield.adapters.persistence.idempotency import IdempotencyConflict
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import (
    AuthenticationFailure,
    ContextAlreadyExists,
    IdempotencyMismatch,
    register_context,
)
from creditshield.application.ports import ContextRegistrationResult


class SQLAlchemyAuthenticatedContextGateway:
    """Owns auth transaction/scope binding and delegates pure context workflow."""

    def __init__(
        self,
        database: SQLAlchemyDatabase,
        *,
        subject_reference_pepper: str,
        idempotency_pepper: str,
    ) -> None:
        self._database = database
        self._subject_reference_pepper = subject_reference_pepper
        self._idempotency_pepper = idempotency_pepper

    async def register_authenticated_context(
        self,
        *,
        service_token: str,
        subject_ref: str,
        subject_binding_ref: str,
        idempotency_key: str,
        payload: dict[str, Any],
        related_decision_id: UUID | None,
    ) -> ContextRegistrationResult:
        try:
            async with self._database.tenant_transaction(service_token=service_token) as session:
                identity = session.info.get("creditshield_service_identity")
                if not isinstance(identity, ServiceIdentity):
                    raise PermissionError("authenticated service identity is required")
                await bind_client_reference(
                    session,
                    identity=identity,
                    service_token=service_token,
                    external_reference=subject_ref,
                    pepper=self._subject_reference_pepper,
                    permission="contexts:write",
                    create_subject=True,
                )
                binding_hash = subject_binding_reference_hash(
                    subject_binding_ref,
                    self._subject_reference_pepper,
                    organization_id=identity.organization_id,
                )
                result = await register_context(
                    SQLAlchemyDecisionContextGateway(
                        session,
                        identity=identity,
                        idempotency_pepper=self._idempotency_pepper,
                    ),
                    idempotency_key=idempotency_key,
                    payload=payload,
                    subject_binding_ref_hash=binding_hash,
                    related_decision_id=related_decision_id,
                )
                return ContextRegistrationResult(
                    context_id=result.context_id,
                    context_version=result.context_version,
                    data_hash=result.data_hash,
                    operation=result.operation,
                    created_at=result.created_at,
                    replayed=result.replayed,
                )
        except InvalidServiceCredential as exc:
            raise AuthenticationFailure from exc
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc
        except DuplicateDecisionContext as exc:
            raise ContextAlreadyExists from exc
