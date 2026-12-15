from __future__ import annotations

import os
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from chatbot import LocalQwen
from explainer import build_explanation_context
from model import FEATURES, RiskModel
from schemas import ChatRequest, ExplainRequest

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
    qwen = LocalQwen(QWEN_PATH)
    qwen.load()
    app.state.risk_model = risk_model
    app.state.qwen = qwen
    app.state.dialogs = OrderedDict()
    app.state.dialog_lock = RLock()
    app.state.started_at = time.time()
    app.state.startup_seconds = round(time.perf_counter() - start, 2)
    yield


app = FastAPI(
    title="CreditShield API",
    version="1.0.0",
    description=(
        "Локальный MVP для объяснения факторов риска серьёзной просрочки. "
        "Оценка CreditShield не является вероятностью отказа банка и не устанавливает официальную причину отказа."
    ),
    lifespan=lifespan,
)


def _get_state(request):
    try:
        return request.app.state.risk_model, request.app.state.qwen
    except AttributeError as exc:
        raise HTTPException(status_code=503, detail="Модели ещё не загружены.") from exc


def _prediction_context(prediction: dict[str, Any], official_reasons: list[str]) -> dict[str, Any]:
    return build_explanation_context(prediction, official_reasons)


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


def _public_risk(prediction: dict[str, Any]) -> dict[str, Any]:
    return {
        "probability": prediction["probability"],
        "target_event": prediction["target_event"],
        "target_definition": prediction["target_definition"],
        "model_version": prediction["model_version"],
    }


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


@app.get("/health", summary="Состояние API и моделей")
def health(request: Request):
    try:
        risk_model, qwen = _get_state(request)
        return {
            "status": "ok",
            "ml_model": {"loaded": True, "version": risk_model.model_version, "type": risk_model.model_type},
            "language_model": {"loaded": qwen.llm is not None, "name": "Qwen3-1.7B-Q4_K_M", "runtime": "llama-cpp-python"},
            "uptime_seconds": round(time.time() - request.app.state.started_at, 1),
            "startup_seconds": request.app.state.startup_seconds,
            "process_memory_mb": _process_rss_mb(),
            "last_generation": qwen.last_stats,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Проверка моделей не пройдена: {exc}") from exc


@app.post("/explain", summary="Оценить риск и объяснить факторы")
def explain(payload: ExplainRequest, request: Request):
    risk_model, qwen = _get_state(request)
    features = payload.features.model_dump(by_alias=True, exclude_none=False)
    try:
        prediction = risk_model.predict(features)
        context = _prediction_context(prediction, payload.official_bank_reasons)
        explanation = qwen.generate(
            context=context,
            history=[],
            user_message="Объясни клиенту результат этой заявки простым русским языком. Покажи, что известно, какие факторы связаны с оценкой CreditShield, что можно проверить и что нельзя заключить о решении банка.",
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось сформировать объяснение: {exc}") from exc

    dialog_id = str(uuid.uuid4())
    _store_dialog(request, dialog_id, {
        "features": features,
        "prediction": prediction,
        "context": context,
        "history": [{"role": "assistant", "content": explanation}],
        "created_at": time.time(),
        "lock": RLock(),
    })
    return {
        "dialog_id": dialog_id,
        "risk_assessment": _public_risk(prediction),
        "risk_factors": prediction["risk_factors"],
        "explanation": explanation,
        "recommendations": context["recommendations"],
        "official_bank_reasons": context["official_bank_reasons"],
        "disclaimer": context["disclosure"],
        "generation_metrics": dict(qwen.last_stats),
    }


@app.post("/chat", summary="Продолжить диалог по заявке")
def chat(payload: ChatRequest, request: Request):
    risk_model, qwen = _get_state(request)
    record = _get_dialog(request, payload.dialog_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Диалог не найден или срок его хранения в памяти завершился.")

    # A per-dialog lock prevents concurrent requests from overwriting one another's
    # history while allowing independent dialogs to proceed without a global lock.
    with record["lock"]:
        with request.app.state.dialog_lock:
            if request.app.state.dialogs.get(payload.dialog_id) is not record:
                raise HTTPException(status_code=404, detail="Диалог больше недоступен.")
        return _chat_with_record(payload, request, risk_model, qwen, record)


def _chat_with_record(payload: ChatRequest, request: Request, risk_model, qwen, record: dict[str, Any]):

    scenario = None
    if payload.feature_changes:
        updated_features = dict(record["features"])
        updated_features.update(payload.feature_changes)
        try:
            previous = record["prediction"]
            updated_prediction = risk_model.predict(updated_features)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Не удалось пересчитать сценарий: {exc}") from exc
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
        answer = qwen.generate(
            context=record["context"],
            history=history,
            user_message=payload.message,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Локальная Qwen3 не смогла сформировать ответ: {exc}") from exc

    record["history"] = (history + [
        {"role": "user", "content": payload.message},
        {"role": "assistant", "content": answer},
    ])[-HISTORY_LIMIT:]
    _store_dialog(request, payload.dialog_id, record)
    return {
        "dialog_id": payload.dialog_id,
        "answer": answer,
        "risk_assessment": _public_risk(record["prediction"]),
        "scenario_comparison": scenario,
        "generation_metrics": dict(qwen.last_stats),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=int(os.environ.get("CREDITSHIELD_PORT", "8000")), reload=False, workers=1)
