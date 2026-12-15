from __future__ import annotations

from typing import Any


def build_explanation_context(prediction: dict[str, Any], official_reasons: list[str] | None) -> dict[str, Any]:
    """Separate model-derived risk factors from reasons supplied by a bank."""
    if official_reasons:
        official = {
            "status": "provided_by_request",
            "items": official_reasons,
            "verification": "Источник переданной причины не подтверждён локальным MVP независимо.",
        }
    else:
        official = {
            "status": "unavailable",
            "items": [],
            "verification": "В запросе официальные причины не указаны; точная причина решения банка неизвестна.",
        }
    return {
        "risk_assessment": {
            "probability": prediction["probability"],
            "target_event": prediction["target_event"],
            "target_definition": prediction["target_definition"],
            "model_version": prediction["model_version"],
        },
        "creditshield_risk_factors": prediction["risk_factors"],
        "official_bank_reasons": official,
        "recommendations": [
            "Сверить кредитную историю и переданные сведения с первичными документами; при ошибке запросить исправление у источника данных.",
            "Уточнить у банка официальный код причины и перечень данных, которые использовались при рассмотрении заявки.",
            "Повторно оценивать профиль только после подтверждения актуальных значений; изменение прогноза CreditShield не гарантирует одобрение.",
        ],
        "disclosure": "CreditShield оценивает риск серьёзной просрочки по учебному датасету. Это не вероятность отказа и не установленная причина решения банка.",
    }
