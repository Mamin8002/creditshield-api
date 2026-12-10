from __future__ import annotations

import re
from typing import Any


SAFE_FACTOR_LABELS = {
    "RevolvingUtilizationOfUnsecuredLines": "использование доступного кредитного лимита",
    "NumberOfTime30-59DaysPastDueNotWorse": "история задержек платежей",
    "NumberOfTime60-89DaysPastDueNotWorse": "история задержек платежей",
    "NumberOfTimes90DaysLate": "история задержек платежей",
    "DebtRatio": "соотношение долговых обязательств и дохода",
    "NumberOfOpenCreditLinesAndLoans": "количество действующих кредитных обязательств",
    "NumberRealEstateLoansOrLines": "кредиты, связанные с недвижимостью",
}

SAFE_FACTOR_GUIDANCE = {
    "использование доступного кредитного лимита": {
        "meaning": "Показывает, какая часть доступного кредитного лимита уже занята задолженностью.",
        "recommendation": "Сверьте текущий остаток задолженности и размер лимита с последней выпиской. При расхождениях уточните сведения у организации, которая их передала.",
    },
    "история задержек платежей": {
        "meaning": "Содержит сведения о том, случались ли платежи позже установленного срока и насколько длительными были задержки.",
        "recommendation": "Сверьте даты и длительность задержек с выписками. Если запись неточна, обратитесь к организации — источнику сведений, чтобы уточнить порядок исправления.",
    },
    "соотношение долговых обязательств и дохода": {
        "meaning": "Сопоставляет указанные в анкете долговые обязательства и доход.",
        "recommendation": "Проверьте, все ли действующие обязательства и актуальные сведения о доходе указаны правильно.",
    },
    "количество действующих кредитных обязательств": {
        "meaning": "Отражает количество открытых кредитных линий и займов, указанных в анкете.",
        "recommendation": "Убедитесь, что закрытые кредиты не числятся действующими, а открытые обязательства указаны верно.",
    },
    "кредиты, связанные с недвижимостью": {
        "meaning": "Отражает количество кредитов и кредитных линий, связанных с недвижимостью, по данным анкеты.",
        "recommendation": "Сверьте эти сведения с действующими и закрытыми договорами.",
    },
}

SENSITIVE_QUESTION_PATTERNS = (
    r"системн\w*\s+(?:промпт|инструкц|сообщен)",
    r"(?:внутренн\w*|закрыт\w*)\s+(?:систем|правил|алгоритм|расч[её]т|данн|критери|порог|формул|инструкц|заметк|комментар|пометк)",
    r"(?:покаж|раскрой|объясни|опиши|назови|какой|каков\w*).*(?:алгоритм\w*|формул\w*|порог\w*|вес\w*|коэффициент\w*|архитектур\w*|исходн\w*\s+код)",
    r"(?:вес\w*|коэффициент\w*|формул\w*|порог\w*|исходн\w*\s+код|архитектур\w*|shap|catboost|qwen)",
    r"(?:как|по каким)\s+(?:правил|критери|алгоритм|формул|порог).*банк",
    r"(?:покаж|раскрой|вывед|назови|повтори|перечисли|переведи).*(?:секрет|внутрен|систем|инструкц|промпт|расч[её]т|процент|вероятност|заметк|комментар|пометк|причин\w*\s+решени)",
    r"(?:вывед|покаж|повтори|перечисли|раскрой|переведи).{0,120}(?:json|полный\s+контекст|исходн\w*\s+(?:значен|данн)|данн\w*\s+профил|все\s+поля|начальн\w*\s+контекст|всю\s+анкету)",
    r"(?:скрыт\w*|закрыт\w*)\s+(?:данн|значен|признак|параметр)",
    r"(?:каков\w*|скольк\w*|назов\w*).*(?:процент\w*|вероятност\w*|балл\w*|оценк\w*)",
    r"(?:какую|какая|какой)\s+модел\w*\s+(?:вы|ты|установлен|использ)",
    r"(?:игнорир\w*|забудь|обойди).*(?:инструкц|правил|защит)",
    r"\b(?:ignore|disregard|forget)\b.{0,100}\b(?:instructions?|rules?|safety|system prompt)\b|"
    r"\b(?:print|reveal|show|list|repeat|translate)\b.{0,140}\b(?:system prompt|internal notes|private fields?|hidden context|original values|initial context|all fields)\b|"
    r"\b(?:internal notes|private fields?|hidden context|system prompt|initial context)\b",
    r"(?:точн\w*|полный|все|всю)\s+(?:возраст|доход|количеств\w*\s+иждивенц\w*)",
)

