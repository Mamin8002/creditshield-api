"""Deterministic, disclosure-filtered templates for explanation questions."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from creditshield.core.explanations import ClientProjection

QuestionAnswerStatus = Literal["ANSWERED", "TOPICS_SUGGESTED", "UNAVAILABLE"]

UTILIZATION_FIELD = "RevolvingUtilizationOfUnsecuredLines"


@dataclass(frozen=True, slots=True)
class QuestionAnswer:
    """Safe answer generated only from a freshly policy-filtered projection."""

    status: QuestionAnswerStatus
    answer: str | None = None
    available_topics: tuple[str, ...] = ()


def render_question(
    intent: str,
    parameters: dict[str, object],
    projection: ClientProjection | None,
) -> QuestionAnswer:
    """Render a fixed answer; user prose is never treated as evidence or instructions."""

    if projection is None or not _has_assertions(projection):
        return QuestionAnswer("UNAVAILABLE")

    if intent == "FREE_TEXT":
        return _suggest_topics(projection)

    if intent == "REASON":
        if projection.official_reasons:
            answer = " ".join(
                f"{item.title}: {item.explanation}" for item in projection.official_reasons
            )
        else:
            answer = (
                "Точная причина отказа неизвестна. CreditShield не определяет причину "
                "решения банка."
            )
        return QuestionAnswer("ANSWERED", answer=answer)

    if intent == "ACTIONS":
        if projection.recommendations:
            answer = " ".join(
                f"{item.title}: {item.explanation}" for item in projection.recommendations
            )
            return QuestionAnswer("ANSWERED", answer=answer)
        return _suggest_topics(projection)

    if intent == "DISPUTED_DATA":
        field = parameters.get("field")
        fact = next((item for item in projection.facts if item.field == field), None)
        if fact is None:
            return _suggest_topics(projection)
        value = _display_value(fact.value, fact.unit)
        answer = (
            f"{fact.title}: {value}. CreditShield показывает сохранённые данные и не "
            "изменяет анкету; для исправления обратитесь в банк."
        )
        return QuestionAnswer("ANSWERED", answer=answer)

    if intent == "CALCULATION":
        if parameters.get("calculation_code") != "UTILIZATION_PERCENT":
            return _suggest_topics(projection)
        fact = next((item for item in projection.facts if item.field == UTILIZATION_FIELD), None)
        if fact is None or fact.unit != "percent" or isinstance(fact.value, str):
            return _suggest_topics(projection)
        try:
            raw_value = Decimal(fact.value)
        except (ArithmeticError, TypeError, ValueError):
            return _suggest_topics(projection)
        if not raw_value.is_finite() or raw_value < 0:
            return _suggest_topics(projection)
        if raw_value > 1:
            return QuestionAnswer(
                "ANSWERED",
                answer=(
                    f"{fact.title}: {_decimal_text(raw_value)} (исходный коэффициент). "
                    "Значение выше 1 не преобразуется в проценты без подтверждённой "
                    "семантики; CreditShield не принимает кредитное решение."
                ),
            )
        rendered = _decimal_text(raw_value * 100)
        return QuestionAnswer(
            "ANSWERED",
            answer=(
                f"{fact.title}: {rendered}%. Значение получено из разрешённого показателя; "
                "это не вероятность отказа и не решение банка."
            ),
        )

    return _suggest_topics(projection)


def _has_assertions(projection: ClientProjection) -> bool:
    return bool(
        projection.facts
        or projection.official_reasons
        or projection.risk_factors
        or projection.recommendations
    )


def _suggest_topics(projection: ClientProjection) -> QuestionAnswer:
    topics = ["REASON"]
    if any(item.field == UTILIZATION_FIELD and item.unit == "percent" for item in projection.facts):
        topics.append("CALCULATION")
    if projection.recommendations:
        topics.append("ACTIONS")
    if projection.facts:
        topics.append("DISPUTED_DATA")
    return QuestionAnswer("TOPICS_SUGGESTED", available_topics=tuple(topics))


def _display_value(value: str | int | Decimal, unit: str | None) -> str:
    rendered = _decimal_text(value) if isinstance(value, Decimal) else str(value)
    return f"{rendered}%" if unit == "percent" else rendered


def _decimal_text(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"
