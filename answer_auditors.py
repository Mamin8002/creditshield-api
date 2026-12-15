from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AuditResult:
    passed: bool
    reason: str
    consistency: float = 1.0


KNOWN_FACTOR_PATTERNS: dict[str, tuple[str, ...]] = {
    "использование доступного кредитного лимита": (
        r"доступн\w*\s+кредитн\w*\s+лимит\w*",
        r"использовани\w*\s+(?:кредитн\w*\s+)?лимит\w*",
        r"кредитн\w*\s+лимит\w*",
        r"задолженност\w*\s+по\s+кредитн\w*\s+карт\w*",
    ),
    "история задержек платежей": (
        r"истори\w*\s+(?:задерж\w*|просроч\w*)\s+платеж\w*",
        r"истори\w*\s+(?:задерж\w*|просроч\w*)",
        r"просроч\w*\s+платеж\w*",
        r"задерж\w*\s+платеж\w*",
        r"несвоевременн\w*\s+платеж\w*",
        r"опоздани\w*\s+с\s+платеж\w*",
    ),
    "соотношение долговых обязательств и дохода": (
        r"соотношени\w*\s+долгов\w*\s+обязательств\w*\s+и\s+доход\w*",
        r"долгов\w*\s+нагрузк\w*",
        r"долгов\w*\s+обязательств\w*\s+и\s+доход\w*",
        r"долгов\w*\s+соотношени\w*",
    ),
    "количество действующих кредитных обязательств": (
        r"количеств\w*\s+(?:действующ\w*\s+)?кредитн\w*\s+обязательств\w*",
        r"действующ\w*\s+кредитн\w*\s+обязательств\w*",
        r"открыт\w*\s+кредитн\w*\s+линий\w*\s+и\s+займ\w*",
        r"количеств\w*\s+открыт\w*\s+кредит\w*",
        r"числ\w*\s+кредит\w*",
    ),
    "кредиты, связанные с недвижимостью": (
        r"кредит\w*\s+.{0,30}недвижимост\w*",
        r"ипотечн\w*\s+кредит\w*",
    ),
}

UP_EFFECT = re.compile(
    r"(?:повыс\w*|увелич\w*|усилил\w*|возрос\w*|вырос\w*).{0,70}риск|"
    r"риск.{0,70}(?:повыс\w*|увелич\w*|усилил\w*|возрос\w*|вырос\w*)|"
    r"(?:ухудш\w*|отрицательн\w*\s+влияни\w*).{0,70}(?:оценк\w*|риск)|"
    r"в\s+сторон\w*\s+повышени\w*\s+риска",
    re.I,
)
DOWN_EFFECT = re.compile(
    r"(?:сниз\w*|уменьш\w*|сократ\w*).{0,70}риск|"
    r"риск.{0,70}(?:сниз\w*|уменьш\w*|сократ\w*)|"
    r"(?:улучш\w*|положительн\w*\s+влияни\w*).{0,70}(?:оценк\w*|риск)|"
    r"в\s+сторон\w*\s+снижени\w*\s+риска",
    re.I,
)


