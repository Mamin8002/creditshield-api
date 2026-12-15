"""SQLAlchemy gateways for dialog and review resources."""

from __future__ import annotations

import json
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
from creditshield.adapters.persistence.idempotency import reserve_idempotency
from creditshield.adapters.persistence.models import (
    Conversation,
    ConversationMessage,
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    Review,
    ReviewEvent,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.questions_workflows import (
    _current_client_projection,
    _stored_question_intent,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, RevisionConflictError
from creditshield.application.resource_ports import (
    DialogMessageRecord,
    DialogRecord,
    ReceiptAccepted,
    ReviewCreated,
    ReviewRecord,
)
from creditshield.application.resources import DialogExpired, ResourceConflict
from creditshield.core.questions import render_question
from creditshield.domain.canonical_json import canonical_sha256


class SQLAlchemyClientResourceGateway:
    """Owns tenant transactions, resource binding, policy checks and persistence."""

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

    async def get_dialog(self, *, service_token: str, dialog_id: UUID) -> DialogRecord:
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="CONVERSATION",
                resource_id=dialog_id,
                permission="dialogs:read",
            )
            current_policy = await _current_policy(session)
            dialog = await session.scalar(select(Conversation).where(Conversation.id == dialog_id))
            if dialog is None:
                raise PermissionError("dialog is unavailable")
            now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
            if dialog.expires_at <= now:
                raise DialogExpired("dialog expired")
            if dialog.status != "ACTIVE":
                raise ResourceConflict("dialog is not active")
            revision = await session.scalar(
                select(DecisionRevision).where(DecisionRevision.id == dialog.revision_id)
            )
            explanation = await session.scalar(
                select(Explanation).where(Explanation.id == dialog.explanation_id)
            )
            if revision is None or explanation is None:
                raise PermissionError("dialog revision is unavailable")
            current_revision = await session.scalar(
                select(DecisionRevision)
                .where(DecisionRevision.decision_id == dialog.decision_id)
                .order_by(DecisionRevision.revision_version.desc())
                .limit(1)
            )
            if dialog.version < 1:
                raise RuntimeError("dialog version is inconsistent")
            rows = (
                await session.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == dialog.id)
                    .order_by(ConversationMessage.sequence)
                )
            ).all()
            current_projection = await _current_client_projection(
                session,
                explanation=explanation,
                revision=revision,
                policy=current_policy,
            )
            messages = _project_dialog_messages(rows, current_projection)
            return DialogRecord(
                id=dialog.id,
                explanation_id=dialog.explanation_id,
                decision_id=dialog.decision_id,
                revision_id=dialog.revision_id,
                revision_version=revision.revision_version,
                historical=current_revision is None or dialog.revision_id != current_revision.id,
                version=dialog.version,
                messages=messages,
            )

    async def create_review(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> ReviewCreated:
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="EXPLANATION",
                resource_id=explanation_id,
                permission="reviews:create",
            )
            await _current_policy(session)
            explanation_hint = await session.scalar(
                select(Explanation).where(Explanation.id == explanation_id)
            )
            if explanation_hint is None:
                raise PermissionError("explanation is unavailable")
            # Match revision writers' lock order (Decision before Explanation). The
            # revision check and review creation must remain in this transaction so a
            # concurrent revision cannot supersede the explanation between the check
            # and the review/outbox writes.
            decision = await session.scalar(
                select(Decision)
                .where(Decision.id == explanation_hint.decision_id)
                .with_for_update()
            )
            if decision is None:
                raise PermissionError("review decision is unavailable")
            explanation = await session.scalar(
                select(Explanation).where(Explanation.id == explanation_id).with_for_update()
            )
            if explanation is None or explanation.decision_id != decision.id:
                raise PermissionError("explanation is unavailable")
            revision = await session.scalar(
                select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
            )
            if revision is None:
                raise PermissionError("explanation revision is unavailable")
            context = await session.scalar(
                select(DecisionContext).where(DecisionContext.id == revision.context_id)
            )
            if context is None:
                raise PermissionError("review decision context is unavailable")
            current_revision = await session.scalar(
                select(DecisionRevision)
                .where(DecisionRevision.decision_id == explanation.decision_id)
                .order_by(DecisionRevision.revision_version.desc())
                .limit(1)
            )
            if (
                not explanation.current
                or decision.current_revision_id != revision.id
                or decision.current_version != revision.revision_version
                or current_revision is None
                or current_revision.id != revision.id
            ):
                raise ResourceConflict("review explanation revision is superseded")
            subject_id = cast(
                UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
            )
            review_id = uuid4()
            now = datetime.now(UTC)
            reservation = await reserve_idempotency(
                session,
                organization_id=identity.organization_id,
                integration_id=identity.integration_id,
                subject_id=subject_id,
                operation_id="createReview",
                target_key=str(explanation_id),
                idempotency_key=idempotency_key,
                payload=payload,
                resource_type="review",
                resource_id=review_id,
                response_status=201,
                expires_at=now + timedelta(hours=24),
                pepper=self._idempotency_pepper,
                context_ref=(str(context.id), context.context_version),
                profile_version=context.profile_version,
            )
            if reservation.replayed:
                review = await session.scalar(
                    select(Review).where(Review.id == reservation.resource_id)
                )
                if review is None:
                    raise PermissionError("review is unavailable")
                return ReviewCreated(
                    review.id, explanation.decision_id, revision.id, review.created_at, True
                )

            review = Review(
                id=review_id,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                explanation_id=explanation.id,
                state="CREATED",
                state_version=1,
                frozen=False,
            )
            session.add(review)
            event_payload = {"state": "CREATED", "review_id": str(review_id)}
            session.add(
                ReviewEvent(
                    organization_id=identity.organization_id,
                    subject_id=subject_id,
                    review_id=review_id,
                    event_id=f"review-created:{review_id}",
                    payload_hash=canonical_sha256(event_payload),
                    expected_version=1,
                    resulting_state="CREATED",
                )
            )
            outbox_event_id = uuid4()
            outbox_result = await session.execute(
                text(
                    "INSERT INTO creditshield.outbox_events ("
                    "id, event_id, organization_id, integration_id, subject_id, "
                    "event_type, schema_version, payload, status, attempts, available_at"
                    ") VALUES ("
                    ":id, :event_id, :organization_id, :integration_id, :subject_id, "
                    "'review.created', 'creditshield.review-created.v1', "
                    "CAST(:payload AS jsonb), 'PENDING', 0, :available_at"
                    ") RETURNING id"
                ),
                {
                    "id": outbox_event_id,
                    "event_id": uuid4(),
                    "organization_id": identity.organization_id,
                    "integration_id": identity.integration_id,
                    "subject_id": subject_id,
                    "payload": json.dumps(
                        _review_outbox_payload(
                            review_id=review_id,
                            decision_id=explanation.decision_id,
                            revision_id=revision.id,
                        ),
                        separators=(",", ":"),
                    ),
                    "available_at": now,
                },
            )
            if outbox_result.scalar_one() != outbox_event_id:
                raise RuntimeError("review outbox event identity changed during insert")
            await session.flush()
            await append_audit_event(
                session,
                organization_id=identity.organization_id,
                subject_id=subject_id,
                actor_type="SERVICE",
                actor_id=str(identity.credential_id),
                action="REVIEW_CREATED",
                resource_type="review",
                resource_id=str(review_id),
                resource_version="1",
                check_result="ALLOWED",
                metadata_safe={"category": str(payload["category"]).lower()},
            )
            return ReviewCreated(review_id, explanation.decision_id, revision.id, now, False)

    async def get_review(self, *, service_token: str, review_id: UUID) -> ReviewRecord:
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="REVIEW",
                resource_id=review_id,
                permission="reviews:read",
            )
            await _current_policy(session)
            review = await session.scalar(select(Review).where(Review.id == review_id))
            if review is None:
                raise PermissionError("review is unavailable")
            explanation = await session.scalar(
                select(Explanation).where(Explanation.id == review.explanation_id)
            )
            if explanation is None:
                raise PermissionError("review explanation is unavailable")
            revision = await session.scalar(
                select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
            )
            if revision is None:
                raise PermissionError("review revision is unavailable")
            events = (
                await session.scalars(
                    select(ReviewEvent)
                    .where(ReviewEvent.review_id == review.id)
                    .order_by(ReviewEvent.expected_version, ReviewEvent.created_at)
                )
            ).all()
            history = tuple(
                (
                    event.resulting_state,
                    event.expected_version,
                    event.created_at,
                    "CREDITSHIELD"
                    if event.expected_version == 1 and event.resulting_state == "CREATED"
                    else "BANK",
                )
                for event in events
            )
            return ReviewRecord(
                review.id,
                explanation.decision_id,
                revision.id,
                review.state,
                review.state_version,
                review.created_at,
                events[-1].created_at if events else review.created_at,
                history,
            )

    async def accept_delivery_receipt(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> ReceiptAccepted:
        # The current GET path intentionally issues no delivery envelope while typed,
        # policy-filtered evidence is unavailable. A receipt without a persisted token
        # cannot truthfully confirm CLIENT_DISPLAYED.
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
            await _current_policy(session)
            await _require_current_explanation(session, explanation_id)
            raise ValueError("a current persisted delivery token is unavailable")

    async def question_unavailable(
        self, *, service_token: str, explanation_id: UUID, payload: dict[str, object]
    ) -> None:
        async with self._transaction(service_token) as session:
            identity = _identity(session)
            await bind_client_resource(
                session,
                identity=identity,
                service_token=service_token,
                resource_type="EXPLANATION",
                resource_id=explanation_id,
                permission="dialogs:write",
            )
            await _current_policy(session)
            await _require_current_explanation(session, explanation_id)
            raise RuntimeError("strict Qwen intent execution is unavailable")

    async def review_event_unavailable(
        self, *, service_token: str, review_id: UUID, payload: dict[str, object]
    ) -> None:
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
            await _current_policy(session)
            # State transitions require an approved bank callback authority and
            # transition matrix. The contract currently leaves both externally owned.
            raise RuntimeError("authoritative bank review transition contract is unavailable")


def _identity(session: Any) -> ServiceIdentity:
    identity = session.info.get("creditshield_service_identity")
    if not isinstance(identity, ServiceIdentity):
        raise PermissionError("authenticated service identity is required")
    return identity


def _review_outbox_payload(
    *, review_id: UUID, decision_id: UUID, revision_id: UUID
) -> dict[str, str]:
    """Return only stable identifiers and state for the review event."""

    return {
        "review_id": str(review_id),
        "decision_id": str(decision_id),
        "revision_id": str(revision_id),
        "state": "CREATED",
    }


def _project_dialog_messages(rows: Any, projection: Any) -> tuple[DialogMessageRecord, ...]:
    """Return user messages and re-rendered assistant answers under current permissions."""

    messages: list[DialogMessageRecord] = []
    previous_user: ConversationMessage | None = None
    for row in rows:
        if row.role == "USER":
            messages.append(
                DialogMessageRecord(row.id, "USER", _history_question_text(row), row.created_at)
            )
            previous_user = row
        elif (
            row.role == "ASSISTANT"
            and row.intent == "TEMPLATE_RESPONSE"
            and previous_user is not None
        ):
            content = _current_assistant_text(row.content, previous_user, projection)
            if content is not None:
                messages.append(DialogMessageRecord(row.id, "ASSISTANT", content, row.created_at))
            previous_user = None
    return tuple(messages)


def _history_question_text(message: ConversationMessage) -> str:
    intent, parameters = _stored_question_intent(message)
    if intent == "FREE_TEXT":
        return message.content
    if intent == "REASON":
        return "Почему банк принял такое решение?"
    if intent == "CALCULATION":
        return f"Объясните расчёт показателя {parameters.get('calculation_code')}."
    if intent == "ACTIONS":
        return "Какие действия доступны?"
    if intent == "DISPUTED_DATA":
        return f"Проверьте данные: {parameters.get('field')}."
    return "Вопрос по объяснению."


def _current_assistant_text(
    stored_content: str, user_message: ConversationMessage, projection: Any
) -> str | None:
    """Validate the immutable issued-answer record, then render with current evidence."""

    try:
        stored = json.loads(stored_content)
    except (TypeError, ValueError):
        return None
    expected_keys = {
        "schema",
        "template_version",
        "policy_version",
        "intent",
        "parameters",
        "answer_status",
        "answer",
        "available_topics",
    }
    if (
        not isinstance(stored, dict)
        or set(stored) != expected_keys
        or stored.get("schema") != "creditshield.dialog-answer.v1"
        or stored.get("template_version") != "creditshield.question-templates.v1"
        or not isinstance(stored.get("policy_version"), str)
        or stored.get("answer_status") not in {"ANSWERED", "TOPICS_SUGGESTED", "UNAVAILABLE"}
        or not isinstance(stored.get("available_topics"), list)
        or not all(isinstance(item, str) for item in stored["available_topics"])
        or stored.get("answer") is not None
        and not isinstance(stored.get("answer"), str)
        or stored.get("answer_status") == "ANSWERED"
        and (not stored.get("answer") or stored.get("available_topics"))
        or stored.get("answer_status") == "TOPICS_SUGGESTED"
        and (stored.get("answer") is not None or not stored.get("available_topics"))
        or stored.get("answer_status") == "UNAVAILABLE"
        and (stored.get("answer") is not None or stored.get("available_topics"))
    ):
        return None
    try:
        intent, parameters = _stored_question_intent(user_message)
    except RuntimeError:
        return None
    if stored.get("intent") != intent or stored.get("parameters") != parameters:
        return None
    answer = render_question(intent, parameters, projection)
    if answer.status == "ANSWERED":
        return answer.answer
    if answer.status == "TOPICS_SUGGESTED":
        labels = {
            "REASON": "причине отказа",
            "CALCULATION": "расчёту показателей",
            "ACTIONS": "доступным действиям",
            "DISPUTED_DATA": "данным анкеты",
        }
        topics = [labels[item] for item in answer.available_topics if item in labels]
        return "Могу помочь с вопросами о: " + ", ".join(topics) + "."
    return "Объяснение сейчас недоступно."


async def _current_policy(session: Any) -> Any:
    row = await current_disclosure_policy(session)
    if row is None:
        raise RuntimeError("no active disclosure policy is available")
    try:
        return disclosure_policy_from_json(dict(row["policy_json"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("the active disclosure policy is invalid") from exc


async def _require_current_explanation(session: Any, explanation_id: UUID) -> None:
    explanation = await session.scalar(select(Explanation).where(Explanation.id == explanation_id))
    if explanation is None:
        raise PermissionError("explanation is unavailable")
    revision = await session.scalar(
        select(DecisionRevision).where(DecisionRevision.id == explanation.revision_id)
    )
    decision = await session.scalar(select(Decision).where(Decision.id == explanation.decision_id))
    if (
        revision is None
        or decision is None
        or not explanation.current
        or decision.current_revision_id != revision.id
        or decision.current_version != revision.revision_version
    ):
        raise RevisionConflictError
