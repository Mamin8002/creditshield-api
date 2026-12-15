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
from creditshield.adapters.persistence.client_projection import (
    UntrustedProjectionMaterial,
    build_client_projection,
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
    Projection,
    disclosure_policy_from_json,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.questions import (
    QuestionDialogExpired,
    QuestionQuotaExceeded,
    QuestionResult,
    QuestionRevisionSuperseded,
    QuestionSessionUnavailable,
    QuestionVersionConflict,
)
from creditshield.core.questions import render_question
from creditshield.domain.canonical_json import canonical_sha256


class SQLAlchemyQuestionWorkflowGateway:
    """Persist dialog messages and render answers from current typed projections."""

    def __init__(
        self,
        database: SQLAlchemyDatabase,
        *,
        idempotency_pepper: str,
        dialog_ttl_seconds: int = 3600,
        dialog_max_messages: int = 20,
    ) -> None:
        if type(dialog_ttl_seconds) is not int or not 60 <= dialog_ttl_seconds <= 604800:
            raise ValueError("dialog TTL must be between 60 and 604800 seconds")
        if type(dialog_max_messages) is not int or not 1 <= dialog_max_messages <= 100:
            raise ValueError("dialog message limit must be between 1 and 100")
        self._database = database
        self._idempotency_pepper = idempotency_pepper
        self._dialog_ttl_seconds = dialog_ttl_seconds
        self._dialog_max_messages = dialog_max_messages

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
        dialog_id = _optional_uuid(payload, "dialog_id")
        expected_version = (
            _positive_int(payload, "expected_dialog_version") if dialog_id is not None else None
        )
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
                policy = await _require_current_policy(session)
                explanation, decision, revision, context = await _load_explanation_scope(
                    session, explanation_id
                )
                subject_id = cast(
                    UUID | None,
                    await session.scalar(text("SELECT creditshield.current_subject_id()")),
                )
                if subject_id is None:
                    raise PermissionError("question subject is unavailable")

                dialog: Conversation | None = None
                if dialog_id is not None:
                    await bind_client_resource(
                        session,
                        identity=identity,
                        service_token=service_token,
                        resource_type="CONVERSATION",
                        resource_id=dialog_id,
                        permission="dialogs:write",
                    )
                now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))

                message_id = uuid4()
                reservation = await reserve_idempotency(
                    session,
                    organization_id=identity.organization_id,
                    integration_id=identity.integration_id,
                    subject_id=subject_id,
                    operation_id="askExplanationQuestion",
                    target_key=str(explanation_id),
                    idempotency_key=idempotency_key,
                    payload=_question_business_body(payload),
                    resource_type="conversation_message",
                    resource_id=message_id,
                    response_status=201 if dialog_id is None else 200,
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
                        )
                    )
                    if message is None:
                        raise RuntimeError("the previous question result is unavailable")
                    if dialog is None:
                        replay_dialog_id = message.conversation_id
                        await bind_client_resource(
                            session,
                            identity=identity,
                            service_token=service_token,
                            resource_type="CONVERSATION",
                            resource_id=replay_dialog_id,
                            permission="dialogs:write",
                        )
                        dialog = await session.scalar(
                            select(Conversation)
                            .where(Conversation.id == replay_dialog_id)
                            .with_for_update()
                        )
                        now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
                    if dialog is None or message.conversation_id != dialog.id:
                        raise PermissionError("question result is unavailable")
                    _require_replay_dialog(
                        dialog,
                        now=now,
                        explanation=explanation,
                        decision=decision,
                        revision=revision,
                    )
                    current_projection = await _current_client_projection(
                        session,
                        explanation=explanation,
                        revision=revision,
                        policy=policy,
                    )
                    return _question_result(
                        message,
                        dialog,
                        decision,
                        revision,
                        projection=current_projection,
                        created_dialog=message.sequence == 1,
                    )

                explanation, decision, revision, context = await _lock_current_explanation(
                    session, explanation_id, decision.id
                )

                if dialog_id is not None:
                    dialog = await session.scalar(
                        select(Conversation).where(Conversation.id == dialog_id).with_for_update()
                    )
                    now = cast(datetime, await session.scalar(text("SELECT clock_timestamp()")))
                    _require_active_dialog(
                        dialog,
                        now=now,
                        explanation=explanation,
                        decision=decision,
                        revision=revision,
                    )

                if dialog is None:
                    dialog = Conversation(
                        id=uuid4(),
                        organization_id=identity.organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation.id,
                        decision_id=decision.id,
                        revision_id=revision.id,
                        version=0,
                        expires_at=now + timedelta(seconds=self._dialog_ttl_seconds),
                        status="ACTIVE",
                    )
                    session.add(dialog)
                    await session.flush()
                    created_dialog = True
                else:
                    created_dialog = False
                    if dialog.version != expected_version:
                        raise QuestionVersionConflict("the dialog version changed")
                    if dialog.version < 1:
                        raise RuntimeError("the dialog has no established initial version")
                    if dialog.version >= self._dialog_max_messages:
                        raise QuestionQuotaExceeded("the dialog message limit was reached")

                if dialog.version != (0 if created_dialog else expected_version):
                    raise QuestionVersionConflict("the dialog version changed")

                next_version = dialog.version + 1
                dialog.version = next_version
                message = ConversationMessage(
                    id=message_id,
                    organization_id=identity.organization_id,
                    subject_id=dialog.subject_id,
                    conversation_id=dialog.id,
                    sequence=next_version * 2 - 1,
                    role="USER",
                    content=content,
                    intent=intent,
                )
                session.add(message)
                await session.flush()
                if created_dialog:
                    await append_audit_event(
                        session,
                        organization_id=identity.organization_id,
                        subject_id=subject_id,
                        actor_type="SERVICE",
                        actor_id=str(identity.credential_id),
                        action="DIALOG_CREATED",
                        resource_type="conversation",
                        resource_id=str(dialog.id),
                        resource_version="1",
                        check_result="ALLOWED",
                        metadata_safe={"operation": "DIALOG_CREATED"},
                    )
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
                current_projection = await _current_client_projection(
                    session,
                    explanation=explanation,
                    revision=revision,
                    policy=policy,
                )
                question_parameters = _stored_question_intent(message)[1]
                answer = render_question(intent, question_parameters, current_projection)
                assistant_message = ConversationMessage(
                    id=uuid4(),
                    organization_id=identity.organization_id,
                    subject_id=dialog.subject_id,
                    conversation_id=dialog.id,
                    sequence=next_version * 2,
                    role="ASSISTANT",
                    content=_assistant_answer_content(
                        intent=intent,
                        parameters=question_parameters,
                        answer=answer,
                        policy_version=policy.version,
                    ),
                    intent="TEMPLATE_RESPONSE",
                )
                session.add(assistant_message)
                await session.flush()
                return _question_result(
                    message,
                    dialog,
                    decision,
                    revision,
                    projection=current_projection,
                    created_dialog=created_dialog,
                    answer=answer,
                )
        except IdempotencyConflict as exc:
            raise IdempotencyMismatch from exc


