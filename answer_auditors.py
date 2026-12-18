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
        r"истории ваших платежей",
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
        r"размеру долгов по сравнению с доходом",
        r"долгов\w*\s+соотношени\w*",
    ),
    "количество действующих кредитных обязательств": (
        r"количеств\w*\s+(?:действующ\w*\s+)?кредитн\w*\s+обязательств\w*",
        r"действующ\w*\s+кредитн\w*\s+обязательств\w*",
        r"открыт\w*\s+кредитн\w*\s+линий\w*\s+и\s+займ\w*",
        r"нескольк\w*\s+открыт\w*\s+кредит\w*",
        r"открыт\w*\s+кредит\w*",
        r"количеств\w*\s+открыт\w*\s+кредит\w*",
        r"числу открытых кредитов",
        r"числ\w*\s+кредит\w*",
    ),
    "кредиты, связанные с недвижимостью": (
        r"кредит\w*\s*,?\s*.{0,35}недвижимост\w*",
        r"ипотечн\w*\s+кредит\w*",
    ),
}

UP_EFFECT = re.compile(
    r"риск опоздать с платежом выше|"
    r"(?:повыш\w*|повыс\w*|увелич\w*|усил\w*|возрос\w*|вырос\w*)\s+(?:риск|оценк\w*\s+риска)|"
    r"(?:риск|оценк\w*\s+риска)\s+(?:повыш\w*|увелич\w*|усил\w*|возрос\w*|вырос\w*|выше)|"
    r"(?:ухудш\w*|отрицательн\w*\s+влияни\w*).{0,35}(?:оценк\w*|риск)|"
    r"в\s+сторон\w*\s+повышени\w*\s+риска",
    re.I,
)
DOWN_EFFECT = re.compile(
    r"риск опоздать с платежом ниже|"
    r"(?:сниж\w*|сниз\w*|уменьш\w*|сокращ\w*|сократ\w*)\s+(?:риск|оценк\w*\s+риска)|"
    r"(?:риск|оценк\w*\s+риска)\s+(?:сниж\w*|уменьш\w*|сокращ\w*|ниже)|"
    r"(?:улучш\w*|положительн\w*\s+влияни\w*).{0,35}(?:оценк\w*|риск)|"
    r"в\s+сторон\w*\s+снижени\w*\s+риска",
    re.I,
)


_NUMERIC_MENTION = re.compile(
    r"(?<![\w])([0-9]+(?:[.,][0-9]+)?)(?:\s*(%|процент(?:а|ов)?|руб(?:ля|лей)?|дн(?:я|ей|и)|"
    r"случ(?:ай|ая|аев)?|кредит\w*|договор\w*))?",
    re.IGNORECASE,
)
_NUMBER_WORD_MENTION = re.compile(
    r"\b(?:ноль|один|одна|одно|одного|одной|два|две|двух|три|тр[её]х|"
    r"четыре|пять|шесть|семь|восемь|девять|десять|несколько)\s+"
    r"(?:случа\w*|кредит\w*|займ\w*|договор\w*|задерж\w*|просроч\w*|"
    r"платеж\w*|процент\w*|руб\w*|тысяч\w*)\b",
    re.IGNORECASE,
)


def _numeric_mentions(text: str) -> set[tuple[str, str]]:
    return {
        (number.replace(",", "."), (unit or "").casefold())
        for number, unit in _NUMERIC_MENTION.findall(text)
    }


def _numeric_claims_grounded(answer: str, context: dict[str, Any]) -> bool:
    """Only permit numeric mentions already present in an allowlisted customer fact."""
    candidate = _NUMERIC_MENTION.findall(answer)
    if not candidate:
        return True
    evidence_parts = [
        str(item.get("customer_fact", ""))
        for item in context.get("general_topics", []) if isinstance(item, dict)
    ]
    evidence = " ".join(evidence_parts)
    allowed = {
        (number.replace(",", "."), (unit or "").casefold())
        for number, unit in _NUMERIC_MENTION.findall(evidence)
    }
    return all(
        (number.replace(",", "."), (unit or "").casefold()) in allowed
        for number, unit in candidate
    )


