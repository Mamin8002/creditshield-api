"""Client-owned facts and evidence-bound wording for credit profile consultations."""
from __future__ import annotations

import math
from collections import defaultdict

from chatbot import SAFE_FACTOR_LABELS

LIMIT, DELAY, DEBT, OPEN, HOME = (
    "использование доступного кредитного лимита", "история задержек платежей",
    "соотношение долговых обязательств и дохода", "количество действующих кредитных обязательств",
    "кредиты, связанные с недвижимостью",
)
LATE_CODES = [code for code, label in SAFE_FACTOR_LABELS.items() if label == DELAY]

# General budgeting and repayment guidance, independent of bank-specific eligibility rules.
# https://www.consumerfinance.gov/ask-cfpb/how-do-i-get-and-keep-a-good-credit-score-en-318/
KNOWLEDGE = {
    LIMIT: ("Когда значительная часть доступного кредитного лимита занята, свободной части лимита остаётся меньше. Неиспользованная часть лимита — это доступные заёмные средства, а не личные накопления.",
            "Сверьте остаток задолженности и размер доступного лимита с последней выпиской. При расхождениях уточните сведения у организации, которая их передала.",
            "По мере погашения задолженности неиспользованная часть лимита увеличится, если сам лимит останется прежним."),
    DELAY: ("Задержки определённой длительности могут иметь значение при оценке риска будущих задержек. Историческая запись сама по себе не показывает, есть ли просрочка сейчас.",
            "Сверьте сведения о задержках с кредитной историей. Если запись неточна, уточните у источника данных порядок её исправления.",
            "Отслеживание дат платежей помогает не допускать новых задержек."),
    OPEN: ("У разных договоров могут быть разные даты платежа, поэтому важно учитывать все действующие обязательства. Само количество договоров не показывает сумму задолженности или платежей.",
           "Составьте список открытых договоров с датой и суммой ближайшего платежа. Проверьте, остались ли в списке уже погашенные кредиты.",
           "Так будет видно, в какие недели на выплаты приходится больше всего расходов."),
    HOME: ("Количество кредитов, связанных с недвижимостью, описывает часть структуры обязательств, но не показывает размер задолженности или ежемесячных платежей.",
           "Сложите платежи по действующим договорам и посмотрите, сколько остаётся на обычные расходы.",
           "Это поможет понять, поместится ли ещё один платёж в ваш бюджет."),
    DEBT: ("Чем большую часть дохода занимают платежи по долгам, алименты и расходы на жизнь, тем меньше свободной суммы остаётся на другие расходы.",
           "Проверьте, все ли действующие обязательства и актуальные сведения о доходе указаны правильно.",
           "Так можно увидеть, какая часть дохода уже учитывается в этих расходах."),
}


DECLINE_ACTIONS = {
    LIMIT: "Если бюджет позволяет, погасите часть задолженности по кредитной карте.",
    DELAY: "Если есть непогашенная просрочка, внесите просроченный платёж и настройте напоминания о следующих.",
    DEBT: "По возможности уменьшите текущую задолженность и отложите новые займы.",
    OPEN: "По возможности погасите часть действующих кредитов и отложите новые займы.",
    HOME: "По возможности уменьшите текущую задолженность, прежде чем брать новый кредит.",
}


DECLINE_RATIONALES = {
    LIMIT: "Чем больше лимита уже занято, тем меньше остаётся на непредвиденные расходы.",
    DELAY: "История платежей помогает понять, насколько регулярно удавалось платить по кредитам.",
    DEBT: "Когда платежи и обязательные расходы занимают значительную часть дохода, на новый ежемесячный платёж остаётся меньше.",
    OPEN: "Новый платёж добавится к тем, которые уже нужно вносить каждый месяц.",
    HOME: "Выплаты по кредитам на недвижимость уже занимают часть бюджета, из которого нужно будет платить и по новому кредиту.",
}


DECLINE_ACTION_EFFECTS = {
    LIMIT: "Если лимит останется прежним, после частичного погашения станет доступно больше средств.",
    DELAY: "Оплата уменьшит просроченную задолженность, а своевременные платежи помогут не допускать новых задержек.",
    DEBT: "Меньше обязательных выплат оставляет больше денег на остальные расходы.",
    OPEN: "После полного погашения одного из кредитов его ежемесячный платёж перестанет занимать часть бюджета.",
    HOME: "Если после погашения ежемесячные выплаты снизятся, в бюджете останется больше места для нового платежа.",
}


def payment_history_fact(features):
    count = sum(features.get(code) or 0 for code in LATE_CODES if features.get(code) not in (96, 98))
    if count > 1:
        return "У вас были просрочки по кредитам"
    if count == 1:
        return "У вас была просрочка по кредиту"
    return None


