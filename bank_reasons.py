from __future__ import annotations

import re
from typing import Any

from schemas import BankReasonCode


# These are partner-neutral customer-facing categories, not a bank's private
# reason codes. Each participating bank must map only reasons approved for
# customer disclosure to one of these categories before calling /bank/explain.
BANK_REASON_CATALOG: dict[BankReasonCode, dict[str, str]] = {
    BankReasonCode.PAYMENT_HISTORY: {
        "title": "История платежей",
        "explanation": "В банке учитывали сведения о том, насколько своевременно вносились платежи.",
        "recommendation": "Сверьте записи о платежах в кредитной истории с собственными документами.",
    },
    BankReasonCode.CREDIT_UTILIZATION: {
        "title": "Использование кредитного лимита",
        "explanation": "При рассмотрении заявки учитывали, какая часть доступного кредитного лимита уже использована.",
        "recommendation": "Проверьте, правильно ли отражены доступные лимиты и текущие задолженности.",
    },
    BankReasonCode.DEBT_BURDEN: {
        "title": "Долговые обязательства и доход",
        "explanation": "При рассмотрении заявки учитывали соотношение действующих долговых обязательств и дохода.",
        "recommendation": "Проверьте актуальность сведений о доходе и действующих обязательствах.",
    },
    BankReasonCode.INCOME_VERIFICATION: {
        "title": "Подтверждение дохода",
        "explanation": "В банке возникли вопросы к подтверждению указанных в заявке сведений о доходе.",
        "recommendation": "Уточните у банка, какие документы или сведения о доходе требуется проверить.",
    },
    BankReasonCode.ACTIVE_CREDIT_COMMITMENTS: {
        "title": "Действующие кредитные обязательства",
        "explanation": "При рассмотрении учитывали сведения об открытых кредитах и займах.",
        "recommendation": "Проверьте, правильно ли указаны действующие кредиты и закрытые обязательства.",
    },
    BankReasonCode.CREDIT_HISTORY_COMPLETENESS: {
        "title": "Полнота кредитной истории",
        "explanation": "При рассмотрении учитывали полноту и актуальность сведений кредитной истории.",
        "recommendation": "Сверьте кредитную историю и при обнаружении ошибок обратитесь к организации — источнику данных.",
    },
    BankReasonCode.APPLICATION_DATA: {
        "title": "Сведения в заявке",
        "explanation": "При рассмотрении учитывали сведения, указанные в кредитной заявке.",
        "recommendation": "Проверьте анкетные данные и при необходимости уточните их у банка.",
    },
}


def get_customer_bank_reasons(reason_codes: list[BankReasonCode]) -> list[dict[str, str]]:
    """Return only fixed, customer-approved wording; never forward partner codes."""
    return [dict(BANK_REASON_CATALOG[code]) for code in reason_codes]


def build_combined_explanation(
    customer_context: dict[str, Any],
    official_reasons: list[dict[str, str]],
) -> str:
    sections: list[str] = []
    if official_reasons:
        lines = ["В официальном сообщении банка указаны следующие обстоятельства:"]
        lines.extend(f"• {item['explanation']}" for item in official_reasons)
        sections.append("\n".join(lines))
    else:
        sections.append(
            "Банк не передал официальное пояснение к своему решению. Поэтому я не могу достоверно сказать, "
            "что именно стало основанием отказа."
        )

    topics = customer_context.get("general_topics", [])
    if topics:
        lines = ["В вашей анкете особенно выделились следующие обстоятельства:"]
        for item in topics:
            title = item["topic"]
            effect = item["effect"]
            effect_text = "повысил оценку риска" if effect == "в сторону повышения риска" else "снизил оценку риска"
            lines.append(f"• {title[:1].upper() + title[1:]} — {effect_text}. {item.get('meaning', '')} {item.get('recommendation', '')}".strip())
        sections.append("\n".join(lines))
    else:
        sections.append("По предоставленным данным не удалось выделить отдельные обстоятельства, которые можно было бы надёжно пояснить.")

    sections.append(
        "Это описание сведений вашей анкеты, а не подтверждение того, что именно стало основанием решения банка. "
        "За официальным пояснением решения обратитесь непосредственно в банк."
    )
    return "\n\n".join(sections)


def answer_from_bank_reasons(
    official_reasons: list[dict[str, str]],
    user_message: str,
) -> str | None:
    """Answer decline-cause questions from bank-confirmed, allowlisted categories."""
    if not official_reasons:
        return None
    normalized = user_message.casefold()
    asks_about_reason = bool(re.search(
        r"отказ|отклони|не\s+одобри|причин\w*|решени\w*\s+банк|что\s+(?:делать|можно\s+сделать)",
        normalized,
    ))
    if not asks_about_reason:
        return None
    asks_for_action = bool(re.search(r"что\s+(?:делать|можно\s+сделать)|как\s+(?:исправить|проверить)", normalized))
    if asks_for_action:
        lines = ["В сообщении банка указаны следующие обстоятельства. Вот что можно проверить:"]
        lines.extend(f"• {item['recommendation']}" for item in official_reasons)
        lines.append("Порядок дальнейшего рассмотрения заявки уточните непосредственно в банке.")
    else:
        lines = ["В официальном сообщении банка указано:"]
        lines.extend(f"• {item['explanation']}" for item in official_reasons)
    return "\n".join(lines)