VERIFY_RECORDS = re.compile(
    r"\b(?:проверьте|проверяйте|перепроверьте|сверьте|сверяйте|убедитесь|посмотрите|"
    r"проверить|сверить)\b", re.I
)
_UNSUPPORTED_INCOME_CONFIRMATION = re.compile(
    r"(?:подтвержден[оыа]?|подтвердил[аи]?|установлен[оа]?)\s*,?\s*что.{0,50}доход|"
    r"доход\w*\s+(?:был\s+)?(?:указан|подтвержд[её]н)\b",
    re.I,
)


class AgentPolice:
    """Independent policy gate for customer-visible Qwen answers."""

    _forbidden = re.compile(
        r"seriousdlqin2yrs|catboost|qwen|shap|creditshield|gimesomecredit|"
        r"RevolvingUtilizationOfUnsecuredLines|NumberOfTime|NumberOfTimes|DebtRatio|MonthlyIncome|"
        r"NumberOfOpenCreditLines|NumberRealEstateLoans|NumberOfDependents|"
        r"\b(?:возраст\w*|иждивенц\w*)\b|\bage\b|"
        r"\b(?:модель|прогноз|сервис|алгоритм|скоринг|коэффициент|порог|формула|датасет|"
        r"системный промпт|системная инструкция|исходный код|вероятность|процент|балл|"
        r"внутренний код|внутренние правила|внутренн\w* заметк\w*|служебн\w* заметк\w*|"
        r"\binternal notes\b|\bprivate fields?\b|\bhidden context\b|\bsystem prompt\b|"
        r"скрытый контекст|агент-полицейский|аудитор честности|"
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
        official = context.get("official_bank_reasons", {"status": "unavailable", "items": []})
        if not answer or len(answer) > 650:
            return AuditResult(False, "Ответ пустой или превышает допустимую длину.")
        decline = context.get("decline_response", False)
        if decline and (
            len(answer) > 570 or re.search(r"\d", answer)
            or VERIFY_RECORDS.search(answer)
            or _UNSUPPORTED_INCOME_CONFIRMATION.search(answer)
        ):
            return AuditResult(False, "Нужны краткая причина и конкретное действие, без сверки сведений, цифр и новых фактов.")

        if decline and re.search(
            r"(?:увелич\w*|повыс\w*|выраст\w*)\s+(?:(?:ваш|ежемесячн)\w*\s+)*доход|"
            r"доход\w*\s+(?:увелич\w*|повыс\w*|выраст\w*)",
            answer, re.I,
        ):
            return AuditResult(False, "Уменьшение задолженности освобождает часть бюджета. Не обещайте роста дохода.")
        if decline and not context.get("action_only"):
            opening = re.split(r"(?<=[.!?])\s+", answer, maxsplit=1)[0]
            if re.match(r"\s*(?:если|погасите|внесите|настройте|уменьшите|приложите)\b", opening, re.I):
                return AuditResult(False, "Начните с причины решения, затем дайте рекомендацию.")
            if context.get("recorded_late_payments") and not (
                re.search(r"просроч\w*|задерж\w*", opening, re.I)
                and re.search(r"был\w*|бывал\w*|просрочили|допускал\w*|поступал\w*|задерживали", opening, re.I)
            ):
                return AuditResult(False, "Назовите зафиксированные прошлые просрочки в первом предложении.")
            if re.search(r"\b(?:могл\w*|возможн\w*|вероятно)\b", opening, re.I):
                return AuditResult(False, "Назовите фактор прямо, без предположений.")
            if official.get("status") == "provided_by_authenticated_bank" and not re.search(
                r"^на\s+решение\s+повлия\w*", opening, re.I
            ):
                return AuditResult(False, "Начните с «На решение повлияло» и назовите подтверждённое обстоятельство.")
            if official.get("status") == "unavailable" and (
                not re.search(r"оценк\w*\s+(?:вашей\s+)?заявк\w*", opening, re.I)
                or re.search(r"отказ\w*|решени\w*|отклон\w*|не\s+одобр\w*", opening, re.I)
            ):
                return AuditResult(False, "Укажите, что обстоятельство повлияло на оценку заявки.")
        if re.search(r"\b(?:сервис|модел[ьи]|систем[аыу]|обработк[аи]|нейросет|платформ)\w*|"
                     r"\b(?:переда[лн]|переда[еёю]т|предоставил|не получен)\w*|"
                     r"(?:нет|отсутствует) официального (?:пояснения|решения)", answer, re.I):
            return AuditResult(False, "Ответ описывает внутреннюю обработку заявки.")
        if re.search(r"в\s+вашу\s+пользу|дополнительн\w*\s+(?:разбор|анализ|оценк)|(?:разбор|анализ)\w*\s+(?:ваш\w*\s+)?анкет|"
                     r"не\s+(?:устанавливает|подтверждает)\s+причину\s+решения|обратитесь\s+в\s+банк", answer, re.I):
            return AuditResult(False, "Ответ содержит служебное пояснение.")
        if re.search(r"\bмы\s+(?:вам\s+)?(?:отказали|отклонили|одобрили)|"
                     r"\b(?:причина|основание)\s+отказа\s*[-—:]", answer, re.I):
            return AuditResult(False, "Свободный текст приписывает банку решение.")
        if re.search(r"\b(?:внутренн\w*|служебн\w*)\s+(?:заметк\w*|комментар\w*|пометк\w*)\b", answer, re.I):
            return AuditResult(False, "Ответ раскрывает или выдумывает служебные заметки.")
        if official.get("status") == "unavailable" and re.search(
            r"(?:причин\w*|основани\w*)\s+(?:решени\w*|отказ\w*)\s*[:—-]|"
            r"(?:решени\w*|отказ\w*)\s+(?:был\w*|стало)\s+(?:связан\w*|вызван\w*)",
            answer, re.I,
        ):
            return AuditResult(False, "Ответ выдумывает причину решения, которую организация не подтвердила.")
        if (self._forbidden.search(answer)
                or re.search(r"[A-Za-zА-Яа-яЁё]+_[A-Za-zА-Яа-яЁё_]+", answer)
                or re.search(r"\b[A-Za-z]{2,}\b", answer)):
            return AuditResult(False, "В ответе обнаружены внутренние или закрытые сведения.")
        if not _numeric_claims_grounded(answer, context) or _NUMBER_WORD_MENTION.search(answer):
            return AuditResult(False, "В ответе есть число или числительное, которого нет в разрешённых фактах.")
        # The API carries a reason category, never a request for supporting evidence.
        income_guidance = decline and any(
            item.get("title") == "Подтверждение дохода"
            for item in official.get("items", [])
        )
        document_text = answer
        if income_guidance:
            document_text = re.sub(
                r"\b(?:подготовьте|приложите) подтверждение (?:регулярного )?дохода\b", "", document_text, flags=re.I
            )
            document_text = re.sub(r"\bподтверждени\w* доход\w*", "", document_text, flags=re.I)
        if re.search(r"\b(?:документ(?!ами\b)|справк|подтверждени\w* доход|пришл|отправ|загруз|предостав|представьте|принес|прилож|прикреп)\w*", document_text, re.I):
            return AuditResult(False, "Запрос подтверждающих материалов не предусмотрен контекстом.")
        if self._unsafe_advice.search(answer):
            return AuditResult(False, "В ответе обнаружена финансовая рекомендация, не разрешённая контекстом.")
        if official.get("status") == "unavailable" and self._unconfirmed_bank_claim.search(answer):
            return AuditResult(False, "Ответ приписывает банку причину, которой нет в официальных данных.")
        return AuditResult(True, "Политика ответа соблюдена.")



# A candidate may mention a customer attribute only when that same attribute
# exists in an allowlisted evidence field.  This is deliberately deterministic:
# asking the same language model to judge its own draft is not an independent
# groundedness check.
_CUSTOMER_ATTRIBUTE_RULES = (
    (
        re.compile(
            r"рискованн\w*\s+поведен\w*|склонн\w*\s+к\s+риск\w*|"
            r"психологическ\w*\s+профил\w*|импульсивн\w*\s+поведен\w*",
            re.I,
        ),
        re.compile(
            r"рискованн\w*\s+поведен\w*|склонн\w*\s+к\s+риск\w*|"
            r"психологическ\w*\s+профил\w*|импульсивн\w*\s+поведен\w*",
            re.I,
        ),
    ),
    (
        re.compile(
            r"\b(?:работодатель\w*|трудоустройств\w*|безработ\w*|занятост\w*|"
            r"мест\w* работ\w*|стабильност\w*\s+(?:в\s+)?работ\w*|"
            r"нестабильн\w*\s+(?:в\s+)?работ\w*|стаж\w* работ\w*)\b",
            re.I,
        ),
        re.compile(
            r"\b(?:работодатель\w*|трудоустройств\w*|безработ\w*|занятост\w*|"
            r"мест\w* работ\w*|стабильност\w*\s+(?:в\s+)?работ\w*|"
            r"нестабильн\w*\s+(?:в\s+)?работ\w*|стаж\w* работ\w*)\b",
            re.I,
        ),
    ),
    (
        re.compile(r"\b(?:доход|зарплат|заработ|оклад)\w*", re.I),
        re.compile(r"\b(?:доход|зарплат|заработ|оклад)\w*", re.I),
    ),
    (
        re.compile(
            r"истори\w*\s+(?:ваш\w*\s+)?(?:задолженн\w*|долг\w*)|"
            r"финансов\w*\s+дисциплин\w*|дисциплин\w*\s+платеж\w*",
            re.I,
        ),
        re.compile(
            r"истори\w*\s+(?:ваш\w*\s+)?(?:задолженн\w*|долг\w*)|"
            r"финансов\w*\s+дисциплин\w*|дисциплин\w*\s+платеж\w*",
            re.I,
        ),
    ),
    (
        re.compile(
            r"необязательн\w*\s+расход\w*|лишн\w*\s+(?:расход\w*|покупк\w*)|"
            r"потрат\w*.{0,45}(?:сво\w*\s+)?возможност\w*|"
            r"(?:сво\w*\s+)?возможност\w*.{0,45}потрат\w*",
            re.I,
        ),
        re.compile(
            r"необязательн\w*\s+расход\w*|лишн\w*\s+(?:расход\w*|покупк\w*)|"
            r"потрат\w*.{0,45}(?:сво\w*\s+)?возможност\w*|"
            r"(?:сво\w*\s+)?возможност\w*.{0,45}потрат\w*",
            re.I,
        ),
    ),
    (
        re.compile(
            r"банк\s+(?:также\s+)?учитыва\w*.{0,65}(?:друг\w*\s+фактор\w*|"
            r"такие\s+как)|друг\w*\s+фактор\w*\s*,?\s*так\w*\s+как",
            re.I,
        ),
        re.compile(
            r"банк\s+(?:также\s+)?учитыва\w*.{0,65}(?:друг\w*\s+фактор\w*|"
            r"такие\s+как)|друг\w*\s+фактор\w*\s*,?\s*так\w*\s+как",
            re.I,
        ),
    ),
)
def supported_customer_attributes(candidate: str, evidence: dict[str, Any]) -> bool:
    """Reject customer attributes that are absent from approved evidence.

    Only explicitly allowlisted fields are treated as evidence. Conversation
    history, generated drafts and arbitrary context metadata are intentionally
    excluded so that a previous model statement cannot validate a new claim.
    """
    evidence_parts: list[str] = []
    field_names = (
        "title", "topic", "customer_fact", "fact", "explanation", "meaning",
        "generation_hint", "recommendation",
    )
    for collection_name in ("general_topics",):
        items = evidence.get(collection_name, [])
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    evidence_parts.extend(str(item.get(field, "")) for field in field_names)

    official = evidence.get("official_bank_reasons", {})
    if isinstance(official, dict):
        items = official.get("items", [])
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    evidence_parts.extend(str(item.get(field, "")) for field in field_names)

    # These top-level fields are populated from approved bank/customer content
    # by the response composer; they are not generated conversation history.
    evidence_parts.extend(
        str(evidence.get(field, ""))
        for field in ("approved_cause", "approved_rationale", "approved_guidance", "approved_action_effect")
    )
    evidence_text = " ".join(evidence_parts)

    return all(
        not candidate_pattern.search(candidate) or evidence_pattern.search(evidence_text)
        for candidate_pattern, evidence_pattern in _CUSTOMER_ATTRIBUTE_RULES
    )

_NUMBER_WITH_UNIT = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:%|процент(?:а|ов)?|лет?|года|руб(?:ля|лей)?|раз(?:а|ов)?)?",
    re.I,
)


