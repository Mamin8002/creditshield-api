from __future__ import annotations

import os
import hmac
import logging
import re
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.openapi.utils import get_openapi

from chatbot import (
    SAFE_FACTOR_LABELS,
    answer_known_question,
    asks_about_scenario,
    build_customer_context,
    build_factor_answer,
    build_scenario_answer,
    _restricted_question,
    _asks_about_contributions,
    sanitize_customer_answer,
)
from answer_auditors import VERIFY_RECORDS
from bank_reasons import (
    answer_from_bank_reasons,
    bank_reason_rationale,
    get_customer_bank_reasons,
    refresh_customer_bank_reasons,
)
from consultation import DEBT, DECLINE_ACTIONS, DECLINE_ACTION_EFFECTS, DECLINE_RATIONALES, consult, decline_factor, lead_factor, payment_history_fact, profile_facts
from explainer import build_explanation_context
from model import RiskModel
from narrator import QwenNarrator
from schemas import (
    BankExplainRequest,
    ChatRequest,
    ChatResponse,
    ExplainRequest,
    ExplanationResponse,
)
from portal.api import authenticate_bank_api_key, router as portal_router
from portal.database import create_database_engine, create_session_factory, initialize_local_schema
from portal.admin_api import public_router as public_site_router, router as admin_router
from portal.models import PlatformApiEvent
from portal.persistence import load_persisted_dialog, persist_dialog_turn, persist_new_explanation
from scenario import parse_scenario_message, resolve_pending_scenario

ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "models" / "model_bundle.joblib"
QWEN_PATH = ROOT / "models" / "Qwen3-1.7B-Q4_K_M.gguf"
DIALOG_LIMIT = 500
DIALOG_TTL_SECONDS = 30 * 60
HISTORY_LIMIT = 32


@asynccontextmanager
async def lifespan(app: FastAPI):
    start = time.perf_counter()
    portal_engine = create_database_engine()
    initialize_local_schema(portal_engine)
    app.state.portal_engine = portal_engine
    app.state.portal_session_factory = create_session_factory(portal_engine)
    risk_model = RiskModel(MODEL_PATH)
    app.state.risk_model = risk_model
    app.state.narrator = None
    if os.environ.get("CREDITSHIELD_ENABLE_QWEN", "1").strip().lower() not in {"0", "false", "no", "off"}:
        try:
            narrator = QwenNarrator(QWEN_PATH)
            narrator.load()
            app.state.narrator = narrator
        except Exception:
            logging.getLogger("creditshield").exception(
                "Qwen3 narrator is unavailable; using approved deterministic wording."
            )
    app.state.dialogs = OrderedDict()
    app.state.dialog_lock = RLock()
    app.state.started_at = time.time()
    app.state.startup_seconds = round(time.perf_counter() - start, 2)
    try:
        yield
    finally:
        portal_engine.dispose()


app = FastAPI(
    title="CreditShield API",
    version="1.0.0",
    description=(
        "Основной API CreditShield: анализ анкеты, пояснение переданных банком официальных причин решения "
        "и диалог с клиентом по созданному объяснению. Внутренние функции сайта и кабинета сотрудников "
        "не входят в этот API-контракт. Факторы ML-оценки не являются официальными причинами решения банка."
    ),
    lifespan=lifespan,
    openapi_url="/api/v1/openapi.json",
    docs_url=None,
    redoc_url=None,
    openapi_tags=[
        {"name": "explanations", "description": "Анализ входных данных и формирование клиентского пояснения."},
        {"name": "bank-integration", "description": "Приём банковской заявки и подтверждённых банком категорий причин."},
        {"name": "customer-dialogue", "description": "Продолжение диалога клиента по идентификатору объяснения."},
    ],
)
app.include_router(portal_router)
app.include_router(public_site_router)
app.include_router(admin_router)
api_v1 = APIRouter(prefix="/api/v1")


