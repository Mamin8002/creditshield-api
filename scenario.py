"""Conservative parsing and calculation of hypothetical credit scenarios.

Only infer a change when the required financial inputs are known. A scenario
always works on a copy of the baseline; no customer facts are silently changed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


@dataclass(frozen=True)
class ScenarioParse:
    changes: dict[str, float] = field(default_factory=dict)
    clarification: str | None = None
    scope_note: str | None = None
    pending_feature: str | None = None


def _number(raw: str) -> float | None:
    normalized = raw.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        value = float(normalized)
    except ValueError:
        return None
    return value if value >= 0 else None


def _money_value(text: str) -> float | None:
    """Parse explicit money amount, including colloquial '12 тысяч'."""
    match = re.search(
        r"(?<!\w)(\d[\d\s\u00a0]*(?:[.,]\d+)?)\s*(тысяч(?:и|а)?|тыс\.?|"
        r"миллион(?:а|ов)?|млн\.?)?(?!\w)",
        text.casefold(),
    )
    if not match:
        return None
    value = _number(match.group(1))
    if value is None:
        return None
    unit = (match.group(2) or "").replace(".", "")
    if unit.startswith(("тыс", "тысяч")):
        value *= 1_000
    elif unit.startswith(("млн", "миллион")):
        value *= 1_000_000
    return value


def _target_value(text: str) -> float | None:
    match = re.search(
        r"(?:до|составит|будет|станет|равн\w*|на\s+уровн\w*|только)\s*"
        r"([0-9][0-9\s\u00a0]*(?:[.,][0-9]+)?)",
        text,
        re.IGNORECASE,
    )
    if match:
        value = _number(match.group(1))
        if value is not None:
            tail = text[match.end():match.end() + 14].casefold()
            if re.match(r"\s*(?:тыс|тысяч)", tail):
                value *= 1_000
            elif re.match(r"\s*(?:млн|миллион)", tail):
                value *= 1_000_000
        return value
    return None


def resolve_pending_scenario(
    message: str,
    baseline: dict[str, Any],
    pending_feature: str,
) -> ScenarioParse:
    """Resolve a short follow-up using the exact clarification previously asked."""
    text = " ".join((message or "").casefold().split())
    if not text:
        return ScenarioParse(clarification="Уточните, пожалуйста, значение для этого варианта.")
    amount = _money_value(text)

    if pending_feature == "close_credit_payment":
        if amount is None:
            return ScenarioParse(
                clarification="Укажите ежемесячный платёж по закрываемому кредиту числом, например «12 тысяч».",
                pending_feature=pending_feature,
            )
        income = baseline.get("MonthlyIncome")
        debt_ratio = baseline.get("DebtRatio")
        open_lines = baseline.get("NumberOfOpenCreditLinesAndLoans")
        if income is None or float(income) <= 0 or debt_ratio is None or open_lines is None:
            return ScenarioParse(
                clarification=(
                    "Для точного пересчёта не хватает исходного ежемесячного дохода или показателя расходов. "
                    "Проверьте эти сведения в анкете."
                )
            )
        share = amount / float(income)
        next_ratio = float(debt_ratio) - share
        if next_ratio < 0:
            return ScenarioParse(
                clarification=(
                    "Указанный платёж превышает общие расходы, отражённые в анкете. "
                    "Проверьте сумму платежа и доход, затем уточните их."
                ),
                pending_feature=pending_feature,
            )
        if amount <= 0:
            return ScenarioParse(
                clarification="Платёж должен быть больше нуля. Укажите ежемесячную сумму по кредиту.",
                pending_feature=pending_feature,
            )
        amount_display = f"{amount:,.0f}".replace(",", " ")
        return ScenarioParse(
            changes={
                "NumberOfOpenCreditLinesAndLoans": max(0.0, float(open_lines) - 1.0),
                "DebtRatio": next_ratio,
            },
            scope_note=(
                f"Учтено, что после закрытия одного кредита число открытых кредитов уменьшится на один, "
                f"а ежемесячные расходы по нему на сумму {amount_display}. "
                "Доход и другие расходы оставлены без изменений. Расчёт верен при условии, "
                "что указанный платёж входит в показатель DebtRatio и выражен в той же денежной единице, что доход."
            ),
        )

    if pending_feature == "new_income":
        has_scale_unit = bool(re.search(r"тысяч|тыс\.?|миллион|млн", text))
        baseline_income = baseline.get("MonthlyIncome")
        if (amount is not None and not has_scale_unit and baseline_income is not None
                and float(baseline_income) >= 1_000 and amount <= 1_000):
            return ScenarioParse(
                clarification="Уточните единицу: вы имеете в виду эту сумму или, например, 50 тысяч в денежных единицах анкеты?",
                pending_feature=pending_feature,
            )
        if amount is None or amount <= 0:
            return ScenarioParse(
                clarification="Укажите новый ежемесячный доход числом, например «100 тысяч».",
                pending_feature=pending_feature,
            )
        return ScenarioParse(
            changes={"MonthlyIncome": amount},
            scope_note="Изменено только указанное значение ежемесячного дохода; валюта и единица исходной анкеты сохранены.",
        )

    if pending_feature == "new_utilization":
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", text)
        value = _number(match.group(1)) if match else None
        if value is None or value > 100:
            return ScenarioParse(
                clarification="Укажите новую долю использованного кредитного лимита в процентах, от 0 до 100.",
                pending_feature=pending_feature,
            )
        return ScenarioParse(changes={"RevolvingUtilizationOfUnsecuredLines": value / 100.0})

    if pending_feature == "reduce_monthly_payment":
        if amount is None or amount <= 0:
            return ScenarioParse(
                clarification="Укажите, на сколько уменьшится ежемесячный платёж, числом, например «6 тысяч».",
                pending_feature=pending_feature,
            )
        income = baseline.get("MonthlyIncome")
        ratio = baseline.get("DebtRatio")
        if income is None or float(income) <= 0 or ratio is None:
            return ScenarioParse(clarification="В исходной анкете недостаточно данных о доходе или расходах для точного пересчёта.")
        next_ratio = float(ratio) - amount / float(income)
        if next_ratio < 0:
            return ScenarioParse(
                clarification="Указанное уменьшение больше совокупного показателя расходов в анкете. Проверьте сумму.",
                pending_feature=pending_feature,
            )
        return ScenarioParse(
            changes={"DebtRatio": next_ratio},
            scope_note=(
                f"Ежемесячный платёж уменьшен на {amount:,.2f} в денежных единицах исходных данных. "
                "Расчёт предполагает, что это уменьшение входит в DebtRatio; остальные расходы сохранены."
            ),
        )

    if pending_feature == "new_open_credit_count":
        match = re.search(r"(?<!\w)(\d+)(?!\w)", text)
        value = _number(match.group(1)) if match else None
        if value is None or not value.is_integer():
            return ScenarioParse(
                clarification="Укажите целое количество открытых кредитов и кредитных линий.",
                pending_feature=pending_feature,
            )
        return ScenarioParse(changes={"NumberOfOpenCreditLinesAndLoans": value})

    return ScenarioParse(clarification="Не удалось однозначно определить изменение. Уточните конкретное значение.")


def parse_scenario_message(message: str, baseline: dict[str, Any]) -> ScenarioParse:
    """Infer high-confidence scenario intent; ask one useful clarification otherwise."""
    text = " ".join((message or "").casefold().split())
    if not text:
        return ScenarioParse()
    scenario_intent = bool(re.search(
        r"\b(?:а\s+если|если\s+я|если\s+бы|предположим|допустим|представим|"
        r"что\s+будет,?\s+если|при\s+условии)\b",
        text,
    )) or bool(re.search(r"\b(?:закрою|закрыть|погашу|погасить)\b.{0,55}\b(?:кредит|займ|карту|долг)\b", text))
    if not scenario_intent:
        return ScenarioParse()

    # Closing one loan changes both the count of open accounts and (when
    # supplied) the aggregate monthly expense ratio. Ask for the payment first.
    closes_one_credit = bool(re.search(
        r"\b(?:закрою|закрыть|закрываю|погашу|погасить|досрочно\s+закрою)\b"
        r".{0,55}\b(?:один|одну|одного)\b.{0,30}\b(?:кредит\w*|займ\w*|договор\w*|кредитн\w*\s+карт\w*)\b|"
        r"\b(?:закрою|закрыть|закрываю)\s+один\s+кредит\b",
        text,
    ))
    if closes_one_credit:
        current = baseline.get("NumberOfOpenCreditLinesAndLoans")
        if current is None or float(current) < 1:
            return ScenarioParse(clarification="В исходной анкете не указано открытых кредитов, которые можно было бы убрать из этого варианта.")
        return ScenarioParse(
            clarification="Сколько вы ежемесячно платите по этому кредиту? Так я смогу учесть и закрытие договора, и изменение общей нагрузки.",
            pending_feature="close_credit_payment",
        )

    if re.search(r"\b(?:кредитн\w*\s+карт\w*|кредитн\w*\s+лимит\w*|долг\w*\s+по\s+карт\w*|по\s+карт\w*)\b", text) and re.search(
        r"\b(?:закрою|закрыть|погашу|погасить|уменьшу|снижу|половин\w*|част\w*)\b", text
    ):
        return ScenarioParse(
            clarification=(
                "Чтобы корректно пересчитать закрытие карты или погашение долга, нужны остаток долга и общий доступный лимит. "
                "Также уточните, каким станет использование лимита после изменения."
            ),
            pending_feature="new_utilization",
        )

    if re.search(r"\b(?:половин\w*|частичн\w*|часть|погашу|погасить)\b.{0,40}\b(?:долг\w*|задолженност\w*|кредит\w*)\b", text):
        return ScenarioParse(
            clarification=(
                "На сколько уменьшится ежемесячный платёж после частичного погашения? "
                "По одной сумме погашения нельзя определить новый платёж без срока и условий кредита."
            ),
            pending_feature="reduce_monthly_payment",
        )



    if re.search(r"\b(?:доход|заработ\w*|получать|зарплат\w*)\b", text):
        value = _target_value(text) or _money_value(text)
        if value is not None and value > 0:
            return ScenarioParse(
                changes={"MonthlyIncome": value},
                scope_note="Изменено только указанное значение ежемесячного дохода; валюта и остальные сведения сохранены как в исходной анкете.",
            )
        increase = re.search(r"\b(?:увелич\w*|выраст\w*|повыс\w*)\b.{0,30}\bна\s+(\d+(?:[.,]\d+)?)\s*%", text)
        if increase:
            current = baseline.get("MonthlyIncome")
            percent = _number(increase.group(1))
            if current is not None and percent is not None:
                return ScenarioParse(
                    changes={"MonthlyIncome": float(current) * (1 + percent / 100)},
                    scope_note="Доход увеличен на указанный процент; остальные значения сохранены без изменений.",
                )
        return ScenarioParse(
            clarification="Каким будет новый ежемесячный доход? Укажите сумму, например «100 тысяч», в той же денежной единице, что и в анкете.",
            pending_feature="new_income",
        )

    if re.search(r"\b(?:лимит|использован\w*|занят\w*\s+част\w*)\b", text):
        value = _target_value(text)
        has_percent = bool(re.search(r"\d[\d\s\u00a0]*(?:[.,]\d+)?\s*%", text))
        if value is not None and has_percent and value <= 100:
            return ScenarioParse(changes={"RevolvingUtilizationOfUnsecuredLines": value / 100.0})
        return ScenarioParse(
            clarification="Какую долю доступного кредитного лимита вы хотите проверить? Укажите её в процентах.",
            pending_feature="new_utilization",
        )

    if re.search(r"\b(?:через\s+месяц|через\s+\d+\s+месяц|через\s+год|позже|в\s+будущем)\b", text):
        return ScenarioParse(
            clarification=(
                "Будущий срок сам по себе не даёт оснований пересчитать показатели. "
                "Какие именно суммы или обязательства изменятся к этому времени?"
            )
        )

    return ScenarioParse(
        clarification=(
            "Чтобы рассчитать этот вариант, нужно уточнить конкретное изменение: например, новый доход, "
            "долю использованного лимита или количество открытых кредитов."
        )
    )
