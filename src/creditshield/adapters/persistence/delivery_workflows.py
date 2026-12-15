"""PostgreSQL receipt validation and idempotent CLIENT_DISPLAYED persistence."""

from __future__ import annotations

import hashlib
import secrets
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
from creditshield.adapters.persistence.client_projection import build_client_projection
from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.idempotency import (
    IdempotencyConflict,
    idempotency_key_hash,
    reserve_idempotency,
)
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    DeliveryReceipt,
    DeliveryToken,
    Explanation,
    IdempotencyRecord,
    Projection,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.delivery import (
    DeliveryConflict,
    DeliveryReceiptResult,
    IssuedDeliveryEnvelope,
)
from creditshield.core.explanations import DisclosurePolicy
from creditshield.domain.canonical_json import canonical_sha256

DELIVERY_TOKEN_TTL = timedelta(minutes=15)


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

    async def issue_delivery_envelope(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        decision_id: UUID,
        revision_id: UUID,
        revision_version: int,
        result_version: int,
        projection_id: UUID,
    ) -> IssuedDeliveryEnvelope | None:
        """Persist a token for the exact current projection, returning its raw value once.

        The active receipt permission and disclosure policy are checked in this
        transaction. Only the SHA-256 digest is persisted; the bearer value exists
        only in this return value and the HTTP response that carries it.
        """

        async with self._transaction(service_token) as session:
            identity = _identity(session)
            try:
                await bind_client_resource(
                    session,
                    identity=identity,
                    service_token=service_token,
                    resource_type="EXPLANATION",
                    resource_id=explanation_id,
                    permission="delivery:confirm",
                )
            except PermissionError:
                # GET remains useful to integrations that can read explanations
                # but have not been granted delivery confirmation.
                return None

            current_policy = await _current_policy(session)

            try:
                explanation, decision, revision, projection = await _load_current_projection(
                    session, explanation_id, projection_id
                )
            except (DeliveryConflict, PermissionError):
                # The explanation GET may race a new revision or a policy-side
                # invalidation. The read remains valid; simply omit its envelope.
                return None
            subject_id = cast(
                UUID | None, await session.scalar(text("SELECT creditshield.current_subject_id()"))
            )
            if (
                subject_id is None
                or explanation.decision_id != decision_id
                or explanation.revision_id != revision_id
                or revision.revision_version != revision_version
                or explanation.result_version != result_version
                or projection.result_version != result_version
                or decision.integration_id != identity.integration_id
                or explanation.status not in {"COMPLETED", "LIMITED"}
                or result_version < 1
                or projection.mode is None
                or not projection.rule_version
                or len(projection.rule_version) > 96
                or not isinstance(projection.projection, dict)
                or canonical_sha256(projection.projection) != projection.projection_hash
                or not _has_typed_assertion(projection.projection)
            ):
                return None

            trusted_snapshot = revision.trusted_snapshot
            profile_version = (
                trusted_snapshot.get("profile_version")
                if isinstance(trusted_snapshot, Mapping)
                else None
            )
            if not isinstance(profile_version, str) or not profile_version:
                return None
            try:
                client_projection = build_client_projection(
                    projection.projection,
                    expected_decision_id=str(decision.id),
                    expected_revision_id=str(revision.id),
                    expected_revision_version=revision.revision_version,
                    expected_profile_version=profile_version,
                    expected_snapshot_hash=revision.data_hash,
                    current_policy=current_policy,
                )
            except (TypeError, ValueError, KeyError, RuntimeError):
                return None
            if (
                client_projection.mode is None
                or client_projection.status.value not in {"COMPLETED", "LIMITED"}
                or not _has_client_projection_assertion(client_projection)
            ):
                return None

            issued_at = _aware(
                cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
            )
            expires_at = issued_at + DELIVERY_TOKEN_TTL
            token_id = uuid4()
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("ascii")).digest()
            delivery = DeliveryToken(
                id=token_id,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                explanation_id=explanation.id,
                decision_id=decision.id,
                revision_id=revision.id,
                projection_id=projection.id,
                token_hash=token_hash,
                rule_version=projection.rule_version,
                issued_at=issued_at,
                expires_at=expires_at,
            )
            session.add(delivery)
            await session.flush()
            await append_audit_event(
                session,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                actor_type="SERVICE",
                actor_id=str(identity.credential_id),
                action="DELIVERY_ENVELOPE_ISSUED",
                resource_type="delivery_token",
                resource_id=str(token_id),
                resource_version=projection.rule_version,
                check_result="ALLOWED",
                metadata_safe={"operation": "CLIENT_DISPLAY"},
            )
            return IssuedDeliveryEnvelope(
                delivery_id=_delivery_id_from_token_id(token_id),
                delivery_token=raw_token,
                revision_id=str(revision.id),
                result_version=projection.result_version,
                projection_id=str(projection.id),
                rule_version=projection.rule_version,
                issued_at=issued_at,
                expires_at=expires_at,
            )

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

            # Serialize attempts for one tenant/business delivery identity. This also
            # closes the race where two different idempotency keys arrive together.
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                {"scope": f"{identity.organization_id}:{delivery_id}"},
            )
            # Resolve the original revision context for the request fingerprint, but
            # defer current-result preconditions until after transport-key handling.
            # This is only an idempotency-context hint. Do not lock Explanation here:
            # revision writers lock Decision first and then update Explanation. New
            # receipts acquire the same Decision -> Explanation order below, while
            # exact replays can return without taking either revision lock.
            explanation_hint = await session.scalar(
                select(Explanation).where(Explanation.id == explanation_id)
            )
            if explanation_hint is None:
                raise PermissionError("explanation is unavailable")
            revision_hint = await session.scalar(
                select(DecisionRevision).where(DecisionRevision.id == explanation_hint.revision_id)
            )
            if revision_hint is None:
                raise DeliveryConflict("the explanation's trusted revision is unavailable")
            context = await session.scalar(
                select(DecisionContext).where(DecisionContext.id == revision_hint.context_id)
            )
            if context is None:
                raise DeliveryConflict("the explanation's trusted context is unavailable")
            subject_id = cast(
                UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
            )
            provisional_receipt_id = uuid4()
            try:
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="createDeliveryReceipt",
                    target_key=str(explanation_id),
                    idempotency_key=idempotency_key,
                    payload=_delivery_idempotency_body(payload, token_hash=token_hash),
                    resource_type="delivery_receipt",
                    resource_id=provisional_receipt_id,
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
                if (
                    replayed is None
                    or replayed.organization_id != identity.organization_id
                    or replayed.subject_id != subject_id
                    or replayed.explanation_id != explanation_id
                    or replayed.delivery_id != delivery_id
                    or replayed.payload_hash != payload_hash
                ):
                    raise DeliveryConflict("the previous receipt is unavailable or changed")
                await _require_unrevoked_receipt_token(
                    session, receipt=replayed, token_hash=token_hash
                )
                return _receipt_result(replayed, duplicate=True)

            existing = await session.scalar(
                select(DeliveryReceipt).where(
                    DeliveryReceipt.organization_id == identity.organization_id,
                    DeliveryReceipt.delivery_id == delivery_id,
                )
            )
            if existing is not None:
                if (
                    existing.subject_id != subject_id
                    or existing.explanation_id != explanation_id
                    or existing.payload_hash != payload_hash
                ):
                    raise DeliveryConflict("delivery_id was already used with different content")
                await _require_unrevoked_receipt_token(
                    session, receipt=existing, token_hash=token_hash
                )
                idempotency_record = await session.scalar(
                    select(IdempotencyRecord)
                    .where(
                        IdempotencyRecord.organization_id == identity.organization_id,
                        IdempotencyRecord.integration_id == identity.integration_id,
                        IdempotencyRecord.operation_id == "createDeliveryReceipt",
                        IdempotencyRecord.target_key == str(explanation_id),
                        IdempotencyRecord.key_hash
                        == idempotency_key_hash(idempotency_key, self._idempotency_pepper),
                    )
                    .with_for_update()
                )
                if idempotency_record is None:
                    raise RuntimeError("delivery idempotency reservation disappeared")
                idempotency_record.resource_id = existing.id
                idempotency_record.response_status = 200
                await session.flush()
                return _receipt_result(existing, duplicate=True)

            receipt_id = provisional_receipt_id
            current_policy = await _current_policy(session)
            explanation, decision, revision, projection = await _load_current_projection(
                session, explanation_id, requested_projection_id
            )
            if revision.id != revision_hint.id or context.id != revision.context_id:
                raise DeliveryConflict("the explanation revision changed during receipt handling")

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
                or expires_at != issued_at + DELIVERY_TOKEN_TTL
            ):
                raise DeliveryConflict("receipt fields do not match the issued delivery")

            now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
            if (
                explanation.status not in {"COMPLETED", "LIMITED"}
                or explanation.result_version < 1
                or projection.result_version != explanation.result_version
                or projection.mode is None
                or not isinstance(projection.projection, dict)
                or not isinstance(projection.projection.get("snapshot"), dict)
                or canonical_sha256(projection.projection) != projection.projection_hash
                or not _has_typed_assertion(projection.projection)
                or decision.integration_id != identity.integration_id
            ):
                raise DeliveryConflict("the current explanation has no eligible typed projection")

            trusted_snapshot = revision.trusted_snapshot
            profile_version = (
                trusted_snapshot.get("profile_version")
                if isinstance(trusted_snapshot, Mapping)
                else None
            )
            if not isinstance(profile_version, str) or not profile_version:
                raise DeliveryConflict("the current disclosure profile is unavailable")
            try:
                visible_projection = build_client_projection(
                    projection.projection,
                    expected_decision_id=str(decision.id),
                    expected_revision_id=str(revision.id),
                    expected_revision_version=revision.revision_version,
                    expected_profile_version=profile_version,
                    expected_snapshot_hash=revision.data_hash,
                    current_policy=current_policy,
                )
            except (TypeError, ValueError, KeyError, RuntimeError) as exc:
                raise DeliveryConflict("the current typed disclosure is unavailable") from exc
            if visible_projection.mode is None or not _has_client_projection_assertion(
                visible_projection
            ):
                raise DeliveryConflict("the current policy no longer permits display assertions")

            if _delivery_expired(now, delivery.expires_at):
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


