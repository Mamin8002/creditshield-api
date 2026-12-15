from __future__ import annotations

from fastapi.testclient import TestClient

import math
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import main
from model import FEATURES, RiskModel
from chatbot import enforce_official_reason_disclosure


class FakeRiskModel:
    model_version = "test-model-v1"
    model_type = "FakeModel"

    def predict(self, features):
        risk = min(0.95, 0.02 + float(features["RevolvingUtilizationOfUnsecuredLines"]) * 0.2)
        return {
            "probability": risk,
            "raw_probability": risk,
            "model_version": self.model_version,
            "target_event": "SeriousDlqin2yrs=1",
            "target_definition": "Test target definition",
            "risk_factors": [{
                "code": "RevolvingUtilizationOfUnsecuredLines",
                "title": "Использование лимита",
                "direction": "increases_risk",
                "importance_pct": 100.0,
                "value": features["RevolvingUtilizationOfUnsecuredLines"],
                "unit": "доля",
            }],
        }


class FakeQwen:
    def __init__(self):
        self.llm = None
        self.calls = []
        self.last_stats = {"completion_tokens": 9, "tokens_per_second": 3.0}

    def load(self):
        self.llm = object()

    def generate(self, context, history, user_message):
        self.calls.append({"context": context, "history": list(history), "message": user_message})
        return f"Тестовый ответ. Оценка модели: {context['risk_assessment']['probability']:.4f}."


