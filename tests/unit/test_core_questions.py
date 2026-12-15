from dataclasses import replace
from decimal import Decimal

from creditshield.core.explanations import (
    ClientCapabilities,
    ClientProjection,
    ExplanationMode,
    ExplanationStatus,
    FactProjection,
    ModelApplicability,
)
from creditshield.core.questions import render_question


def _projection() -> ClientProjection:
    return ClientProjection(
        status=ExplanationStatus.COMPLETED,
        mode=ExplanationMode.FACTS_ONLY,
        official_reasons=(),
        official_reason_status="UNAVAILABLE",
        risk_factors=(),
        facts=(
            FactProjection(
                field="RevolvingUtilizationOfUnsecuredLines",
                value=Decimal("0.94"),
                unit="percent",
                title="Использование кредитного лимита",
                explanation="Показатель из подтверждённых данных банка.",
            ),
            FactProjection(
                field="MonthlyIncome",
                value=Decimal("50000"),
                unit="currency_unit_unspecified",
                title="Месячный доход",
                explanation="Значение из подтверждённых данных банка.",
            ),
        ),
        model_status="NOT_APPLICABLE",
        model_applicability=ModelApplicability.NOT_APPLICABLE,
        summary="Синтетическое объяснение.",
        recommendations=(),
        capabilities=ClientCapabilities(risk_simulation=False, bank_decision_simulation=False),
    )


def test_reason_intent_never_infers_a_bank_reason_from_facts() -> None:
    answer = render_question("REASON", {}, _projection())
    assert answer.status == "ANSWERED"
    assert answer.answer == (
        "Точная причина отказа неизвестна. CreditShield не определяет причину решения банка."
    )


def test_calculation_uses_only_the_allowlisted_verified_utilization_fact() -> None:
    answer = render_question(
        "CALCULATION", {"calculation_code": "UTILIZATION_PERCENT"}, _projection()
    )
    assert answer.status == "ANSWERED"
    assert "94%" in (answer.answer or "")
    assert "не вероятность отказа" in (answer.answer or "")


def test_disputed_data_returns_only_the_matching_verified_fact() -> None:
    answer = render_question("DISPUTED_DATA", {"field": "MonthlyIncome"}, _projection())
    assert answer.status == "ANSWERED"
    assert "Месячный доход: 50000" in (answer.answer or "")
    assert "обратитесь в банк" in (answer.answer or "")


def test_unrecognized_question_suggests_only_fixed_supported_intents() -> None:
    answer = render_question("FREE_TEXT", {}, _projection())
    assert answer.status == "TOPICS_SUGGESTED"
    assert answer.available_topics == ("REASON", "CALCULATION", "DISPUTED_DATA")
    assert answer.answer is None


def test_unknown_or_empty_projection_never_generates_a_claim() -> None:
    assert render_question("CALCULATION", {"calculation_code": "OTHER"}, _projection()).status == (
        "TOPICS_SUGGESTED"
    )
    assert render_question("REASON", {}, None).status == "UNAVAILABLE"


def test_large_utilization_ratio_is_not_mislabeled_as_percent() -> None:
    projection = _projection()
    large_ratio = replace(
        projection,
        facts=(
            FactProjection(
                field="RevolvingUtilizationOfUnsecuredLines",
                value=Decimal("2.5"),
                unit="percent",
                title="Использование кредитного лимита",
                explanation="Подтверждённое синтетическое значение.",
            ),
        ),
    )
    answer = render_question(
        "CALCULATION", {"calculation_code": "UTILIZATION_PERCENT"}, large_ratio
    )
    assert answer.status == "ANSWERED"
    assert "2.5 (исходный коэффициент)" in (answer.answer or "")
    assert "%" not in (answer.answer or "")