def decline_factor(fact, features):
    """Describe the known circumstance without disclosing values or inventing severity."""
    topic = fact["topic"]
    if topic == DELAY:
        return payment_history_fact(features)
    if topic == LIMIT:
        used = features.get("RevolvingUtilizationOfUnsecuredLines") or 0
        if used > .5:
            return "Вы использовали большую часть кредитного лимита"
        if used > 0:
            return "Часть вашего кредитного лимита уже занята"
    if topic == OPEN and (features.get("NumberOfOpenCreditLinesAndLoans") or 0) > 1:
        return "У вас уже есть несколько действующих кредитов и кредитных линий"
    if topic == HOME and (features.get("NumberRealEstateLoansOrLines") or 0) > 0:
        return "У вас есть действующие кредиты на недвижимость"
    if topic == DEBT and (features.get("DebtRatio") or 0) >= 1:
        return "У вас значительная нагрузка на ежемесячный доход"
    return None


def percent(value):
    return f"{100 * value:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def profile_facts(features, prediction):
    # Model factor values are taken from the post-cleaning, post-clipping frame
    # used by predict()/SHAP. Never render raw values that the model did not see.
    effective_features = dict(features)
    clipped_features: set[str] = set()
    for factor in prediction.get("risk_factors", []):
        code = factor.get("code")
        if not code or "value" not in factor:
            continue
        raw_value = features.get(code)
        model_value = factor.get("value")
        if raw_value is None and model_value is not None:
            clipped_features.add(code)  # imputed/recovered values are not customer facts
        elif raw_value is not None and model_value is not None:
            try:
                if float(raw_value) != float(model_value):
                    clipped_features.add(code)
            except (TypeError, ValueError):
                clipped_features.add(code)
        effective_features[code] = model_value

    weights = defaultdict(float)
    for factor in prediction["risk_factors"]:
        label = SAFE_FACTOR_LABELS.get(factor["code"])
        if label:
            weight = factor.get("contribution")
            if weight is None:
                sign = {"increases_risk": 1, "decreases_risk": -1}.get(factor["direction"], 0)
                weight = sign * factor["importance_pct"]
            weights[label] += weight
    values = {}
    safe_values = {}
    generation_hints = {}
    for code, label in SAFE_FACTOR_LABELS.items():
        value = effective_features.get(code)
        if value is None or label == DELAY:
            continue
        if label == LIMIT:
            if "RevolvingUtilizationOfUnsecuredLines" in clipped_features:
                values[label] = "Проверьте, правильно ли указана доля использованного кредитного лимита."
            else:
                used = percent(value)
                unused = f" Свободная часть составляет {percent(1 - value)}." if 0 <= value <= 1 else ""
                values[label] = f"Вы использовали {used} кредитного лимита." + unused
                if value >= .9:
                    generation_hints[label] = "Почти весь доступный лимит уже занят, свободной части осталось мало."
                elif value > .5:
                    generation_hints[label] = "Занята большая часть доступного лимита; свободная часть меньше использованной."
                elif value < .5:
                    generation_hints[label] = "Использована меньшая часть доступного лимита; большая часть остаётся свободной."
                else:
                    generation_hints[label] = "Использованная и свободная части лимита примерно равны."
            safe_values[label] = values[label]
        elif label == DEBT:
            if "DebtRatio" in clipped_features:
                values[label] = "Проверьте, правильно ли указаны расходы и доход, использованные для этого соотношения."
            else:
                values[label] = (
                    f"Платежи по долгам, алименты и расходы на жизнь вместе "
                    f"соответствуют {percent(value)} ежемесячного дохода."
                )
            safe_values[label] = values[label]
            generation_hints[label] = "Этот показатель охватывает платежи по долгам, алименты и расходы на жизнь, сопоставленные с валовым доходом."
        elif label == OPEN:
            values[label] = (
                "Проверьте, правильно ли указано количество открытых кредитов и кредитных линий."
                if "NumberOfOpenCreditLinesAndLoans" in clipped_features
                else f"Открытых кредитов и кредитных линий в анкете — {int(value)}."
            )
            safe_values[label] = values[label]
            generation_hints[label] = "Само количество открытых договоров не показывает общую сумму задолженности или платежей."
        else:
            values[label] = (
                "Проверьте, правильно ли указано количество кредитов, связанных с недвижимостью."
                if "NumberRealEstateLoansOrLines" in clipped_features
                else f"Кредитов и кредитных линий на недвижимость в анкете — {int(value)}."
            )
            safe_values[label] = values[label]
            generation_hints[label] = "Количество таких договоров не показывает размер долга или ежемесячных платежей."
    late_periods = [
        ("NumberOfTime30-59DaysPastDueNotWorse", "30–59 дней"),
        ("NumberOfTime60-89DaysPastDueNotWorse", "60–89 дней"),
        ("NumberOfTimes90DaysLate", "90 дней и более"),
    ]
    known = []
    recorded = []
    for code, label in late_periods:
        value = effective_features.get(code)
        if value is None or value in (96, 98):
            continue
        known.append(value)
        if value > 0:
            count = int(value)
            noun = "случай" if count == 1 else "случая" if count in (2, 3, 4) else "случаев"
            recorded.append(f"{count} {noun} задержки на {label}")
    if recorded:
        values[DELAY] = "В анкете отмечено: " + "; ".join(recorded) + "."
        safe_values[DELAY] = values[DELAY]
        generation_hints[DELAY] = "Это сведения о прошлых задержках; сама запись не говорит о наличии просрочки сейчас."
    elif len(known) == len(late_periods):
        values[DELAY] = "В анкете не отмечено случаев задержки платежей на 30 дней и более."
        safe_values[DELAY] = values[DELAY]
        generation_hints[DELAY] = "В анкете не отмечены длительные задержки; это не доказывает отсутствие более коротких задержек."
    ranked = sorted(weights, key=lambda label: -abs(weights[label]))
    return [{"topic": label, "fact": values[label], "customer_fact": safe_values.get(label, ""),
             "generation_hint": generation_hints.get(label, KNOWLEDGE[label][0]),
             "direction": "up" if weights[label] > 0 else "down"}
            for label in ranked if label in values and math.isfinite(weights[label]) and weights[label]]


