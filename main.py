from __future__ import annotations

import os
import hmac
import logging
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from chatbot import (
    answer_known_question,
    asks_about_scenario,
    build_customer_context,
    build_factor_answer,
    build_scenario_answer,
    _restricted_question,
    sanitize_customer_answer,
)
from bank_reasons import (
    answer_from_bank_reasons,
    build_combined_explanation,
    get_customer_bank_reasons,
)
from explainer import build_explanation_context
from model import RiskModel
from narrator import QwenNarrator
from schemas import BankExplainRequest, ChatRequest, ExplainRequest

ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "models" / "model_bundle.joblib"
QWEN_PATH = ROOT / "models" / "Qwen3-1.7B-Q4_K_M.gguf"
DIALOG_LIMIT = 500
DIALOG_TTL_SECONDS = 30 * 60
HISTORY_LIMIT = 12


@asynccontextmanager
async def lifespan(app: FastAPI):
    start = time.perf_counter()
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
    yield


app = FastAPI(
    title="CreditShield API",
    version="1.0.0",
    description=(
        "Сервис подготавливает понятные клиентские пояснения по предоставленной информации. "
        "Он не раскрывает внутренние правила, системы или причины решений банка."
    ),
    lifespan=lifespan,
)


def _get_state(request):
    try:
        return request.app.state.risk_model
    except AttributeError as exc:
        raise HTTPException(status_code=503, detail="Модели ещё не загружены.") from exc


def _prediction_context(prediction: dict[str, Any], official_reasons: list[str]) -> dict[str, Any]:
    return build_explanation_context(prediction, official_reasons)


def _narrate(request: Request, approved_text: str) -> str:
    narrator = getattr(request.app.state, "narrator", None)
    if narrator is None:
        return approved_text
    try:
        return narrator.rewrite(approved_text)
    except Exception:
        logging.getLogger("creditshield").exception(
            "Qwen3 rewrite failed; using approved deterministic wording."
        )
        return approved_text


def _require_bank_auth(request: Request) -> None:
    expected = os.environ.get("CREDITSHIELD_BANK_API_KEY", "")
    supplied = request.headers.get("X-Bank-API-Key", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Банковский API-канал не настроен.")
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Недействительные учётные данные партнёра.")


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


@app.get("/health", summary="Доступность сервиса")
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


@app.post("/explain", summary="Подготовить клиентское пояснение")
def explain(payload: ExplainRequest, request: Request):
    return _create_explanation(payload.features, [], request)


@app.post("/bank/explain", summary="Принять заявку и официальные причины от банка")
def bank_explain(payload: BankExplainRequest, request: Request):
    _require_bank_auth(request)
    official_reasons = get_customer_bank_reasons(payload.official_reason_codes)
    return _create_explanation(payload.features, official_reasons, request)


def _create_explanation(features_payload, official_reasons: list[dict[str, str]], request: Request):
    risk_model = _get_state(request)
    features = features_payload.model_dump(by_alias=True, exclude_none=False)
    try:
        prediction = risk_model.predict(features)
        context = _prediction_context(prediction, [])
        context["official_bank_reasons"] = {
            "status": "provided_by_authenticated_bank" if official_reasons else "unavailable",
            "items": official_reasons,
        }
        customer_context = build_customer_context(context)
        customer_context["official_bank_reasons"] = context["official_bank_reasons"]
        approved_text = build_combined_explanation(customer_context, official_reasons)
        narrator = getattr(request.app.state, "narrator", None)
        if narrator is not None:
            explanation = narrator.explain(
                customer_context, "Объясните, пожалуйста, что означает результат моей заявки и что мне стоит проверить.",
                fallback=approved_text,
                require_all_factors=True,
            )
        else:
            explanation = approved_text
        explanation = sanitize_customer_answer(explanation, customer_context)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Не удалось подготовить пояснение. Попробуйте позже.") from exc

    dialog_id = str(uuid.uuid4())
    _store_dialog(request, dialog_id, {
        "features": features,
        "prediction": prediction,
        "context": context,
        "official_reasons": official_reasons,
        "history": [{"role": "assistant", "content": explanation}],
        "created_at": time.time(),
        "lock": RLock(),
    })
    return {
        "dialog_id": dialog_id,
        "explanation": explanation,
        "official_reasons_provided": bool(official_reasons),
        "disclaimer": "Это общее пояснение по предоставленной информации, а не банковское решение и не описание внутренних правил банка.",
    }


@app.post("/chat", summary="Продолжить диалог по заявке")
def chat(payload: ChatRequest, request: Request):
    risk_model = _get_state(request)
    record = _get_dialog(request, payload.dialog_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Диалог не найден или срок его хранения в памяти завершился.")

    # A per-dialog lock prevents concurrent requests from overwriting one another's
    # history while allowing independent dialogs to proceed without a global lock.
    with record["lock"]:
        with request.app.state.dialog_lock:
            if request.app.state.dialogs.get(payload.dialog_id) is not record:
                raise HTTPException(status_code=404, detail="Диалог больше недоступен.")
        return _chat_with_record(payload, request, risk_model, record)


def _chat_with_record(payload: ChatRequest, request: Request, risk_model, record: dict[str, Any]):

    scenario = None
    if payload.feature_changes:
        updated_features = dict(record["features"])
        updated_features.update(payload.feature_changes)
        try:
            previous = record["prediction"]
            updated_prediction = risk_model.predict(updated_features)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="Не удалось обработать изменение данных.") from exc
        delta = round(updated_prediction["probability"] - previous["probability"], 6)
        scenario = {
            "changed_features": payload.feature_changes,
            "previous_probability": previous["probability"],
            "updated_probability": updated_prediction["probability"],
            "difference": delta,
            "updated_risk_factors": updated_prediction["risk_factors"],
        }
        record["features"] = updated_features
        record["prediction"] = updated_prediction
        record["context"] = _prediction_context(updated_prediction, record["context"]["official_bank_reasons"]["items"])
        record["context"]["scenario_comparison"] = scenario

    history = list(record["history"][-HISTORY_LIMIT:])
    try:
        customer_context = build_customer_context(record["context"])
        customer_context["official_bank_reasons"] = record["context"].get(
            "official_bank_reasons", {"status": "unavailable", "items": []}
        )
        if _restricted_question(payload.message):
            answer = answer_known_question(customer_context, payload.message)
            answer = sanitize_customer_answer(answer, customer_context, payload.message)
        elif scenario is not None and asks_about_scenario(payload.message):
            fallback = build_scenario_answer(customer_context)
            narrator = getattr(request.app.state, "narrator", None)
            answer = narrator.explain(customer_context, payload.message, history, fallback) if narrator else fallback
        else:
            answer = answer_from_bank_reasons(record.get("official_reasons", []), payload.message)
            if answer is None:
                answer = answer_known_question(customer_context, payload.message)
            fallback = answer
            narrator = getattr(request.app.state, "narrator", None)
            answer = narrator.explain(customer_context, payload.message, history, fallback) if narrator else fallback
            answer = sanitize_customer_answer(answer, customer_context, payload.message)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Не удалось подготовить ответ. Попробуйте позже.") from exc

    record["history"] = (history + [
        {"role": "user", "content": payload.message},
        {"role": "assistant", "content": answer},
    ])[-HISTORY_LIMIT:]
    _store_dialog(request, payload.dialog_id, record)
    return {
        "dialog_id": payload.dialog_id,
        "answer": answer,
        "scenario_updated": scenario is not None,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=int(os.environ.get("CREDITSHIELD_PORT", "8000")), reload=False, workers=1)