@app.middleware("http")
async def capture_core_api_event(request: Request, call_next):
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        if request.method == "POST" and request.url.path in {
            "/api/v1/explain", "/api/v1/bank/explain", "/api/v1/chat",
        }:
            factory = getattr(request.app.state, "portal_session_factory", None)
            if factory is not None:
                try:
                    with factory() as db:
                        organization_id = getattr(request.state, "portal_bank_organization_id", None)
                        api_key_id = getattr(request.state, "portal_api_key_id", None)
                        db.add(PlatformApiEvent(
                            organization_id=uuid.UUID(str(organization_id)) if organization_id else None,
                            api_key_id=uuid.UUID(str(api_key_id)) if api_key_id else None,
                            http_method=request.method,
                            path=request.url.path,
                            status_code=status_code,
                            duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
                        ))
                        db.commit()
                except Exception:
                    logging.getLogger("creditshield").exception("Unable to persist API monitoring event.")


def _build_openapi_schema() -> dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    components = schema.setdefault("components", {})
    components["securitySchemes"] = {
        "BankApiKey": {
            "type": "apiKey",
            "in": "header",
            "name": "X-Bank-API-Key",
            "description": "Индивидуальный API-ключ организации. Требуется для каждого метода основного API CreditShield.",
        },
    }
    for path, path_item in schema.get("paths", {}).items():
        for method, operation in path_item.items():
            if not isinstance(operation, dict) or method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            operation["x-creditshield-runtime-status"] = "implemented"
            if path in {"/api/v1/explain", "/api/v1/bank/explain", "/api/v1/chat"}:
                operation["security"] = [{"BankApiKey": []}]
                operation["description"] = (operation.get("description", "") + " "
                    + "Для вызова метода требуется действующий API-ключ в заголовке X-Bank-API-Key.")
            if path == "/api/v1/bank/explain":
                operation["description"] = (operation.get("description", "") + " "
                    + "Передавайте только нормализованные категории причин из BankReasonCode. Внутренние коды банка сопоставляются на стороне банковской интеграции.")
    # Do not publish hostnames or the private website service namespace in the
    # core API contract. Consumers configure their API base URL separately.
    schema.pop("servers", None)
    schema["x-creditshield-contract-kind"] = "core-decision-and-dialogue-api"
    schema["x-creditshield-release-boundary"] = (
        "This contract documents only the CreditShield decision-explanation engine and customer dialogue. "
        "Website cabinet services are private application routes and are intentionally excluded."
    )
    app.openapi_schema = schema
    return schema


app.openapi = _build_openapi_schema

API_AUTH_RESPONSES = {
    401: {"description": "API-ключ отсутствует, недействителен, отозван или истёк."},
    403: {"description": "API-ключ не имеет необходимых прав, организация отключена или IP не разрешён."},
    429: {"description": "Превышен лимит запросов API-ключа. Повторите запрос после интервала Retry-After."},
}


def _get_state(request):
    try:
        return request.app.state.risk_model
    except AttributeError as exc:
        raise HTTPException(status_code=503, detail="Модели ещё не загружены.") from exc


def _prediction_context(prediction: dict[str, Any], official_reasons: list[str]) -> dict[str, Any]:
    return build_explanation_context(prediction, official_reasons)