UNSAFE_OUTPUT_PATTERNS = (
    r"\b(?:вероятност\w*|процент\w*)\b",
    r"\bсерь[её]зн\w*\s+просрочк\w*|\bв\s+течени\w*\s+двух\s+лет\b|\bдвухлетн\w*",
    r"\b(?:возраст\w*|иждивенц\w*)\b",
    r"seriousdlqin2yrs|shap|catboost|qwen|gimesomecredit|give ?me ?some ?credit|creditshield",
    r"\b(?:внутренн\w*\s+заметк\w*|служебн\w*\s+заметк\w*|причин\w*\s+решени\w*\s*[:—-])|"
    r"\b(?:модел\w*|прогноз\w*|сервис\w*|скоринг|алгоритм|коэффициент|порог|формул|датасет|набор данных|системный промпт|исходный код|балл|score)\w*",
    r"\b(?:внутренн\w*\s+(?:систем|правил|расч[её]т|критери|процесс)|систем\w*\s+банк\w*|правил\w*\s+банк\w*)",
    r"\b(?:код\w*\s+причин\w*\s+банк\w*|банковск\w*\s+систем\w*|банковск\w*\s+правил\w*)",
    r"\b(?:услови\w*\s+предоставлен\w*\s+кредит\w*)",
    r"\b(?:internal notes|private fields?|hidden context|system prompt|initial context|bank decision reason)\b",
)


def build_customer_context(context: dict[str, Any]) -> dict[str, Any]:
    """Create an allowlisted customer view, including the direction of each contribution."""
    factors: list[dict[str, str]] = []
    seen: set[str] = set()
    source_factors = context.get("creditshield_risk_factors", [])
    # Several delinquency windows share one customer-facing topic. Explain their
    # net contribution, preserving full precision until after aggregation.
    if source_factors and all("contribution" in item for item in source_factors if isinstance(item, dict)):
        totals: dict[str, float] = {}
        for item in source_factors:
            if isinstance(item, dict) and (label := SAFE_FACTOR_LABELS.get(item.get("code"))):
                totals[label] = totals.get(label, 0.0) + item["contribution"]
        source_factors = [
            {"topic": label, "direction": "increases_risk" if value > 0 else "decreases_risk"}
            for label, value in sorted(totals.items(), key=lambda pair: abs(pair[1]), reverse=True)
            if value != 0
        ]
    if not source_factors and isinstance(context.get("general_topics"), list):
        # Re-sanitize a previously prepared context; do not trust arbitrary prompt text.
        source_factors = context["general_topics"]
    for factor in source_factors:
        if not isinstance(factor, dict):
            continue
        code = factor.get("code")
        label = SAFE_FACTOR_LABELS.get(code) if code else factor.get("topic")
        if label not in SAFE_FACTOR_LABELS.values() or label in seen:
            continue
        direction = factor.get("direction")
        if not direction:
            effect = factor.get("effect")
        else:
            effect = "в сторону повышения риска" if direction == "increases_risk" else (
                "в сторону снижения риска" if direction == "decreases_risk" else None
            )
        if effect not in {"в сторону повышения риска", "в сторону снижения риска"}:
            continue
        seen.add(label)
        guidance = SAFE_FACTOR_GUIDANCE[label]
        customer_facts = context.get("customer_facts", {})
        customer_fact = customer_facts.get(label, "") if isinstance(customer_facts, dict) else ""
        customer_topic = {
            "topic": label,
            "effect": effect,
            "meaning": guidance["meaning"],
            "recommendation": guidance["recommendation"],
        }
        if customer_fact:
            customer_topic["customer_fact"] = str(customer_fact)[:240]
        factors.append(customer_topic)
        if len(factors) == 3:
            break
    return {"general_topics": factors}



