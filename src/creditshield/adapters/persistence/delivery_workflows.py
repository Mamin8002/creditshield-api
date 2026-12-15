"""PostgreSQL receipt validation and idempotent CLIENT_DISPLAYED persistence."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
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
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.idempotency import IdempotencyConflict, reserve_idempotency
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    DeliveryReceipt,
    DeliveryToken,
    Explanation,
    Projection,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.delivery import DeliveryConflict, DeliveryReceiptResult
from creditshield.domain.canonical_json import canonical_sha256


class SQLAlchemyDeliveryWorkflowGateway:
    """Owns receipt authentication, current-policy checks and atomic database writes."""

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

    async def accept_delivery_receipt(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> DeliveryReceiptResult:
        """Accept only a bank-confirmed display for a previously issued opaque token.

        The active policy currently contains no approved metering rule. The receipt is
        therefore persisted as a delivery fact, while usage and commercial outbox rows
        are deliberately not created.
        """

        if not idempotency_key:
            raise ValueError("idempotency key is required")
        delivery_id = _required_string(payload, "delivery_id", maximum=160)
        requested_projection_id = _payload_uuid(payload, "projection_id")
        token = _required_string(payload, "delivery_token", maximum=4096)
        token_hash = hashlib.sha256(token.encode("utf-8")).digest()
        payload_hash = canonical_sha256(
            {
                key: ("sha256:" + token_hash.hex()) if key == "delivery_token" else value
                for key, value in payload.items()
            }
        )

        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="EXPLANATION",
                resource_id=explanation_id,
                permission="delivery:confirm",
            )
            await _require_current_policy(session)

            # Serialize attempts for one tenant/business delivery identity. This also
            # closes the race where two different idempotency keys arrive together.
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                {"scope": f"{identity.organization_id}:{delivery_id}"},
            )
            explanation, decision, revision, projection = await _load_current_projection(
                session, explanation_id, requested_projection_id
            )
            context = await session.scalar(
                select(DecisionContext).where(DecisionContext.id == revision.context_id)
            )
            if context is None:
                raise DeliveryConflict("the explanation's trusted context is unavailable")
            existing = await session.scalar(
                select(DeliveryReceipt).where(
                    DeliveryReceipt.organization_id == identity.organization_id,
                    DeliveryReceipt.delivery_id == delivery_id,
                )
            )
            receipt_id = existing.id if existing is not None else uuid4()
            subject_id = cast(
                UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
            )
            try:
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createDeliveryReceipt",
                    target_key=str(explanation_id),
                    idempotency_key=idempotency_key,
                    payload=_delivery_business_body(payload),
                    resource_type="delivery_receipt",
                    resource_id=receipt_id,
                    response_status=201,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    context_ref=(str(context.id), context.context_version),
                    profile_version=context.profile_version,
                )
            except IdempotencyConflict as exc:
                raise IdempotencyMismatch from exc

            if reservation.replayed:
                replayed = await session.scalar(
                    select(DeliveryReceipt).where(DeliveryReceipt.id == reservation.resource_id)
                )
                if replayed is None or replayed.payload_hash != payload_hash:
                    raise DeliveryConflict("the previous receipt is unavailable or changed")
                return _receipt_result(replayed, duplicate=True)

            if existing is not None:
                if existing.payload_hash != payload_hash:
                    raise DeliveryConflict("delivery_id was already used with different content")
                return _receipt_result(existing, duplicate=True)

            now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
            if (
                explanation.status not in {"COMPLETED", "LIMITED"}
                or explanation.result_version < 1
                or projection.result_version != explanation.result_version
                or projection.mode is None
                or not isinstance(projection.projection, dict)
                or canonical_sha256(projection.projection) != projection.projection_hash
                or projection.projection.get("mode") != projection.mode
                or not _has_typed_assertion(projection.projection)
            ):
                raise DeliveryConflict("the current explanation has no eligible typed projection")

            delivery = await session.scalar(
                select(DeliveryToken).where(
                    DeliveryToken.organization_id == identity.organization_id,
                    DeliveryToken.subject_id == subject_id,
                    DeliveryToken.explanation_id == explanation.id,
                    DeliveryToken.decision_id == decision.id,
                    DeliveryToken.revision_id == revision.id,
                    DeliveryToken.projection_id == projection.id,
                    DeliveryToken.token_hash == token_hash,
                )
            )
            if delivery is None:
                raise DeliveryConflict("the delivery token was not issued for this projection")
            if delivery.revoked_at is not None:
                raise DeliveryConflict("the issued delivery token has been revoked")
            if delivery_id != _delivery_id_from_token_id(delivery.id):
                raise DeliveryConflict("delivery_id is not bound to the issued delivery token")
            if projection.rule_version != delivery.rule_version:
                raise DeliveryConflict("the token rule version does not match the projection")

            issued_at = _payload_datetime(payload, "issued_at")
            expires_at = _payload_datetime(payload, "expires_at")
            displayed_at = _payload_datetime(payload, "displayed_at")
            if (
                _required_string(payload, "event", maximum=32) != "CLIENT_DISPLAYED"
                or _required_string(payload, "revision_id", maximum=64) != str(revision.id)
                or _required_string(payload, "projection_id", maximum=64) != str(projection.id)
                or _required_string(payload, "rule_version", maximum=100) != delivery.rule_version
                or _payload_positive_int(payload, "result_version") != projection.result_version
                or issued_at != _aware(delivery.issued_at)
                or expires_at != _aware(delivery.expires_at)
            ):
                raise DeliveryConflict("receipt fields do not match the issued delivery")
            if now >= delivery.expires_at:
                raise DeliveryConflict("the first receipt arrived after the delivery token expired")
            if displayed_at < delivery.issued_at or displayed_at > now:
                raise DeliveryConflict("displayed_at is outside the verifiable delivery window")

            receipt = DeliveryReceipt(
                id=receipt_id,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                decision_id=decision.id,
                explanation_id=explanation.id,
                delivery_id=delivery_id,
                projection_id=projection.id,
                rule_version=delivery.rule_version,
                displayed_at=displayed_at,
                received_at=now,
                payload_hash=payload_hash,
            )
            session.add(receipt)
            await session.flush()
            await append_audit_event(
                session,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                actor_type="SERVICE",
                actor_id=str(identity.credential_id),
                action="DELIVERY_RECEIPT_ACCEPTED",
                resource_type="delivery_receipt",
                resource_id=str(receipt.id),
                resource_version="1",
                check_result="ALLOWED",
                metadata_safe={"operation": "CLIENT_DISPLAYED"},
            )
            return _receipt_result(receipt, duplicate=False)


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


async def _load_current_projection(
    session: Any, explanation_id: UUID, projection_id: UUID
) -> tuple[Explanation, Decision, DecisionRevision, Projection]:
    explanation = await session.scalar(
        select(Explanation).where(Explanation.id == explanation_id).with_for_update()
    )
    if explanation is None:
        raise PermissionError("explanation is unavailable")
    decision = await session.scalar(
        select(Decision).where(Decision.id == explanation.decision_id).with_for_update()
    )
    revision = await session.scalar(
        select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
    )
    projection = await session.scalar(
        select(Projection).where(
            Projection.id == projection_id,
            Projection.explanation_id == explanation.id,
            Projection.result_version == explanation.result_version,
        )
    )
    if (
        decision is None
        or revision is None
        or projection is None
        or not explanation.current
        or decision.current_revision_id != revision.id
        or decision.current_version != revision.revision_version
    ):
        raise DeliveryConflict("the explanation or its projection is no longer current")
    return explanation, decision, revision, projection


def _has_typed_assertion(projection: object) -> bool:
    if not isinstance(projection, dict):
        return False
    if projection.get("mode") not in {"FACTS_ONLY", "INDEPENDENT", "VERIFIED"}:
        return False
    if projection.get("status") not in {"COMPLETED", "LIMITED"}:
        return False
    required_keys = {
        "facts": {"field", "value", "title", "explanation"},
        "official_reasons": {"code", "title", "explanation"},
        "risk_factors": {"code", "direction", "title", "explanation", "fact_refs"},
    }
    for field, keys in required_keys.items():
        values = projection.get(field)
        if isinstance(values, list) and any(
            isinstance(item, dict) and keys.issubset(item) for item in values
        ):
            return True
    return False


def _delivery_id_from_token_id(token_id: UUID) -> str:
    """Use the persisted delivery-token identity as its unforgeable stable envelope ID."""

    return f"dl_{token_id.hex}"


def _delivery_business_body(payload: dict[str, object]) -> dict[str, object]:
    """Keep the bearer delivery token outside the stable business fingerprint."""

    return {key: value for key, value in payload.items() if key != "delivery_token"}


def _required_string(payload: dict[str, object], key: str, *, maximum: int) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"{key} is invalid")
    return value


def _payload_positive_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if type(value) is not int or value < 1:
        raise ValueError(f"{key} is invalid")
    return value


def _payload_uuid(payload: dict[str, object], key: str) -> UUID:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} is invalid")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValueError(f"{key} is invalid") from exc


def _payload_datetime(payload: dict[str, object], key: str) -> datetime:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} is invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{key} is invalid") from exc
    return _aware(parsed)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("delivery timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _receipt_result(receipt: DeliveryReceipt, *, duplicate: bool) -> DeliveryReceiptResult:
    return DeliveryReceiptResult(
        receipt_id=receipt.id,
        delivery_id=receipt.delivery_id,
        accepted_at=_aware(receipt.received_at),
        duplicate=duplicate,
        metering_status="DISABLED",
        usage_operation_id=None,
    )