def _customer_wording(narrator, facts, reasons, features, *, action_only=False, simpler=False, detailed=False):
    evidence = {
        "official_bank_reasons": {
            "status": "provided_by_authenticated_bank" if reasons else "unavailable",
            "items": [dict(reason) for reason in reasons],
        },
        "general_topics": [],
        "decline_response": True,
        "action_only": action_only,
    }
    applicable = []
    for fact in facts:
        if fact["direction"] == "up":
            wording = decline_factor(fact, features)
            if wording and not fact["fact"].startswith("Проверьте"):
                applicable.append((fact["topic"], wording))

    action_effect = ""
    if reasons:
        approved = evidence["official_bank_reasons"]["items"]
        late = payment_history_fact(features)
        high_debt_burden = any(
            fact["topic"] == DEBT and not fact["fact"].startswith("Проверьте") and decline_factor(fact, features)
            for fact in facts
        )
        for reason in approved:
            if reason["title"] == "История платежей" and late:
                reason["explanation"] = "На решение повлияло то, что " + late[0].lower() + late[1:] + "."
                evidence["recorded_late_payments"] = True
            elif reason["title"] == "Долговые обязательства и доход" and high_debt_burden:
                reason["explanation"] = "На решение повлияло то, что была значительная нагрузка на ежемесячный доход."
        cause = " ".join(reason["explanation"] for reason in approved)
        action = approved[0]["recommendation"]
        rationale = bank_reason_rationale(approved[0])
    elif applicable:
        topic, wording = applicable[0]
        cause = "На оценку заявки повлияло то, что " + wording[0].lower() + wording[1:] + "."
        action = DECLINE_ACTIONS[topic]
        rationale = DECLINE_RATIONALES[topic]
        if detailed:
            action_effect = DECLINE_ACTION_EFFECTS[topic]
        evidence["general_topics"] = [{"topic": topic, "customer_fact": wording}]
    else:
        return "По этой заявке не могу назвать конкретную причину решения."

    evidence["approved_cause"] = cause
    evidence["approved_guidance"] = action
    if rationale and not action_only:
        evidence["approved_rationale"] = rationale
    if action_effect:
        evidence["approved_action_effect"] = action_effect
    fallback = action if action_only else " ".join(filter(None, (cause, rationale, action, action_effect)))
    if narrator is None or not hasattr(narrator, "write_customer_answer"):
        return fallback
    task = (
        "Дай только одно конкретное действие, без пересказа причины."
        if action_only else
        "Начни с того, что повлияло на решение, и предложи конкретное действие."
        if reasons else
        "Скажи прямо, что повлияло на оценку заявки, и предложи действие. Говори именно об оценке заявки."
    )
    if rationale and not action_only:
        task += " Объясни своими словами, почему это важно для нового кредита. Не повторяй причину вместо пояснения."
    if action_effect:
        task += " Поясни, что изменит предложенный шаг, без обещания одобрения."
    if simpler:
        task += " Перефразируй проще, как в разговоре с клиентом."
    return narrator.write_customer_answer(evidence, fallback, task)