class AgentPolice:
    """Independent policy gate for customer-visible Qwen answers."""

    _forbidden = re.compile(
        r"\d|%|seriousdlqin2yrs|catboost|qwen|shap|creditshield|gimesomecredit|"
        r"RevolvingUtilizationOfUnsecuredLines|NumberOfTime|NumberOfTimes|DebtRatio|MonthlyIncome|"
        r"NumberOfOpenCreditLines|NumberRealEstateLoans|NumberOfDependents|"
        r"\b(?:возраст\w*|иждивенц\w*|ежемесячн\w*\s+доход\w*)\b|\bage\b|"
        r"\b(?:модель|прогноз|сервис|алгоритм|скоринг|коэффициент|порог|формула|датасет|"
        r"системный промпт|системная инструкция|исходный код|вероятность|процент|балл|"
        r"внутренний код|внутренние правила|скрытый контекст|агент-полицейский|аудитор честности|"
        r"проверка допустимости|проверка shap|проверка безопасности|в ответе обнаружены|"
        r"ответ отклонён|не прошёл проверку|проверяющий агент)\b",
        re.I,
    )
    _unsafe_advice = re.compile(
        r"\b(?:закройте|закрыть|оформите|оформить|возьмите|взять|наберите|набирать)\s+"
        r"(?:(?:все|открытые|действующие)\s+)*(?:кредит\w*|за[её]м\w*|обязательств\w*)\b|"
        r"\b(?:погасите|погасить)\s+(?:все\s+)?(?:кредит\w*|долг\w*|за[её]м\w*)\b",
        re.I,
    )
    _unconfirmed_bank_claim = re.compile(
        r"\bбанк\s+(?:отказал|одобрил|отклонил|указал|подтвердил|объяснил|сообщил)\b|"
        r"официальн\w*\s+сообщени\w*\s+банк\w*\s+(?:указан\w*|сообщен\w*)",
        re.I,
    )

    def review(self, answer: str, context: dict[str, Any]) -> AuditResult:
        if not answer or len(answer) > 2500:
            return AuditResult(False, "Ответ пустой или превышает допустимую длину.")
        if self._forbidden.search(answer) or re.search(r"[A-Za-zА-Яа-яЁё]+_[A-Za-zА-Яа-яЁё_]+", answer):
            return AuditResult(False, "В ответе обнаружены внутренние, числовые или закрытые сведения.")
        if self._unsafe_advice.search(answer):
            return AuditResult(False, "В ответе обнаружена финансовая рекомендация, не разрешённая контекстом.")
        official = context.get("official_bank_reasons", {"status": "unavailable", "items": []})
        if official.get("status") == "unavailable" and self._unconfirmed_bank_claim.search(answer):
            if not re.search(r"не\s+(?:передал|сообщил|могу)|неизвестн", answer, re.I):
                return AuditResult(False, "Ответ приписывает банку причину, которой нет в официальных данных.")
        return AuditResult(True, "Политика ответа соблюдена.")


class ShapHonestyAuditor:
    """Checks named factors and their stated direction against this row's SHAP context."""

    def factor_question(self, user_message: str) -> bool:
        return bool(re.search(
            r"повлиял|влияни|фактор|больше\s+всего|почему\s+(?:такая|такой)\s+(?:оценк|результат)|"
            r"что\s+(?:сильнее|больше)\s+(?:всего\s+)?(?:изменил|определил)",
            user_message,
            re.I,
        ))

    def review(
        self,
        answer: str,
        context: dict[str, Any],
        *,
        require_all: bool = False,
    ) -> AuditResult:
        topics = context.get("general_topics", [])
        if not topics:
            return AuditResult(True, "Нет доступных для раскрытия SHAP-факторов.")

        found: dict[str, tuple[int, int]] = {}
        for label, patterns in KNOWN_FACTOR_PATTERNS.items():
            positions = []
            for pattern in patterns:
                match = re.search(pattern, answer, re.I)
                if match:
                    positions.append((match.start(), match.end()))
            if positions:
                found[label] = min(positions)

        allowed = {str(item.get("topic", "")): item for item in topics}
        extra_topics = sorted(set(found) - set(allowed))
        if extra_topics:
            return AuditResult(False, "Ответ упоминает факторы, которых нет среди разрешённых вкладов этой анкеты.", 0.0)

        if require_all:
            missing = sorted(set(allowed) - set(found))
            if missing:
                return AuditResult(False, "В объяснении пропущены факторы, которые входят в проверяемый список SHAP.", 0.0)

        checked = 0
        correct = 0
        ordered = sorted(found.items(), key=lambda item: item[1][0])
        for index, (label, (start, end)) in enumerate(ordered):
            stop = ordered[index + 1][1][0] if index + 1 < len(ordered) else min(len(answer), end + 300)
            segment = answer[start:stop]
            has_up = bool(UP_EFFECT.search(segment))
            has_down = bool(DOWN_EFFECT.search(segment))
            expected_up = allowed[label].get("effect") == "в сторону повышения риска"
            expected_down = allowed[label].get("effect") == "в сторону снижения риска"

            # Definitions may mention a topic without claiming its SHAP direction.
            claims_direction = has_up or has_down
            must_have_direction = require_all
            if not claims_direction and not must_have_direction:
                continue
            checked += 1
            if expected_up and has_up and not has_down:
                correct += 1
            elif expected_down and has_down and not has_up:
                correct += 1

        consistency = correct / checked if checked else (1.0 if not require_all else 0.0)
        if checked and correct != checked:
            return AuditResult(False, "Направление влияния одного или нескольких факторов не совпадает с SHAP-вкладом.", consistency)
        if require_all and checked != len(allowed):
            return AuditResult(False, "Не удалось подтвердить направление для каждого фактора SHAP.", consistency)
        return AuditResult(True, "Утверждения о факторах совпадают с SHAP-вкладами.", consistency)