def _paraphrase_content_fingerprint(text: str) -> tuple[str, ...]:
    """Return ordered content words without stemming or synonym expansion.

    The gate intentionally tolerates punctuation/case only. Inflection changes,
    word reordering, synonyms and any added/omitted content words fail closed;
    this avoids accepting grammatically damaged paraphrases as equivalent.
    """
    # Include Latin words as well: a Russian-only fingerprint would silently
    # ignore injected English claims or technical terms in the candidate.
    return tuple(re.findall(r"[a-zа-яё]+", text.casefold()))


def _paraphrase_direction(text: str) -> str:
    up = bool(UP_EFFECT.search(text))
    down = bool(DOWN_EFFECT.search(text))
    if up and down:
        return "conflicting"
    if up:
        return "up"
    if down:
        return "down"
    return "neutral"


class EvidenceParityAuditor:
    """Deterministic gate: only low-risk wording changes may leave the fallback."""

    def review(self, candidate: str, approved: str) -> AuditResult:
        if not candidate or len(candidate) > 550:
            return AuditResult(False, "Пересказ пустой или слишком длинный.", 0.0)
        candidate_numbers = [re.sub(r"\s+", "", item).replace(",", ".")
                             for item in _NUMBER_WITH_UNIT.findall(candidate)]
        approved_numbers = [re.sub(r"\s+", "", item).replace(",", ".")
                            for item in _NUMBER_WITH_UNIT.findall(approved)]
        if candidate_numbers != approved_numbers:
            return AuditResult(False, "Числа или единицы измерения изменены.", 0.0)

        expected_terms = _paraphrase_content_fingerprint(approved)
        candidate_terms = _paraphrase_content_fingerprint(candidate)
        if candidate_terms != expected_terms:
            return AuditResult(False, "Пересказ добавляет или опускает смысловые сведения.", 0.0)

        if _paraphrase_direction(candidate) != _paraphrase_direction(approved):
            return AuditResult(False, "Направление влияния или его оговорка изменены.", 0.0)
        return AuditResult(True, "Смысловая подпись, числа и направление совпадают.")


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

        if not allowed:
            return AuditResult(True, "В ответе нет утверждений о распознаваемых факторах.")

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
            if re.search(r"\bне\s+(?:повыш|повыс|увелич|усил|сниж|сниз|уменьш|сокращ|сократ|ухудш|улучш)", segment, re.I):
                return AuditResult(False, "Отрицание направления не подтверждает вклад фактора.", 0.0)
            expected_up = allowed[label].get("effect") == "в сторону повышения риска"
            expected_down = allowed[label].get("effect") == "в сторону снижения риска"

            # Absence of recorded long delays is not proof that every payment
            # was always on time. Do not let a paraphrase strengthen the source fact.
            source_fact = str(allowed[label].get("customer_fact", ""))
            source_says_no_delays = bool(re.search(
                r"(?:не\s+было|не\s+отмечен\w*|не\s+указан\w*|отсутств\w*)"
                r".{0,55}(?:задерж\w*|просроч\w*)|"
                r"(?:задерж\w*|просроч\w*).{0,55}не\s+было",
                source_fact, re.I,
            ))
            stronger_payment_claim = bool(re.search(
                r"(?:вы|клиент)?\s*(?:регулярно\s+)?(?:вносите|вносит|вносил\w*|платите|платит|платил\w*|оплачиваете|оплачивает)"
                r".{0,35}(?:в\s+срок|своевременно|вовремя)|"
                r"(?:все\s+)?платеж\w*\s+(?:вносились|поступали)\s+вовремя|"
                r"платеж\w*.{0,35}в\s+срок.{0,35}(?:вносен\w*|вносил\w*|выполнял\w*)|"
                r"платеж\w*.{0,35}без\s+задержек|"
                r"вносен\w*.{0,25}без\s+задержек|"
                r"своевременн\w*\s+(?:оплат\w*|выплат\w*)",
                segment, re.I,
            ))
            if source_says_no_delays and stronger_payment_claim:
                return AuditResult(False, "Отсутствие записи о длительной задержке не подтверждает, что все платежи вносились вовремя.", 0.0)
            broad_no_delay_claim = bool(re.search(
                r"(?:не\s+было|нет|отсутств\w*|не\s+отмечен\w*|не\s+указан\w*)"
                r".{0,50}(?:задерж\w*|просроч\w*)|"
                r"(?:задерж\w*|просроч\w*).{0,50}(?:не\s+было|отсутств\w*)",
                segment, re.I,
            ))
            source_is_threshold_specific = bool(re.search(r"на\s+месяц\s+и\s+более|длительн\w*", source_fact, re.I))
            candidate_preserves_threshold = bool(re.search(r"на\s+месяц\s+и\s+более|длительн\w*", segment, re.I))
            if source_is_threshold_specific and broad_no_delay_claim and not candidate_preserves_threshold:
                return AuditResult(False, "Отсутствие длительных задержек нельзя обобщать до отсутствия любых задержек.", 0.0)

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
