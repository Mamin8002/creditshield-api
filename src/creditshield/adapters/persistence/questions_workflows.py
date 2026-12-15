"""PostgreSQL question capture with tenant binding and dialog-version concurrency."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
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
    Conversation,
    ConversationMessage,
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.questions import (
    QuestionResult,
    QuestionSessionUnavailable,
    QuestionVersionConflict,
)


class SQLAlchemyQuestionWorkflowGateway:
    """Persist user questions while keeping unsupported answer generation unavailable."""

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

    async def ask_question(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> QuestionResult:
        if not idempotency_key:
            raise ValueError("idempotency key is required")
        if payload.get("dialog_id") is None:
            raise QuestionSessionUnavailable(
                "a dialog cannot be created until its retention and expiry policy is approved"
            )
        dialog_id = _required_uuid(payload, "dialog_id")
        expected_version = _positive_int(payload, "expected_dialog_version")
        content, intent = _question_content(payload)

        try:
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
                await _require_current_policy(session)
                explanation, decision, revision, context = await _load_current_explanation(
                    session, explanation_id
                )
                await bind_client_resource(
                    session,
                    identity=identity,
                    service_token=service_token,
                    resource_type="CONVERSATION",
                    resource_id=dialog_id,
                    permission="dialogs:write",
                )
                dialog = await session.scalar(
                    select(Conversation).where(Conversation.id == dialog_id).with_for_update()
                )
                now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
                if (
                    dialog is None
                    or dialog.status != "ACTIVE"
                    or dialog.expires_at <= now
                    or dialog.explanation_id != explanation.id
                    or dialog.decision_id != decision.id
                    or dialog.revision_id != revision.id
                ):
                    raise PermissionError("active dialog is unavailable for this explanation")

                message_id = uuid4()
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=cast(
                        UUID, await session.scalar(text("SELECT creditshield.current_subject_id()"))
                    ),
                    operation_id="askExplanationQuestion",
                    target_key=str(explanation_id),
                    idempotency_key=idempotency_key,
                    payload=_question_business_body(payload),
                    resource_type="conversation_message",
                    resource_id=message_id,
                    response_status=200,
                    expires_at=now + timedelta(hours=24),
                    pepper=self._idempotency_pepper,
                    fingerprint_target=str(explanation_id),
                    context_ref=(str(context.id), context.context_version),
                    profile_version=context.profile_version,
                    expected_dialog_version=expected_version,
                    semantic_params=None,
                )
                if reservation.replayed:
                    message = await session.scalar(
                        select(ConversationMessage).where(
                            ConversationMessage.id == reservation.resource_id,
                            ConversationMessage.conversation_id == dialog.id,
                        )
                    )
                    if message is None:
                        raise RuntimeError("the previous question result is unavailable")
                    return _question_result(message, dialog, decision, revision)

                if dialog.version != expected_version:
                    raise QuestionVersionConflict("the dialog version changed")
                if dialog.version < 1:
                    raise RuntimeError("the dialog has no established initial version")

                next_version = dialog.version + 1
                dialog.version = next_version
                message = ConversationMessage(
                    id=message_id,
                    organization_id=identity.organization_id,
                    subject_id=dialog.subject_id,
                    conversation_id=dialog.id,
                    sequence=next_version,
                    role="USER",
                    content=content,
                    intent=intent,
                )
                session.add(message)
                await session.flush()
                await append_audit_event(
                    session,
                    organization_id=identity.organization_id,
                    subject_id=dialog.subject_id,
                    actor_type="SERVICE",
                    actor_id=str(identity.credential_id),
                    action="QUESTION_RECORDED",
                    resource_type="conversation_message",
                    resource_id=str(message.id),
                    resource_version=str(next_version),
                    check_result="ALLOWED",
                    metadata_safe={"operation": "QUESTION_RECORDED"},
                )
                return _question_result(message, dialog, decision, revision)
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc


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


async def _load_current_explanation(
    session: Any, explanation_id: UUID
) -> tuple[Explanation, Decision, DecisionRevision, DecisionContext]:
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
    context = (
        await session.scalar(
            select(DecisionContext).where(DecisionContext.id == revision.context_id)
        )
        if revision is not None
        else None
    )
    if (
        decision is None
        or revision is None
        or context is None
        or not explanation.current
        or decision.current_revision_id != revision.id
        or decision.current_version != revision.revision_version
    ):
        raise QuestionVersionConflict("the explanation revision is no longer current")
    return explanation, decision, revision, context


def _question_content(payload: dict[str, object]) -> tuple[str, str]:
    message = payload.get("message")
    if isinstance(message, str):
        return message, "FREE_TEXT"
    intent = payload.get("intent")
    parameters = payload.get("parameters", {})
    if not isinstance(intent, str) or not isinstance(parameters, dict):
        raise ValueError("question intent is invalid")
    content = json.dumps(
        {"intent": intent, "parameters": parameters},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return content, intent


def _required_uuid(payload: dict[str, object], key: str) -> UUID:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} is required")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValueError(f"{key} is invalid") from exc


def _positive_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if type(value) is not int or value < 1:
        raise ValueError(f"{key} is required")
    return value


def _question_business_body(payload: dict[str, object]) -> dict[str, object]:
    """Keep dialog version in its dedicated fingerprint slot; retain dialog_id in body."""

    return {key: value for key, value in payload.items() if key != "expected_dialog_version"}


def _question_result(
    message: ConversationMessage,
    dialog: Conversation,
    decision: Decision,
    revision: DecisionRevision,
) -> QuestionResult:
    # No answer engine is currently connected to the typed evidence and policy path.
    # Persist the question, but disclose no generated text or suggested topics.
    return QuestionResult(
        dialog_id=dialog.id,
        message_id=message.id,
        dialog_version=message.sequence,
        decision_id=decision.id,
        revision_id=revision.id,
        created_at=message.created_at,
        answer_status="UNAVAILABLE",
        intent_source="template",
        answer=None,
        available_topics=(),
    )
