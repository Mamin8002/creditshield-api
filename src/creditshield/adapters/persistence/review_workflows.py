"""Review resources and fail-closed bank callback handling."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import select

from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.authorization import (
    bind_client_resource,
    current_disclosure_policy,
)
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.models import Review, disclosure_policy_from_json
from creditshield.adapters.persistence.resource_workflows import SQLAlchemyClientResourceGateway
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure
from creditshield.application.reviews import ReviewAuthorityUnavailable


class SQLAlchemyReviewWorkflowGateway:
    """Reuse established review creation/read transactions and guard bank callbacks."""

    def __init__(self, database: SQLAlchemyDatabase, *, idempotency_pepper: str) -> None:
        self._database = database
        self._resources = SQLAlchemyClientResourceGateway(
            database, idempotency_pepper=idempotency_pepper
        )

    async def create_review(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> Any:
        return await self._resources.create_review(
            service_token=service_token,
            explanation_id=explanation_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )

    async def get_review(self, *, service_token: str, review_id: UUID) -> Any:
        return await self._resources.get_review(service_token=service_token, review_id=review_id)

    @asynccontextmanager
    async def _transaction(self, service_token: str) -> AsyncIterator[Any]:
        try:
            async with self._database.tenant_transaction(service_token=service_token) as session:
                yield session
        except InvalidServiceCredential as exc:
            raise AuthenticationFailure from exc

    async def accept_review_event(
        self,
        *,
        service_token: str,
        review_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> None:
        """Reject callbacks until bank authority and state-transition policy are approved.

        The API credential and `reviews:events:write` permission establish tenant
        identity only. They do not prove that the bank approved the callback signing
        contract, event ordering, event-time semantics or transition matrix. No event
        or state is persisted while those decisions remain open.
        """

        if not idempotency_key:
            raise ValueError("idempotency key is required")
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="REVIEW",
                resource_id=review_id,
                permission="reviews:events:write",
            )
            await _require_current_policy(session)
            review = await session.scalar(
                select(Review).where(Review.id == review_id).with_for_update()
            )
            if review is None:
                raise PermissionError("review is unavailable")
            # Never infer callback authenticity or resolve an event conflict by time.
            raise ReviewAuthorityUnavailable(
                "the authoritative bank callback contract and approved transition "
                "matrix are unavailable"
            )


def _identity(session: Any) -> ServiceIdentity:
    identity = session.info.get("creditshield_service_identity")
    if not isinstance(identity, ServiceIdentity):
        raise PermissionError("authenticated service identity is required")
    return identity


async def _require_current_policy(session: Any) -> None:
    row = await current_disclosure_policy(session)
    try:
        disclosure_policy_from_json(dict(row["policy_json"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("the active disclosure policy is invalid") from exc