def lead_factor(facts):
    return next((f for f in facts if f["direction"] == "up"), facts[0] if facts else None)


def positive_factor(facts, primary):
    candidates = [f for f in facts if f["direction"] == "down" and f != primary]
    return next((f for f in candidates if f["topic"] == DELAY and "не было" in f["fact"]),
                candidates[0] if candidates else None)


FACTOR_SUBJECTS = {
    LIMIT: "Использование доступного кредитного лимита",
    DELAY: "История задержек платежей",
    DEBT: "Соотношение долговых обязательств и дохода",
    OPEN: "Количество действующих кредитных обязательств",
    HOME: "Кредиты, связанные с недвижимостью",
}


def _fallback_narrative(factors):
    paragraphs = []
    for item in factors:
        topic = item["topic"]
        subject = FACTOR_SUBJECTS.get(topic, topic.capitalize())
        customer_fact = str(item.get("customer_fact") or item.get("fact") or "").strip()
        detail = f" {customer_fact}" if customer_fact else ""
        if topic == DELAY:
            # The existence/absence of historical late-payment records is a
            # customer fact. The SHAP sign is a separate model contribution;
            # never phrase the category itself as if late payments were useful.
            effect = "более низкой" if item["direction"] == "down" else "более высокой"
            paragraphs.append(
                f"{customer_fact} По расчёту для этой анкеты вклад показателя «{subject.lower()}» "
                f"связан с {effect} оценкой риска. Это не означает, что задержки платежей полезны."
            )
            continue
        if topic == HOME:
            verb = "повышают" if item["direction"] == "up" else "снижают"
        else:
            verb = "повышает" if item["direction"] == "up" else "снижает"
        meaning = KNOWLEDGE[topic][0]
        paragraphs.append(f"{subject} {verb} риск просрочки.{detail} {meaning}")
    return " ".join(paragraphs)


def consult(facts, reasons, narrator=None, previous="", mode="full"):
    if not facts:
        if reasons:
            return "\n\n".join(r["explanation"] for r in reasons)
        return "В предоставленных сведениях недостаточно факторов, чтобы дать предметное пояснение."

    primary = lead_factor(facts)
    if mode == "positive":
        primary = next((f for f in facts if f["direction"] == "down"), None)
        if not primary:
            return "Среди доступных сведений не удалось выделить фактор, который снижает оценку риска."
        selected = [primary]
    elif mode == "why":
        selected = [primary]
    else:
        # A single leading factor keeps the first client answer focused and
        # avoids confusing multi-section output from the small local model.
        # Follow-up questions can explore additional factors separately.
        selected = [primary]

    why, action, outlook = KNOWLEDGE[primary["topic"]]
    if primary["direction"] == "down" and primary["topic"] == LIMIT:
        action = "Сохраняйте в бюджете сумму для ближайшего платежа."

    if mode == "action":
        return action + " " + outlook

    evidence = {
        "mode": mode,
        "factors": [{
            "topic": item["topic"],
            "direction": item["direction"],
            "meaning": item.get("generation_hint") or KNOWLEDGE[item["topic"]][0],
            # Keep only qualitative facts here. Never ask the language model to
            # reproduce raw amounts, percentages, income or private identifiers.
            "customer_fact": item.get("customer_fact") or item.get("fact", ""),
        } for item in selected],
    }

    generated = None
    # Keep the first explanation deterministic: its factor, direction, fact
    # and recommended check must all refer to the same audited SHAP category.
    # The language model remains available for follow-up turns, behind audits.
    if mode != "full" and narrator is not None and hasattr(narrator, "compose"):
        generated = narrator.compose(evidence, previous)
    narrative = generated or _fallback_narrative(selected)

    paragraphs = [r["explanation"] for r in reasons]
    paragraphs.append(narrative)
    if mode != "why":
        paragraphs.append(action)
    if not reasons and mode in {"full", "positive"}:
        paragraphs.append(
            "По этим данным установить точную причину решения нельзя: её может подтвердить только банк. "
            "Проверьте, правильно ли заполнены сведения, относящиеся к названному показателю."
        )
    return "\n\n".join(paragraphs)