def _identity(session: Any) -> ServiceIdentity:
    identity = session.info.get("creditshield_service_identity")
    if not isinstance(identity, ServiceIdentity):
        raise PermissionError("authenticated service identity is required")
    return identity


async def _require_current_policy(session: Any) -> Any:
    row = await current_disclosure_policy(session)
    try:
        return disclosure_policy_from_json(dict(row["policy_json"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("the active disclosure policy is invalid") from exc


def _require_active_dialog(
    dialog: Conversation | None,
    *,
    now: datetime,
    explanation: Explanation,
    decision: Decision,
    revision: DecisionRevision,
) -> None:
    if dialog is None:
        raise QuestionSessionUnavailable("the active dialog is unavailable")
    if dialog.expires_at <= now:
        raise QuestionDialogExpired("the dialog expired")
    if (
        dialog.status != "ACTIVE"
        or dialog.explanation_id != explanation.id
        or dialog.decision_id != decision.id
        or dialog.revision_id != revision.id
        or dialog.version < 1
    ):
        raise QuestionSessionUnavailable("the active dialog is unavailable")


async def _current_client_projection(
    session: Any,
    *,
    explanation: Explanation,
    revision: DecisionRevision,
    policy: Any,
) -> Any:
    if (
        explanation.status not in {"COMPLETED", "LIMITED", "SUPERSEDED"}
        or explanation.result_version < 1
    ):
        return None
    stored = await session.scalar(
        select(Projection).where(
            Projection.explanation_id == explanation.id,
            Projection.result_version == explanation.result_version,
        )
    )
    if stored is None or not isinstance(stored.projection, dict):
        raise RuntimeError("the current typed explanation projection is unavailable")
    if canonical_sha256(stored.projection) != stored.projection_hash:
        raise RuntimeError("the current typed explanation projection failed integrity validation")
    trusted_snapshot = revision.trusted_snapshot
    profile_version = (
        trusted_snapshot.get("profile_version") if isinstance(trusted_snapshot, dict) else None
    )
    if not isinstance(profile_version, str) or not profile_version:
        raise RuntimeError("the current explanation profile binding is unavailable")
    try:
        return build_client_projection(
            stored.projection,
            expected_decision_id=str(explanation.decision_id),
            expected_revision_id=str(revision.id),
            expected_revision_version=revision.revision_version,
            expected_profile_version=profile_version,
            expected_snapshot_hash=revision.data_hash,
            current_policy=policy,
        )
    except (UntrustedProjectionMaterial, TypeError, ValueError, KeyError) as exc:
        raise RuntimeError("the current typed explanation projection is invalid") from exc


async def _load_current_explanation(
    session: Any, explanation_id: UUID, decision_id: UUID
) -> tuple[Explanation, Decision, DecisionRevision, DecisionContext]:
    # Match the revision writer's lock order (Decision before Explanation) to avoid
    # deadlocks while an idempotency retry waits for the current-revision transition.
    decision = await session.scalar(
        select(Decision).where(Decision.id == decision_id).with_for_update()
    )
    explanation = await session.scalar(
        select(Explanation).where(Explanation.id == explanation_id).with_for_update()
    )
    if decision is None or explanation is None or explanation.decision_id != decision.id:
        raise PermissionError("explanation revision is unavailable")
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
    if revision is None or context is None:
        raise PermissionError("explanation revision is unavailable")
    if (
        not explanation.current
        or decision.current_revision_id != revision.id
        or decision.current_version != revision.revision_version
    ):
        raise QuestionRevisionSuperseded("the explanation revision is no longer current")
    return explanation, decision, revision, context


async def _load_explanation_scope(
    session: Any, explanation_id: UUID, *, lock: bool = False
) -> tuple[Explanation, Decision, DecisionRevision, DecisionContext]:
    explanation_statement = select(Explanation).where(Explanation.id == explanation_id)
    if lock:
        explanation_statement = explanation_statement.with_for_update()
    explanation = await session.scalar(explanation_statement)
    if explanation is None:
        raise PermissionError("explanation is unavailable")
    decision_statement = select(Decision).where(Decision.id == explanation.decision_id)
    if lock:
        decision_statement = decision_statement.with_for_update()
    decision = await session.scalar(decision_statement)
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
    if decision is None or revision is None or context is None:
        raise PermissionError("explanation revision is unavailable")
    return explanation, decision, revision, context


async def _lock_current_explanation(
    session: Any, explanation_id: UUID, decision_id: UUID
) -> tuple[Explanation, Decision, DecisionRevision, DecisionContext]:
    return await _load_current_explanation(session, explanation_id, decision_id)


def _require_replay_dialog(
    dialog: Conversation | None,
    *,
    now: datetime,
    explanation: Explanation,
    decision: Decision,
    revision: DecisionRevision,
) -> None:
    if dialog is None:
        raise PermissionError("dialog is unavailable")
    if dialog.expires_at <= now:
        raise QuestionDialogExpired("the dialog expired")
    if (
        dialog.status not in {"ACTIVE", "SUPERSEDED"}
        or dialog.explanation_id != explanation.id
        or dialog.decision_id != decision.id
        or dialog.revision_id != revision.id
        or dialog.version < 1
    ):
        raise QuestionSessionUnavailable("the dialog is unavailable for replay")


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


def _optional_uuid(payload: dict[str, object], key: str) -> UUID | None:
    value = payload.get(key)
    if value is None:
        if payload.get("expected_dialog_version") is not None:
            raise ValueError("expected_dialog_version requires dialog_id")
        return None
    return _required_uuid(payload, key)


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
    *,
    projection: Any,
    created_dialog: bool,
    answer: Any | None = None,
) -> QuestionResult:
    intent, parameters = _stored_question_intent(message)
    if answer is None:
        answer = render_question(intent, parameters, projection)
    return QuestionResult(
        dialog_id=dialog.id,
        message_id=message.id,
        dialog_version=(message.sequence + 1) // 2,
        decision_id=decision.id,
        revision_id=revision.id,
        created_at=message.created_at,
        answer_status=answer.status,
        intent_source="template",
        answer=answer.answer,
        available_topics=answer.available_topics,
        created_dialog=created_dialog,
    )


def _assistant_answer_content(
    *, intent: str, parameters: dict[str, object], answer: Any, policy_version: str
) -> str:
    """Store the issued answer with its template/policy binding for safe history replay."""

    return json.dumps(
        {
            "schema": "creditshield.dialog-answer.v1",
            "template_version": "creditshield.question-templates.v1",
            "policy_version": policy_version,
            "intent": intent,
            "parameters": parameters,
            "answer_status": answer.status,
            "answer": answer.answer,
            "available_topics": list(answer.available_topics),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _stored_question_intent(message: ConversationMessage) -> tuple[str, dict[str, object]]:
    if message.intent == "FREE_TEXT":
        return "FREE_TEXT", {}
    try:
        decoded = json.loads(message.content)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("stored typed question is malformed") from exc
    if (
        not isinstance(decoded, dict)
        or set(decoded) != {"intent", "parameters"}
        or not isinstance(decoded.get("intent"), str)
        or decoded["intent"] != message.intent
        or not isinstance(decoded.get("parameters"), dict)
    ):
        raise RuntimeError("stored typed question failed validation")
    parameters = decoded["parameters"]
    if set(parameters) - {"calculation_code", "field"}:
        raise RuntimeError("stored typed question contains unsupported parameters")
    if not isinstance(message.intent, str):
        raise RuntimeError("stored typed question intent is unavailable")
    return message.intent, cast(dict[str, object], parameters)
