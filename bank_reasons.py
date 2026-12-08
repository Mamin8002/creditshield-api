from __future__ import annotations

import re
from typing import Any

from chatbot import build_opening_answer
from schemas import BankReasonCode


# These are partner-neutral customer-facing categories, not a bank's private
# reason codes. Each participating bank must map only reasons approved for
# customer disclosure to one of these categories before calling /bank/explain.
BANK_REASON_CATALOG: dict[BankReasonCode, dict[str, str]] = {
    BankReasonCode.PAYMENT_HISTORY: {
        "title": "История платежей",
        "explanation": "На решение повлияло то, насколько своевременно вы вносили платежи.",
        "recommendation": "Если есть непогашенные просрочки, внесите просроченные платежи и настройте напоминания о следующих.",
    },
    BankReasonCode.CREDIT_UTILIZATION: {
        "title": "Использование кредитного лимита",
        "explanation": "На решение повлияло то, какая часть кредитного лимита уже использована.",
        "recommendation": "Погасите часть задолженности по кредитной карте, если ваш бюджет это позволяет.",
    },
    BankReasonCode.DEBT_BURDEN: {
        "title": "Долговые обязательства и доход",
        "explanation": "На решение повлияло соотношение действующих долговых обязательств и дохода.",
        "recommendation": "По возможности уменьшите текущую задолженность и отложите новые займы.",
    },
    BankReasonCode.INCOME_VERIFICATION: {
        "title": "Подтверждение дохода",
        "explanation": "На решение повлияло подтверждение дохода.",
        "recommendation": "При повторной заявке приложите подтверждение регулярного дохода, которое принимает банк.",
    },
    BankReasonCode.ACTIVE_CREDIT_COMMITMENTS: {
        "title": "Действующие кредитные обязательства",
        "explanation": "На решение повлияли действующие кредиты и займы.",
        "recommendation": "По возможности погасите часть текущих кредитов и отложите новые займы.",
    },
    BankReasonCode.CREDIT_HISTORY_COMPLETENESS: {
        "title": "Полнота кредитной истории",
        "explanation": "На решение повлияла полнота сведений кредитной истории.",
        "recommendation": "Продолжайте вносить платежи по действующим кредитам вовремя.",
    },
    BankReasonCode.APPLICATION_DATA: {
        "title": "Сведения в заявке",
        "explanation": "На решение повлияли сведения в кредитной заявке.",
        "recommendation": "Если подадите заявку снова, приложите сведения, которые банк запросил для её рассмотрения.",
    },
}


BANK_REASON_RATIONALES = {
    BankReasonCode.PAYMENT_HISTORY: "История платежей помогает понять, насколько регулярно удавалось платить по кредитам.",
    BankReasonCode.CREDIT_UTILIZATION: "Чем больше лимита уже занято, тем меньше остаётся на непредвиденные расходы.",
    BankReasonCode.DEBT_BURDEN: "Чем больше дохода уже уходит на выплаты, тем меньше остаётся на новый ежемесячный платёж.",
    BankReasonCode.INCOME_VERIFICATION: "Сведения о регулярном доходе помогают понять, посилен ли ежемесячный платёж.",
    BankReasonCode.ACTIVE_CREDIT_COMMITMENTS: "Новый платёж добавится к расходам по кредитам, которые уже действуют.",
    BankReasonCode.CREDIT_HISTORY_COMPLETENESS: "Из кредитной истории видно, как долго и насколько регулярно вносились платежи.",
}


def bank_reason_rationale(reason: dict[str, str]) -> str:
    return next((
        rationale for code, rationale in BANK_REASON_RATIONALES.items()
        if BANK_REASON_CATALOG[code]["title"] == reason["title"]
    ), "")


def get_customer_bank_reasons(reason_codes: list[BankReasonCode]) -> list[dict[str, str]]:
    """Return only fixed, customer-approved wording; never forward partner codes."""
    return [dict(BANK_REASON_CATALOG[code]) for code in reason_codes]


def refresh_customer_bank_reasons(stored_reasons: list[dict[str, str]]) -> list[dict[str, str]]:
    """Use current wording when resuming dialogs saved with older catalog text."""
    by_title = {item["title"]: item for item in BANK_REASON_CATALOG.values()}
    return [dict(by_title[item["title"]]) for item in stored_reasons if item.get("title") in by_title]


def build_combined_explanation(
    customer_context: dict[str, Any],
    official_reasons: list[dict[str, str]],
) -> str:
    if len(official_reasons) == 1:
        reason = official_reasons[0]
        return f"{reason['explanation']} {reason['recommendation']}"
    if official_reasons:
        topics = ", ".join(item["title"].lower() for item in official_reasons)
        return f"При рассмотрении заявки учитывались следующие сведения: {topics}. {official_reasons[0]['recommendation']}"
    return build_opening_answer(customer_context)


def answer_from_bank_reasons(
    official_reasons: list[dict[str, str]],
    user_message: str,
) -> str | None:
    """Answer decline-cause questions from bank-confirmed, allowlisted categories."""
    if not official_reasons:
        return None
    normalized = user_message.casefold()
    asks_for_action = bool(re.search(
        r"что\s+(?:(?:можно|нужно)\s+)?(?:сделать|делать|проверить|исправить)|как\s+(?:исправить|проверить)",
        normalized,
    ))
    asks_about_reason = bool(re.search(r"отказ|отклон|не\s+одобри|причин\w*|решени\w*\s+банк|^почему[?!. ]*$", normalized))
    if not (asks_about_reason or asks_for_action):
        return None
    if asks_for_action:
        return "\n".join(item["recommendation"] for item in official_reasons)
    return build_combined_explanation({}, official_reasons)