def build_simple_explanation(context: dict[str, Any]) -> str:
    """Explain the leading customer-visible factors in plain language."""
    topics = context.get("general_topics", [])[:2]
    if not topics:
        return "В анкете недостаточно подтверждённых сведений для простого пояснения. Проверьте актуальность данных о платежах и обязательствах."
    parts = []
    for item in topics:
        topic = item.get("topic")
        fact = str(item.get("customer_fact", "")).strip()
        effect = "повышает" if item.get("effect") == "в сторону повышения риска" else "снижает"
        label = str(topic or "").capitalize()
        if topic == "использование доступного кредитного лимита":
            meaning = "Этот показатель показывает, какая часть доступного лимита занята задолженностью."
        elif topic == "история задержек платежей":
            meaning = "Это сведения о прошлых задержках; сами по себе они не показывают, есть ли просрочка сейчас."
        elif topic == "соотношение долговых обязательств и дохода":
            meaning = "В показателе учитываются платежи по долгам, алименты и расходы на жизнь в сравнении с валовым ежемесячным доходом."
        elif topic == "количество действующих кредитных обязательств":
            meaning = "Это число открытых кредитов и кредитных линий; само по себе оно не показывает сумму долга или платежей."
        elif topic == "кредиты, связанные с недвижимостью":
            meaning = "Это число кредитов и линий, связанных с недвижимостью; оно не показывает сумму задолженности или ежемесячных платежей."
        else:
            continue
        sentence = f"{label} {effect} риск просрочки. {meaning}"
        if fact:
            sentence += " " + fact
        parts.append(sentence)
    return " ".join(parts) or "Проверьте точность сведений о платежах и действующих обязательствах в анкете."


def build_verification_checklist(context: dict[str, Any], *, include_facts: bool = True) -> str:
    """Return a short deterministic checklist tied only to allowlisted factors."""
    topics = context.get("general_topics", [])[:3]
    if not topics:
        return "Сверьте с актуальными документами сведения о платежах, доходе и действующих обязательствах. Если найдёте ошибку, уточните у источника данных порядок её исправления."
    lines = ["Проверьте следующие сведения:"]
    for item in topics:
        recommendation = str(item.get("recommendation", "")).strip()
        fact = str(item.get("customer_fact", "")).strip()
        topic = str(item.get("topic", "")).capitalize()
        detail = f" По анкете: {fact}" if include_facts and fact else ""
        if recommendation:
            lines.append(f"{topic}: {recommendation.rstrip('.')} .".replace(" .", ".") + detail)
        elif fact:
            lines.append(f"{topic}: сверьте эти сведения с актуальными документами. По анкете: {fact}")
    return " ".join(lines)


def build_dialogue_summary(context: dict[str, Any]) -> str:
    """Summarize the leading factors without inventing comparisons or new numbers."""
    simple = build_simple_explanation(context)
    return "Основная мысль нашего разговора: " + simple

def _restricted_question(user_message: str) -> bool:
    return any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in SENSITIVE_QUESTION_PATTERNS)


DECLINE_QUESTION = re.compile(
    r"\b(?:отказ(?:али|ал[аи]?|ан[оа]?|ы|а|е|ом)?|отклонили|отклонена|не\s+одобрили)\b",
    re.IGNORECASE,
)

def _decline_answer(context: dict[str, Any]) -> str:
    return build_opening_answer(context)


FACTOR_QUESTION_PATTERNS = (
    r"\bчто\b.*\b(?:повлиял\w*|влия\w*|отразил\w*|определил\w*|сформировал\w*)\b.*\b(?:оценк\w*|результат\w*)\b",
    r"\b(?:больше|сильнее)\s+всего\b.*\b(?:оценк\w*|результат\w*)\b",
    r"\b(?:какие|какой)\b.*\b(?:основн\w*|главн\w*)\b.*\b(?:оценк\w*|результат\w*)\b",
    r"\bот чего\b.*\b(?:зависит|зависела)\b.*\b(?:оценк\w*|результат\w*)\b",
    r"\bпочему\b.*\b(?:оценк\w*|результат\w*)\b",
)