async def _current_policy(session: Any) -> DisclosurePolicy:
    row = await current_disclosure_policy(session)
    try:
        return disclosure_policy_from_json(dict(row["policy_json"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("the active disclosure policy is invalid") from exc


async def _load_current_projection(
    session: Any, explanation_id: UUID, projection_id: UUID
) -> tuple[Explanation, Decision, DecisionRevision, Projection]:
    # Read the relationship without a lock, then take row locks in the same order as
    # append_decision_revision: Decision before Explanation. Locking Explanation first
    # here can deadlock with a revision transaction that holds Decision while updating
    # the current Explanation row.
    explanation_hint = await session.scalar(
        select(Explanation).where(Explanation.id == explanation_id)
    )
    if explanation_hint is None:
        raise PermissionError("explanation is unavailable")
    decision = await session.scalar(
        select(Decision).where(Decision.id == explanation_hint.decision_id).with_for_update()
    )
    if decision is None:
        raise DeliveryConflict("the explanation's decision is unavailable")
    explanation = await session.scalar(
        select(Explanation).where(Explanation.id == explanation_id).with_for_update()
    )
    if explanation is None:
        raise PermissionError("explanation is unavailable")
    if explanation.decision_id != decision.id:
        raise DeliveryConflict("the explanation changed while its revision was being locked")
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
    # Current persisted Core envelopes place typed assertions under snapshot;
    # the flat shape remains supported for the existing receipt contract fixtures.
    snapshot = projection.get("snapshot")
    values = snapshot if isinstance(snapshot, dict) else projection
    if isinstance(snapshot, dict):
        mode = projection.get("mode") or snapshot.get("mode") or "typed"
        status = projection.get("status") or snapshot.get("status") or "typed"
    else:
        mode = projection.get("mode")
        status = projection.get("status")
    if mode not in {"FACTS_ONLY", "INDEPENDENT", "VERIFIED", "typed"}:
        return False
    if status not in {"COMPLETED", "LIMITED", "typed"}:
        return False
    required_keys = {
        "facts": {"field", "value", "title", "explanation"},
        "official_reasons": {"code", "title", "explanation"},
        "risk_factors": {"code", "direction", "title", "explanation", "fact_refs"},
    }
    for field, keys in required_keys.items():
        assertions = values.get(field)
        if not isinstance(assertions, list):
            continue
        if any(
            isinstance(item, dict)
            and (
                _typed_assertion_is_complete(field, item)
                if isinstance(snapshot, dict)
                else keys.issubset(item)
            )
            for item in assertions
        ):
            return True
    return False


def _typed_assertion_is_complete(field: str, item: dict[str, object]) -> bool:
    """Recognize the typed-projection codec shape, including evidence references."""

    expected_type, keys = {
        "facts": (
            "fact",
            {"assertion_id", "field", "value", "title", "explanation", "evidence_refs"},
        ),
        "official_reasons": (
            "official_reason",
            {"assertion_id", "code", "title", "explanation", "evidence_refs"},
        ),
        "risk_factors": (
            "risk_factor",
            {
                "assertion_id",
                "code",
                "direction",
                "title",
                "explanation",
                "fact_refs",
                "evidence_refs",
            },
        ),
    }[field]
    refs = item.get("evidence_refs")
    return (
        item.get("type") == expected_type
        and keys.issubset(item)
        and isinstance(refs, list)
        and bool(refs)
        and all(isinstance(reference, str) and reference for reference in refs)
    )


def _has_client_projection_assertion(projection: Any) -> bool:
    return bool(projection.facts or projection.official_reasons or projection.risk_factors)


def _delivery_id_from_token_id(token_id: UUID) -> str:
    """Use the persisted delivery-token identity as its unforgeable stable envelope ID."""

    return f"dl_{token_id.hex}"


async def _require_unrevoked_receipt_token(
    session: Any, *, receipt: DeliveryReceipt, token_hash: bytes
) -> DeliveryToken:
    """Replays ignore TTL/current-result changes, but never override explicit revocation."""

    token_id = _token_uuid_from_delivery_id(receipt.delivery_id)
    delivery = cast(
        DeliveryToken | None,
        await session.scalar(
            select(DeliveryToken).where(
                DeliveryToken.id == token_id,
                DeliveryToken.organization_id == receipt.organization_id,
                DeliveryToken.subject_id == receipt.subject_id,
                DeliveryToken.explanation_id == receipt.explanation_id,
                DeliveryToken.decision_id == receipt.decision_id,
                DeliveryToken.projection_id == receipt.projection_id,
                DeliveryToken.rule_version == receipt.rule_version,
                DeliveryToken.token_hash == token_hash,
            )
        ),
    )
    if delivery is None or delivery.revoked_at is not None:
        raise DeliveryConflict("the accepted receipt's delivery token is unavailable or revoked")
    return delivery


def _token_uuid_from_delivery_id(delivery_id: str) -> UUID:
    if not delivery_id.startswith("dl_") or len(delivery_id) != 35:
        raise DeliveryConflict("delivery_id does not identify a persisted delivery token")
    try:
        token_id = UUID(hex=delivery_id[3:])
    except ValueError as exc:
        raise DeliveryConflict("delivery_id does not identify a persisted delivery token") from exc
    if _delivery_id_from_token_id(token_id) != delivery_id:
        raise DeliveryConflict("delivery_id is not in its canonical form")
    return token_id


def _delivery_business_body(payload: dict[str, object]) -> dict[str, object]:
    """Keep the bearer delivery token outside the stable business fingerprint."""

    return {key: value for key, value in payload.items() if key != "delivery_token"}


def _delivery_idempotency_body(
    payload: dict[str, object], *, token_hash: bytes
) -> dict[str, object]:
    """Bind transport-key fingerprints to the token without storing its bearer value."""

    return {
        **_delivery_business_body(payload),
        "delivery_token_sha256": token_hash.hex(),
    }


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


def _delivery_expired(received_at: datetime, expires_at: datetime) -> bool:
    """The first receipt expires at the inclusive UTC expiry boundary."""

    return _aware(received_at) >= _aware(expires_at)


def _receipt_result(receipt: DeliveryReceipt, *, duplicate: bool) -> DeliveryReceiptResult:
    return DeliveryReceiptResult(
        receipt_id=receipt.id,
        delivery_id=receipt.delivery_id,
        accepted_at=_aware(receipt.received_at),
        duplicate=duplicate,
        metering_status="DISABLED",
        usage_operation_id=None,
    )