def test_api_dialog_context_and_scenario(monkeypatch):
    monkeypatch.setattr(main, "RiskModel", lambda _path: FakeRiskModel())
    fake_qwen_instances = []

    def make_qwen(_path):
        item = FakeQwen()
        fake_qwen_instances.append(item)
        return item

    monkeypatch.setattr(main, "LocalQwen", make_qwen)
    payload_features = {
        "RevolvingUtilizationOfUnsecuredLines": 0.30,
        "age": 42,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.25,
        "MonthlyIncome": None,
        "NumberOfOpenCreditLinesAndLoans": 7,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }

    with TestClient(main.app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ml_model"]["loaded"] is True
        assert health.json()["language_model"]["loaded"] is True

        first = client.post("/explain", json={"features": payload_features, "official_bank_reasons": []})
        assert first.status_code == 200
        first_data = first.json()
        first_id = first_data["dialog_id"]
        assert first_data["official_bank_reasons"]["status"] == "unavailable"
        assert first_data["risk_assessment"]["probability"] == 0.08

        follow_up = client.post("/chat", json={"dialog_id": first_id, "message": "Что означает результат?"})
        assert follow_up.status_code == 200
        assert follow_up.json()["dialog_id"] == first_id

        scenario = client.post("/chat", json={
            "dialog_id": first_id,
            "message": "Что изменилось?",
            "feature_changes": {"RevolvingUtilizationOfUnsecuredLines": 0.10},
        })
        assert scenario.status_code == 200
        comparison = scenario.json()["scenario_comparison"]
        assert math.isclose(comparison["previous_probability"], 0.08, abs_tol=1e-12)
        assert abs(comparison["updated_probability"] - 0.04) < 1e-12
        assert comparison["difference"] < 0

        second = client.post("/explain", json={
            "features": payload_features,
            "official_bank_reasons": ["Банк указал недостаточный подтверждённый доход"],
        })
        assert second.status_code == 200
        second_id = second.json()["dialog_id"]
        assert second_id != first_id
        assert second.json()["official_bank_reasons"]["items"] == ["Банк указал недостаточный подтверждённый доход"]

        missing_dialog = client.post("/chat", json={
            "dialog_id": "00000000-0000-0000-0000-000000000000",
            "message": "Проверка изоляции",
        })
        assert missing_dialog.status_code == 404
        invalid = client.post("/explain", json={"features": {"age": 42}})
        assert invalid.status_code == 422

    calls = fake_qwen_instances[0].calls
    assert len(calls) == 4
    assert calls[0]["context"]["official_bank_reasons"]["status"] == "unavailable"
    assert calls[-1]["context"]["official_bank_reasons"]["status"] == "provided_by_request"
    assert calls[-1]["context"]["risk_assessment"]["probability"] == 0.08


def test_saved_catboost_bundle_generates_explanations():
    model = RiskModel(main.MODEL_PATH)
    features = {
        "RevolvingUtilizationOfUnsecuredLines": 0.30,
        "age": 42,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.25,
        "MonthlyIncome": 6200,
        "NumberOfOpenCreditLinesAndLoans": 7,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }
    prediction = model.predict(features)
    assert 0 < prediction["probability"] < 1
    assert len(prediction["risk_factors"]) == 5
    assert {factor["direction"] for factor in prediction["risk_factors"]} <= {"increases_risk", "decreases_risk"}
    assert prediction["target_event"] == "SeriousDlqin2yrs=1"
    assert model.model_type == "CatBoostClassifier"


def test_no_official_reasons_never_claims_what_bank_did():
    answer = enforce_official_reason_disclosure(
        "Банк не предоставил официальную причину отказа. Модель оценивает риск.",
        [],
    )
    assert "банк не предоставил" not in answer.lower()
    assert answer.count("Точная причина решения банка неизвестна.") == 1
    assert "В полученном запросе официальные причины банка не указаны." in answer


def test_inactive_dialog_expires_after_ttl(monkeypatch):
    monkeypatch.setattr(main, "RiskModel", lambda _path: FakeRiskModel())
    monkeypatch.setattr(main, "LocalQwen", lambda _path: FakeQwen())
    monkeypatch.setattr(main, "DIALOG_TTL_SECONDS", 60)
    payload_features = {
        "RevolvingUtilizationOfUnsecuredLines": 0.30,
        "age": 42,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.25,
        "MonthlyIncome": None,
        "NumberOfOpenCreditLinesAndLoans": 7,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }

    with TestClient(main.app) as client:
        response = client.post("/explain", json={"features": payload_features})
        assert response.status_code == 200
        dialog_id = response.json()["dialog_id"]
        current_time = main.time.time()
        monkeypatch.setattr(main.time, "time", lambda: current_time + 61)

        expired = client.post("/chat", json={"dialog_id": dialog_id, "message": "Продолжить диалог"})
        assert expired.status_code == 404
        assert dialog_id not in main.app.state.dialogs


def test_concurrent_messages_keep_dialog_history_consistent(monkeypatch):
    monkeypatch.setattr(main, "RiskModel", lambda _path: FakeRiskModel())
    qwen = FakeQwen()
    original_generate = qwen.generate
    guard = Lock()
    activity = {"active": 0, "max_active": 0}

    def slow_generate(context, history, user_message):
        with guard:
            activity["active"] += 1
            activity["max_active"] = max(activity["max_active"], activity["active"])
        try:
            time.sleep(0.05)
            return original_generate(context, history, user_message)
        finally:
            with guard:
                activity["active"] -= 1

    qwen.generate = slow_generate
    monkeypatch.setattr(main, "LocalQwen", lambda _path: qwen)
    payload_features = {
        "RevolvingUtilizationOfUnsecuredLines": 0.30,
        "age": 42,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.25,
        "MonthlyIncome": None,
        "NumberOfOpenCreditLinesAndLoans": 7,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }

    with TestClient(main.app) as client:
        created = client.post("/explain", json={"features": payload_features})
        assert created.status_code == 200
        dialog_id = created.json()["dialog_id"]
        activity["max_active"] = 0

        def send(message):
            return client.post("/chat", json={"dialog_id": dialog_id, "message": message})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(send, ["Вопрос первый", "Вопрос второй"]))

        assert [response.status_code for response in responses] == [200, 200]
        assert activity["max_active"] == 1
        history = main.app.state.dialogs[dialog_id]["history"]
        assert len(history) == 5
        assert [history[index]["role"] for index in range(1, 5)] == ["user", "assistant", "user", "assistant"]


def test_official_reasons_are_preserved_as_supplied():
    answer = enforce_official_reason_disclosure(
        "Банк передал причину — недостаточный доход.",
        ["недостаточный доход"],
    )
    assert "Банк передал причину" in answer


def test_llm_cannot_rename_training_dataset():
    answer = enforce_official_reason_disclosure(
        "Оценка рассчитана по датасету CreditShield.",
        [],
    )
    assert "по датасету GiveMeSomeCredit" in answer
    assert "по датасету CreditShield" not in answer