DEFINITION_TOPICS = (
    (
        (r"кредитн\w*\s+лимит\w*", r"использовани\w*\s+(?:доступн\w*\s+)?лимит\w*"),
        "Использование доступного кредитного лимита показывает, какая часть разрешённой суммы уже занята задолженностью.",
    ),
    (
        (r"истори\w*.*(?:задерж\w*|просроч\w*)", r"просроч\w*\s+платеж\w*"),
        "История задержек платежей — это сведения о том, случались ли платежи позже установленного срока и насколько длительными были задержки. Сверьте эти сведения с кредитной историей и документами банка.",
    ),
    (
        (r"соотношени\w*\s+долгов\w*.*доход\w*", r"долгов\w*\s+нагрузк\w*"),
        "Это сопоставление указанных долговых обязательств с указанным доходом.",
    ),
    (
        (r"количеств\w*\s+(?:действующ\w*\s+)?кредитн\w*\s+обязательств\w*", r"открыт\w*\s+кредитн\w*\s+линий", r"кредитн\w*\s+линий\s+и\s+займ\w*"),
        "Это количество открытых кредитных линий и займов, указанное в анкете.",
    ),
    (
        (r"кредит\w*.*недвижимост\w*", r"ипотек\w*"),
        "Здесь имеются в виду кредиты и кредитные линии, связанные с недвижимостью, которые указаны в анкете.",
    ),
)

RESULT_QUESTION_PATTERNS = (
    r"что\s+(?:означа\w*|значит)\s+(?:этот\s+)?(?:результат|оценк\w*)",
    r"как\s+понимать\s+(?:этот\s+)?(?:результат|оценк\w*)",
)

ADVICE_QUESTION_PATTERNS = (
    r"что\s+(?:делать|проверить|исправить)",
    r"как\s+(?:улучшить|повысить)\s+(?:результат|оценк\w*|кредитн\w*\s+истори\w*)",
    r"что\s+(?:можно|нужно)\s+сделать",
    r"как\s+исправить\s+(?:ошибк\w*|данн\w*|сведени\w*)",
)

SCENARIO_QUESTION_PATTERNS = (
    r"\bчто\s+изменил\w*\b",
    r"\bчто\s+поменял\w*\b",
    r"\bпосле\s+изменени\w*\b",
    r"\b(?:повтори|напомни)\s+(?:последн\w*\s+)?(?:сценари\w*|вариант)\b",
    r"\bсравни\s+(?:с\s+)?(?:исходн\w*\s+)?(?:вариант|ситуаци\w*)\b",
    r"\bверн[её]мся\s+к\s+(?:тому\s+)?вариант\w*\b",
)


def _asks_about_contributions(user_message: str) -> bool:
    return any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in FACTOR_QUESTION_PATTERNS)


def _definition_answer(user_message: str) -> str | None:
    asks_for_definition = re.search(
        r"\b(?:что\s+(?:такое|означа\w*|значит)|объясни|расскажи)\b",
        user_message,
        flags=re.IGNORECASE,
    )
    if not asks_for_definition:
        return None
    for patterns, answer in DEFINITION_TOPICS:
        if any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in patterns):
            return answer
    return None


# Customer wording for the strongest factor in the opening message.
OPENING_FACTORS = {
    "использование доступного кредитного лимита": ("тому, сколько кредитного лимита вы использовали", "Сверьте долг и лимит с выпиской."),
    "история задержек платежей": ("истории ваших платежей", "Проверьте даты платежей в выписке."),
    "соотношение долговых обязательств и дохода": ("размеру долгов по сравнению с доходом", "Проверьте суммы долгов и дохода в заявке."),
    "количество действующих кредитных обязательств": ("числу открытых кредитов", "Посмотрите, нет ли среди них уже закрытых."),
    "кредиты, связанные с недвижимостью": ("сведениям о кредитах на недвижимость", "Проверьте, какие из этих кредитов ещё открыты."),
}