def _require_api_key(request: Request) -> None:
    supplied = request.headers.get("X-Bank-API-Key", "")
    if not supplied:
        raise HTTPException(status_code=401, detail="Недействительные учётные данные партнёра.")
    tenant_key = authenticate_bank_api_key(request, supplied)
    if tenant_key is not None:
        return

    # Backwards compatibility for a single local integration while clients move
    # to tenant-specific API keys. The legacy secret is never used for the portal.
    expected = os.environ.get("CREDITSHIELD_BANK_API_KEY", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Недействительные учётные данные партнёра.")
    organization_id = os.environ.get("CREDITSHIELD_DEFAULT_ORGANIZATION_ID", "").strip()
    if not organization_id:
        environment = os.environ.get("CREDITSHIELD_ENVIRONMENT", "local").strip().lower()
        if environment in {"staging", "production"}:
            raise HTTPException(status_code=503, detail="Для legacy bank key не настроена организация.")
        # Local-only backwards compatibility: preserve the legacy explanation
        # path in RAM, but do not write a tenantless record into portal history.
        request.state.portal_bank_organization_id = None
        request.state.portal_api_key_id = None
        request.state.portal_bank_persistence_enabled = False
        return
    try:
        request.state.portal_bank_organization_id = str(uuid.UUID(organization_id))
        request.state.portal_api_key_id = None
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Некорректная организация legacy bank key.") from exc


def _process_rss_mb() -> float | None:
    status_path = Path("/proc/self/status")
    if not status_path.exists():
        return None
    try:
        for line in status_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


def _store_dialog(request, dialog_id: str, record: dict[str, Any]) -> None:
    dialogs = request.app.state.dialogs
    with request.app.state.dialog_lock:
        record["last_activity"] = time.time()
        dialogs[dialog_id] = record
        dialogs.move_to_end(dialog_id)
        while len(dialogs) > DIALOG_LIMIT:
            dialogs.popitem(last=False)


def _get_dialog(request, dialog_id: str) -> dict[str, Any] | None:
    """Return a live dialog and discard it after the inactivity TTL."""
    dialogs = request.app.state.dialogs
    with request.app.state.dialog_lock:
        record = dialogs.get(dialog_id)
        if record is None:
            return None
        last_activity = record.get("last_activity", record.get("created_at", 0))
        if time.time() - last_activity > DIALOG_TTL_SECONDS:
            dialogs.pop(dialog_id, None)
            return None
        record["last_activity"] = time.time()
        dialogs.move_to_end(dialog_id)
        return record


@app.get("/health", summary="Доступность основной системы", include_in_schema=False)
def health(request: Request):
    try:
        _get_state(request)
        return {
            "status": "ok",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Сервис временно недоступен.") from exc


@api_v1.post(
    "/explain",
    summary="Объяснить результат анализа анкеты",
    description="Принимает нормализованные признаки анкеты, выполняет анализ и возвращает клиентское пояснение. Официальные причины банка в этом методе не передаются.",
    tags=["explanations"],
    response_model=ExplanationResponse,
    responses={**API_AUTH_RESPONSES, 200: {
        "description": "Пояснение по факторам анкеты без официальных причин банка.",
        "content": {"application/json": {"example": {
            "dialog_id": "d2a4b8e3-1d66-4a2d-8f10-8f0011223344",
            "explanation": "При анализе анкеты наибольшее внимание привлекли сведения об использовании кредитного лимита.",
            "official_reasons_provided": False,
            "disclaimer": "",
        }}},
    }},
)
def explain(payload: ExplainRequest, request: Request):
    _require_api_key(request)
    return _create_explanation(payload.features, [], request, source="public")


@api_v1.post(
    "/bank/explain",
    summary="Объяснить решение банка по заявке",
    description="Принимает признаки заявки и необязательные нормализованные коды официальных причин банка. Этот метод — основной вход для банковской интеграции.",
    tags=["bank-integration"],
    response_model=ExplanationResponse,
    responses={**API_AUTH_RESPONSES, 200: {
        "description": "Первичное пояснение с учётом переданных банком официальных причин.",
        "content": {"application/json": {"example": {
            "dialog_id": "8f9b2d1f-54d8-4668-9011-123456789abc",
            "explanation": "При рассмотрении заявки банк учёл сведения об истории платежей и долговой нагрузке. Можно подробнее разобрать эти обстоятельства.",
            "official_reasons_provided": True,
            "disclaimer": "",
        }}},
    }},
)
def bank_explain(payload: BankExplainRequest, request: Request):
    _require_api_key(request)
    official_reasons = get_customer_bank_reasons(payload.official_reason_codes)
    return _create_explanation(payload.features, official_reasons, request, source="bank")


def _create_explanation(
    features_payload,
    official_reasons: list[dict[str, str]],
    request: Request,
    *,
    source: str,
):
    started_at = time.perf_counter()
    dialog_id = str(uuid.uuid4())
    started_epoch = time.time()
    model_lookup_started = time.perf_counter()
    risk_model = _get_state(request)
    model_lookup_ms = round((time.perf_counter() - model_lookup_started) * 1000)
    features = features_payload.model_dump(by_alias=True, exclude_none=False)
    # Age is accepted only as a deprecated input-compatibility field. It is not
    # a model predictor and must not enter the dialog or tenant data snapshot.
    features.pop("age", None)
    try:
        prediction_started = time.perf_counter()
        prediction = risk_model.predict(features)
        prediction_ms = round((time.perf_counter() - prediction_started) * 1000)
        context = _prediction_context(prediction, [])
        context["official_bank_reasons"] = {
            "status": "provided_by_authenticated_bank" if official_reasons else "unavailable",
            "items": official_reasons,
        }
        facts = profile_facts(features, prediction)
        context["customer_facts"] = {
            item["topic"]: item.get("customer_fact") or item.get("fact", "")
            for item in facts
        }
        explanation_started = time.perf_counter()
        explanation = _customer_wording(
            getattr(request.app.state, "narrator", None), facts, official_reasons, features
        )
        explanation_ms = round((time.perf_counter() - explanation_started) * 1000)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Не удалось подготовить пояснение. Попробуйте позже.") from exc

    # Keep diagnostic timings with the persisted dialog so an outlier can be
    # traced to process startup/uptime, model lookup, prediction, wording, or
    # storage. Never cap or silently rewrite an observed duration.
    processing_finished_epoch = time.time()
    processing_ms = round((time.perf_counter() - started_at) * 1000)
    dialog_record = {
        "features": features,
        "prediction": prediction,
        "organization_id": getattr(request.state, "portal_bank_organization_id", None),
        "context": context,
        "official_reasons": official_reasons,
        "focus": lead_factor(facts)["topic"] if facts else None,
        "discussed": {lead_factor(facts)["topic"]} if facts else set(),
        "history": [{"role": "assistant", "content": explanation}],
        "created_at": processing_finished_epoch,
        "processing": {
            "started_at_epoch": started_epoch,
            "computed_at_epoch": processing_finished_epoch,
            "process_startup_ms": round(float(getattr(request.app.state, "startup_seconds", 0) or 0) * 1000),
            "process_uptime_ms": max(0, round((started_epoch - float(getattr(request.app.state, "started_at", started_epoch))) * 1000)),
            "model_lookup_ms": model_lookup_ms,
            "prediction_ms": prediction_ms,
            "explanation_ms": explanation_ms,
            "processing_ms": processing_ms,
        },
        "lock": RLock(),
    }
    storage_started = time.perf_counter()
    if source == "bank" or dialog_record["organization_id"]:
        persist_new_explanation(
            request,
            dialog_id,
            dialog_record,
            source=source,
            response_time_ms=processing_ms,
        )
    storage_ms = round((time.perf_counter() - storage_started) * 1000)
    logging.getLogger("creditshield.explain").info(
        "explanation_timing dialog_id=%s source=%s process_startup_ms=%s process_uptime_ms=%s model_lookup_ms=%s prediction_ms=%s "
        "explanation_ms=%s processing_ms=%s storage_ms=%s total_ms=%s",
        dialog_id, source, dialog_record["processing"]["process_startup_ms"],
        dialog_record["processing"]["process_uptime_ms"], model_lookup_ms, prediction_ms, explanation_ms,
        processing_ms, storage_ms, round((time.perf_counter() - started_at) * 1000),
    )
    _store_dialog(request, dialog_id, dialog_record)
    return {
        "dialog_id": dialog_id,
        "explanation": explanation,
        "official_reasons_provided": bool(official_reasons),
        "disclaimer": "",
    }


@api_v1.post(
    "/chat",
    summary="Продолжить диалог с клиентом банка",
    description="Принимает dialog_id, ранее выданный методом /api/v1/bank/explain или /api/v1/explain, и текст сообщения клиента. Возвращает ответ в рамках того же диалога. Продолжить диалог можно только с API-ключом организации, создавшей его.",
    tags=["customer-dialogue"],
    response_model=ChatResponse,
    responses=API_AUTH_RESPONSES,
)
def chat(payload: ChatRequest, request: Request):
    _require_api_key(request)
    risk_model = _get_state(request)
    record = _get_dialog(request, payload.dialog_id)
    if record is None:
        record = load_persisted_dialog(request, payload.dialog_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Диалог не найден или срок его хранения завершился.")
        record["lock"] = RLock()
        _store_dialog(request, payload.dialog_id, record)

    # Dialog identifiers are not tenant credentials. A valid API key may only
    # continue dialogs created under the same organization.
    request_organization = getattr(request.state, "portal_bank_organization_id", None)
    if record.get("organization_id") != request_organization:
        raise HTTPException(status_code=404, detail="Диалог не найден или недоступен.")

    # A per-dialog lock prevents concurrent requests from overwriting one another's
    # history while allowing independent dialogs to proceed without a global lock.
    with record["lock"]:
        with request.app.state.dialog_lock:
            if request.app.state.dialogs.get(payload.dialog_id) is not record:
                raise HTTPException(status_code=404, detail="Диалог больше недоступен.")
        return _chat_with_record(payload, request, risk_model, record)


def _chat_with_record(payload: ChatRequest, request: Request, risk_model, record: dict[str, Any]):
    """Answer in the baseline dialogue; keep every hypothetical scenario separate."""
    scenario = None
    scenario_parse = None
    scenario_changes = dict(payload.feature_changes)
    scenario_basis = dict(record["features"])
    for factor in record.get("prediction", {}).get("risk_factors", []):
        code = factor.get("code")
        if not code:
            continue
        raw_value = record["features"].get(code)
        model_value = factor.get("value")
        # Never use an imputed or clipped model input as if it were the
        # customer's true income/expense value in scenario arithmetic.
        if raw_value is None and model_value is not None:
            scenario_basis[code] = None
        elif raw_value is not None and model_value is not None:
            try:
                scenario_basis[code] = model_value if float(raw_value) == float(model_value) else None
            except (TypeError, ValueError):
                scenario_basis[code] = None
    if not scenario_changes:
        pending = record.get("pending_scenario")
        is_short_numeric_followup = bool(re.search(r"\d|тысяч|млн|миллион", payload.message.casefold())) and len(payload.message) <= 48
        if pending and is_short_numeric_followup and time.time() - float(pending.get("created_at", 0)) <= 10 * 60:
            scenario_parse = resolve_pending_scenario(
                payload.message, scenario_basis, str(pending.get("feature", ""))
            )
        else:
            scenario_parse = parse_scenario_message(payload.message, scenario_basis)
            if pending and scenario_parse.pending_feature is None:
                record.pop("pending_scenario", None)
        scenario_changes = dict(scenario_parse.changes)

    history = list(record["history"][-HISTORY_LIMIT:])
    try:
        customer_context = build_customer_context(record["context"])
        reasons = refresh_customer_bank_reasons(record.get("official_reasons", []))
        customer_context["official_bank_reasons"] = {
            "status": "provided_by_authenticated_bank" if reasons else "unavailable",
            "items": reasons,
        }
        facts = profile_facts(record["features"], record["prediction"])
        question = payload.message.casefold()
        previous = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        narrator = getattr(request.app.state, "narrator", None)

        pending_before = record.get("pending_scenario")
        if scenario_parse is not None and scenario_parse.clarification:
            # Missing scenario data must be requested, never silently guessed.
            answer = scenario_parse.clarification
            if scenario_parse.pending_feature:
                record["pending_scenario"] = {
                    "feature": scenario_parse.pending_feature,
                    "created_at": time.time(),
                    "question": scenario_parse.clarification,
                }
            else:
                record.pop("pending_scenario", None)
        elif scenario_changes:
            record.pop("pending_scenario", None)
            # Hypothetical inputs are applied to a copy. The real customer
            # baseline (features, prediction and context) remains immutable.
            baseline_features = dict(record["features"])
            baseline_prediction = record["prediction"]
            updated_features = dict(baseline_features)
            updated_features.update(scenario_changes)
            updated_prediction = risk_model.predict(updated_features)
            delta = float(updated_prediction["probability"]) - float(baseline_prediction["probability"])
            move = "не изменилась" if abs(delta) < 1e-12 else ("снизилась" if delta < 0 else "выросла")
            before = {f["topic"]: f["fact"] for f in profile_facts(baseline_features, baseline_prediction)}
            after_facts = profile_facts(updated_features, updated_prediction)
            affected = {SAFE_FACTOR_LABELS.get(code) for code in scenario_changes}
            customer_changes = [
                f["fact"] for f in after_facts
                if f["topic"] in affected and f["fact"] != before.get(f["topic"])
            ]
            scope_note = None
            if "DebtRatio" in scenario_changes:
                before_ratio = scenario_basis.get("DebtRatio")
                after_ratio = scenario_changes.get("DebtRatio")
                if before_ratio is not None and after_ratio is not None:
                    def _ratio_display(value):
                        return f"{float(value) * 100:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"
                    customer_changes.append(
                        "Совокупное соотношение платежей по долгам, алиментов и расходов на жизнь к доходу "
                        f"изменяется с {_ratio_display(before_ratio)} до {_ratio_display(after_ratio)}."
                    )
            if scenario_parse is not None:
                scope_note = scenario_parse.scope_note
            elif "NumberOfOpenCreditLinesAndLoans" in scenario_changes:
                scope_note = (
                    "В этом расчёте изменено только количество открытых кредитов и кредитных линий. "
                    "Остаток долга и ежемесячные платежи не пересчитывались, поскольку этих сведений нет."
                )
            if not customer_changes:
                # Explicit values that are not customer-facing SHAP factors may
                # still alter the trained model; state exactly what was changed.
                labels = {
                    "MonthlyIncome": "ежемесячный доход",
                    "DebtRatio": "соотношение долговых обязательств и дохода",
                    "NumberOfDependents": "количество иждивенцев",
                }
                changed_labels = [labels[key] for key in scenario_changes if key in labels]
                if changed_labels:
                    customer_changes = ["В условном варианте изменено значение: " + ", ".join(changed_labels) + "."]
                if "MonthlyIncome" in scenario_changes:
                    income_value = float(updated_features["MonthlyIncome"])
                    income_display = f"{income_value:,.2f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")
                    customer_changes.append(
                        f"Указанный ежемесячный доход в этом варианте — {income_display} в единицах исходных данных."
                    )

            parts = [f"После изменения введённых данных расчётная оценка риска просрочки {move}."]
            if customer_changes:
                parts.append("Изменённые обстоятельства: " + " ".join(customer_changes))
            if scope_note:
                parts.append(scope_note)
            parts.append("Это условный пересчёт по данным анкеты, а не прогноз решения банка или гарантия одобрения.")
            answer = " ".join(parts)
            scenario = {
                "changed_features": scenario_changes,
                "risk_change": move,
                "customer_changes": customer_changes,
                "scope_note": scope_note,
                "answer": answer,
                "created_at": time.time(),
            }
            scenarios = list(record.get("scenario_history", []))
            scenarios.append(scenario)
            record["scenario_history"] = scenarios[-5:]
            record["last_scenario"] = scenario
        elif asks_about_scenario(payload.message) and record.get("last_scenario"):
            # Recall the most recent hypothetical comparison without applying
            # its values to the real baseline or running the model again.
            answer = record["last_scenario"]["answer"]
        elif _restricted_question(payload.message):
            answer = answer_known_question(customer_context, payload.message)
            answer = sanitize_customer_answer(answer, customer_context, payload.message)
        elif re.fullmatch(r"\s*(?:привет|здравствуйте|добрый\s+(?:день|вечер|утро)|добрый\s+день)[!,. ]*", question):
            answer = "Здравствуйте! Что вы хотели бы уточнить по своей заявке?"
        elif re.search(r"\b(?:кто\s+ты|кто\s+вы|с\s+кем\s+я\s+общаюсь)\b", question):
            answer = "Я автоматизированный помощник в приложении. Могу объяснить сведения по заявке и обсудить возможные варианты изменений."
        elif re.search(r"\b(?:гарантир\w*|точно\s+одобр\w*|мне\s+одобрят|дадут\s+кредит\s+точно)\b", question):
            answer = (
                "Гарантировать одобрение нельзя: решение принимает банк с учётом собственных данных и правил. "
                "Могу объяснить, что повлияло на решение и какие действия возможны дальше."
            )
        elif re.search(r"\b(?:злюсь|раздраж\w*|надоел\w*|третий\s+раз\s+отказ|опять\s+отказ|ужасно|обидно)\b", question):
            empathy = "Понимаю, повторный отказ без ясного объяснения может расстраивать. "
            answer = empathy + _customer_wording(narrator, facts, reasons, record["features"])
        elif re.search(r"\b(?:проще|простыми\s+словами|не\s+понял)\b", question):
            answer = _customer_wording(narrator, facts, reasons, record["features"], simpler=True)
        elif re.search(r"\b(?:подробн\w*|детальн\w*|подробнее)\b", question):
            answer = _customer_wording(narrator, facts, reasons, record["features"], detailed=True)
        elif any(term in question for term in ("в мою пользу", "положительн", "благоприятн", "хорошего")):
            answer = consult(facts, reasons, narrator, previous, mode="positive")
            beneficial = next((f for f in facts if f["direction"] == "down"), None)
            if beneficial:
                record["focus"] = beneficial["topic"]
                record.setdefault("discussed", set()).add(beneficial["topic"])
        elif (any(term in question for term in ("что делать", "что дальше", "что проверить", "как улучшить", "что можно сделать"))
              or re.search(r"что\s+(?:мне\s+)?(?:теперь\s+)?делать|как\s+мне\s+поступить|что\s+мне\s+стоит\s+проверить|какие\s+сведени\w*.{0,35}проверить", question)):
            answer = _customer_wording(narrator, facts, reasons, record["features"], action_only=True)
        elif _asks_about_contributions(payload.message):
            fallback = build_factor_answer(customer_context)
            answer = narrator.explain(
                customer_context, payload.message, history, fallback, require_all_factors=True
            ) if narrator else fallback
        elif any(term in question for term in ("что ещё", "что еще", "другие факторы", "второй вариант", "другой фактор")):
            remaining = [f for f in facts if f["topic"] not in record.get("discussed", set())]
            answer = "Мы разобрали все обстоятельства, которые можно пояснить по этой анкете."
            if remaining:
                topic = lead_factor(remaining)["topic"]
                record["focus"] = topic
                record.setdefault("discussed", set()).add(topic)
                answer = consult(remaining, [], narrator, previous, mode="why")
                if VERIFY_RECORDS.search(answer):
                    answer = "Больше обстоятельств, которые я могу уверенно пояснить, пока нет."
        elif re.search(r"\b(?:я\s+уже\s+(?:закрыл|погасил)|этот\s+кредит\s+уже\s+(?:закрыт|погашен)|данные\s+неверн|это\s+ошибка)\b", question):
            answer = (
                "Возможно, сведения ещё не обновились или относятся к другому периоду. "
                "Не буду менять исходную анкету без подтверждённого обновления. Когда именно изменились эти сведения?"
            )
        elif any(term in question for term in ("почему это", "чем это важно", "подробнее", "а почему")):
            focused = [f for f in facts if f["topic"] == record.get("focus")] or facts
            answer = _customer_wording(narrator, focused, reasons, record["features"], detailed=True)
        elif any(term in question for term in ("почему отказ", "почему мне отказ", "почему не одобр")):
            answer = _customer_wording(narrator, facts, reasons, record["features"])
        elif re.search(r"какие\s+ещ[её]\s+(?:данн\w*|сведени\w*).{0,40}(?:неточн\w*|ошибк\w*|неверн\w*)", question):
            answer = _customer_wording(narrator, facts, reasons, record["features"], action_only=True)
        elif re.search(r"кратко.{0,30}(?:основн\w*\s+мысл\w*|итог)|основн\w*\s+мысл\w*\s+(?:разговор\w*|бесед\w*)", question):
            answer = _customer_wording(narrator, facts, reasons, record["features"])
        else:
            answer = answer_from_bank_reasons(reasons, payload.message)
            if answer is None:
                fallback = answer_known_question(customer_context, payload.message)
                answer = narrator.explain(customer_context, payload.message, history, fallback) if narrator else fallback
            answer = sanitize_customer_answer(answer, customer_context, payload.message)
        if scenario is None and not asks_about_scenario(payload.message) and VERIFY_RECORDS.search(answer):
            sentences = re.split(r"(?<=[.!?])\s+", answer)
            answer = " ".join(sentence for sentence in sentences if not VERIFY_RECORDS.search(sentence))
            if not answer:
                answer = _customer_wording(None, facts, reasons, record["features"])
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("creditshield.dialogue").exception("Unable to prepare customer dialogue turn.")
        raise HTTPException(status_code=503, detail="Не удалось подготовить ответ. Попробуйте позже.") from exc

    record["history"] = (history + [
        {"role": "user", "content": payload.message},
        {"role": "assistant", "content": answer},
    ])[-HISTORY_LIMIT:]
    try:
        persist_dialog_turn(request, payload.dialog_id, record, payload.message, answer)
    except Exception:
        with request.app.state.dialog_lock:
            request.app.state.dialogs.pop(payload.dialog_id, None)
        raise
    _store_dialog(request, payload.dialog_id, record)
    return {
        "dialog_id": payload.dialog_id,
        "answer": answer,
        "scenario_updated": scenario is not None,
    }


app.include_router(api_v1)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=int(os.environ.get("CREDITSHIELD_PORT", "8000")), reload=False, workers=1)
