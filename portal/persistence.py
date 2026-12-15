from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from portal.models import ApiKeyUsage, ExplanationMessage, ExplanationRequest, Organization, utc_now


def configured_organization_id() -> uuid.UUID | None:
    raw = os.environ.get("CREDITSHIELD_DEFAULT_ORGANIZATION_ID", "").strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Некорректная настройка организации API.") from exc


def request_organization_id(request: Request) -> uuid.UUID | None:
    """Resolve the tenant attached to the authenticated API key."""
    bound_organization = getattr(request.state, "portal_bank_organization_id", None)
    if bound_organization:
        try:
            return uuid.UUID(str(bound_organization))
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="Некорректная привязка организации API-ключа.") from exc
    return configured_organization_id()


def _session_factory(request: Request):
    factory = getattr(request.app.state, "portal_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="Хранилище кабинета недоступно.")
    return factory


def _json_safe_state(record: dict[str, Any]) -> dict[str, Any]:
    state = {
        key: value for key, value in record.items()
        if key not in {"lock", "last_activity"}
    }
    state["discussed"] = sorted(record.get("discussed", set()))
    state["created_at"] = float(record.get("created_at", datetime.now(timezone.utc).timestamp()))
    state["last_activity"] = float(record.get("last_activity", state["created_at"]))
    return state


def persist_new_explanation(
    request: Request,
    dialog_id: str,
    record: dict[str, Any],
    *,
    source: str,
    response_time_ms: int,
) -> bool:
    """Persist a bank-scoped request when the legacy integration is tenant-bound."""
    organization_id = request_organization_id(request)
    if organization_id is None:
        return False
    factory = _session_factory(request)
    request_uuid = uuid.UUID(dialog_id)
    state = _json_safe_state(record)
    with factory() as db:  # type: Session
        organization = db.get(Organization, organization_id)
        if organization is None or organization.status != "active":
            raise HTTPException(status_code=503, detail="Организация интеграции не найдена или отключена.")
        duplicate = db.get(ExplanationRequest, request_uuid)
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="Идентификатор запроса уже существует.")
        now = utc_now()
        explanation = record["history"][0]["content"]
        saved = ExplanationRequest(
            id=request_uuid,
            organization_id=organization_id,
            status="completed",
            source=source,
            saved_explanation=explanation,
            official_reasons=record.get("official_reasons", []),
            features_snapshot=record["features"],
            prediction_snapshot=record["prediction"],
            dialog_state=state,
            model_version=record.get("prediction", {}).get("model_version"),
            response_time_ms=max(0, response_time_ms),
            clarification_count=0,
            created_at=now,
            updated_at=now,
        )
        db.add(saved)
        db.flush()
        db.add(ExplanationMessage(
            request_id=request_uuid,
            organization_id=organization_id,
            sequence=1,
            author_type="creditshield",
            text=explanation,
            created_at=now,
        ))
        api_key_id = getattr(request.state, "portal_api_key_id", None)
        if api_key_id:
            db.add(ApiKeyUsage(
                api_key_id=uuid.UUID(str(api_key_id)),
                organization_id=organization_id,
                request_id=request_uuid,
                status_code=200,
                duration_ms=max(0, response_time_ms),
                created_at=now,
            ))
        db.commit()
    return True


def load_persisted_dialog(request: Request, dialog_id: str) -> dict[str, Any] | None:
    organization_id = request_organization_id(request)
    if organization_id is None:
        return None
    factory = _session_factory(request)
    try:
        request_uuid = uuid.UUID(dialog_id)
    except ValueError:
        return None
    with factory() as db:  # type: Session
        saved = db.scalar(select(ExplanationRequest).where(
            ExplanationRequest.id == request_uuid,
            ExplanationRequest.organization_id == organization_id,
        ))
        if saved is None:
            return None
        state = dict(saved.dialog_state)

    # Existing dialogs created by the legacy ten-feature model may still have
    # age in their serialized feature map. Keep historical database snapshots
    # immutable, but stop carrying that deprecated input into live chat state.
    saved_features = state.get("features")
    if isinstance(saved_features, dict):
        saved_features.pop("age", None)

    # Older saved snapshots may not carry this field; the tenant-scoped query
    # above is authoritative and safely restores the organization binding.
    state.setdefault("organization_id", str(organization_id))

    state["discussed"] = set(state.get("discussed", []))
    state["lock"] = None  # The caller installs a fresh per-dialog lock.
    last_activity = float(state.get("last_activity", state.get("created_at", 0)))
    if datetime.now(timezone.utc).timestamp() - last_activity > 30 * 60:
        return None
    return state


def persist_dialog_turn(
    request: Request,
    dialog_id: str,
    record: dict[str, Any],
    user_text: str,
    assistant_text: str,
) -> None:
    organization_id = request_organization_id(request)
    if organization_id is None:
        return
    factory = _session_factory(request)
    request_uuid = uuid.UUID(dialog_id)
    state = _json_safe_state(record)
    with factory() as db:  # type: Session
        saved = db.scalar(select(ExplanationRequest).where(
            ExplanationRequest.id == request_uuid,
            ExplanationRequest.organization_id == organization_id,
        ))
        if saved is None:
            raise HTTPException(status_code=404, detail="Сохранённый запрос не найден.")
        next_sequence = (db.scalar(select(func.max(ExplanationMessage.sequence)).where(
            ExplanationMessage.request_id == request_uuid,
            ExplanationMessage.organization_id == organization_id,
        )) or 0) + 1
        now = utc_now()
        saved.dialog_state = state
        saved.clarification_count += 1
        saved.updated_at = now
        db.add_all([
            ExplanationMessage(
                request_id=request_uuid, organization_id=organization_id,
                sequence=next_sequence, author_type="client", text=user_text, created_at=now,
            ),
            ExplanationMessage(
                request_id=request_uuid, organization_id=organization_id,
                sequence=next_sequence + 1, author_type="creditshield", text=assistant_text,
                created_at=now,
            ),
        ])
        api_key_id = getattr(request.state, "portal_api_key_id", None)
        if api_key_id:
            db.add(ApiKeyUsage(
                api_key_id=uuid.UUID(str(api_key_id)),
                organization_id=organization_id,
                request_id=request_uuid,
                status_code=200,
                duration_ms=0,
                created_at=now,
            ))
        db.commit()