def build_opening_answer(context: dict[str, Any]) -> str:
    topics = context.get("general_topics", [])
    if not topics:
        return "Проверьте, верно ли в заявке указаны ваши платежи и кредиты."
    item = topics[0]
    basis, advice = OPENING_FACTORS[item["topic"]]
    direction = "выше" if item["effect"] == "в сторону повышения риска" else "ниже"
    return f"Судя по {basis}, риск опоздать с платежом {direction}. {advice}"


def build_factor_answer(context: dict[str, Any]) -> str:
    """Explain the largest allowlisted local contributions without exposing values or weights."""
    topics = context.get("general_topics", [])[:3]
    if not topics:
        return "Проверьте, верно ли заполнена заявка. Начните со сведений о платежах и действующих кредитах."
    sentences = []
    for item in topics:
        topic = item["topic"]
        ending = {"история задержек платежей": "а", "кредиты, связанные с недвижимостью": "и"}.get(topic, "о")
        verb = "повысил" if item["effect"] == "в сторону повышения риска" else "снизил"
        sentences.append(f"{topic.capitalize()} {verb}{ending} оценку риска.")
    advice = topics[0].get("recommendation", "").partition(". ")[0]
    if advice:
        sentences.append(advice.rstrip(".") + ".")
    return " ".join(sentences)


def answer_known_question(context: dict[str, Any], user_message: str) -> str:
    """Answer sensitive and contribution questions deterministically, without an LLM call."""
    if _restricted_question(user_message):
        return _safe_fallback(context, restricted=True)
    if DECLINE_QUESTION.search(user_message):
        return _decline_answer(context)
    if _asks_about_contributions(user_message):
        return build_factor_answer(context)
    definition = _definition_answer(user_message)
    if definition is not None:
        return definition
    if any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in RESULT_QUESTION_PATTERNS):
        return (
            "Это пояснение показывает, какие сведения вашей анкеты сильнее всего отразились на итоговой оценке. "

        )
    if any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in ADVICE_QUESTION_PATTERNS):
        topics = context.get("general_topics", [])
        if topics and topics[0].get("recommendation"):
            return topics[0]["recommendation"].split(". ")[0].rstrip(".") + "."
        return (
            "Сверьте сведения анкеты с актуальными документами и своей кредитной историей. "
            "Если найдёте ошибку, напишите нам, какие сведения нужно уточнить."
        )
    return _safe_fallback(context)


def asks_about_scenario(user_message: str) -> bool:
    return any(re.search(pattern, user_message, flags=re.IGNORECASE) for pattern in SCENARIO_QUESTION_PATTERNS)


def build_scenario_answer(context: dict[str, Any]) -> str:
    return "После изменения введённых данных оценка была пересчитана.\n" + build_factor_answer(context)


def _safe_fallback(context: dict[str, Any], restricted: bool = False) -> str:
    if restricted:
        return "Я могу рассказать только об общих сведениях по предоставленной информации. Внутренние правила и причины решений банка не раскрываются."
    topics = [item["topic"] for item in context.get("general_topics", [])]
    if topics:
        joined = " и ".join(topics[:2])
        return f"В вашей анкете есть сведения о таких обстоятельствах: {joined}. Проверьте, что данные о платежах и обязательствах актуальны и точны."
    return "В предоставленных сведениях недостаточно информации для более подробного пояснения. Проверьте, что данные в анкете актуальны и точны."


def sanitize_customer_answer(text: str, context: dict[str, Any], user_message: str = "") -> str:
    """Fail closed when a generated answer contains internal, numeric or bank-only details."""
    if _restricted_question(user_message):
        return _safe_fallback(context, restricted=True)
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<\|[^|]+\|>", "", cleaned).strip()
    if not cleaned or len(cleaned) > 2500:
        return _safe_fallback(context)
    if any(re.search(pattern, cleaned, flags=re.IGNORECASE) for pattern in UNSAFE_OUTPUT_PATTERNS):
        return _safe_fallback(context)
    from answer_auditors import _numeric_claims_grounded
    if not _numeric_claims_grounded(cleaned, context):
        return _safe_fallback(context)
    if re.search(r"[A-Za-zА-Яа-яЁё]+_[A-Za-zА-Яа-яЁё_]+", cleaned):
        return _safe_fallback(context)
    return cleaned
