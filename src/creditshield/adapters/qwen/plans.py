"""Strict validation for the JSON-only intent plan returned by Qwen."""

from __future__ import annotations

import json
from collections.abc import Mapping, Set
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError, field_validator

QwenIntent = Literal["REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA"]
_ALLOWED_INTENTS = frozenset({"REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA"})


class _StrictPlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class QwenIntentPlan(_StrictPlanModel):
    intent: QwenIntent
    fact_reference_ids: tuple[Annotated[StrictStr, Field(min_length=1, max_length=96)], ...] = (
        Field(max_length=16)
    )
    catalog_fragment_ids: tuple[Annotated[StrictStr, Field(min_length=1, max_length=96)], ...] = (
        Field(max_length=16)
    )
    clarification_code: Literal[
        "NONE", "ASK_FOR_SHORTER_QUESTION", "ASK_WHICH_FIELD", "ASK_WHICH_CALCULATION"
    ] = "NONE"

    @field_validator("fact_reference_ids", "catalog_fragment_ids")
    @classmethod
    def reject_duplicate_ids(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("reference IDs must be unique")
        return values


class InvalidIntentPlan(ValueError):
    """Model output is not an allowed, explanation-bound intent plan."""


class IntentSource(StrEnum):
    """Origin of a recognized intent; template fallback is never model success."""

    LOCAL_LLM = "local_llm"
    TEMPLATE = "template"


@dataclass(frozen=True, slots=True)
class QwenIntentResolution:
    """Typed origin marker for an intent result produced by Qwen or a safe fallback."""

    intent_source: IntentSource
    plan: QwenIntentPlan | None

    def __post_init__(self) -> None:
        if type(self.intent_source) is not IntentSource:
            raise ValueError("intent source must be an explicit IntentSource value")
        if self.plan is not None and not isinstance(self.plan, QwenIntentPlan):
            raise ValueError("intent resolution plan must be a validated QwenIntentPlan")
        if self.intent_source is IntentSource.LOCAL_LLM and self.plan is None:
            raise ValueError("a local_llm result requires an accepted structured plan")
        if self.intent_source is IntentSource.TEMPLATE and self.plan is not None:
            raise ValueError("a template fallback cannot carry a Qwen intent plan")

    @classmethod
    def accepted_by_local_llm(cls, plan: QwenIntentPlan) -> QwenIntentResolution:
        return cls(intent_source=IntentSource.LOCAL_LLM, plan=plan)

    @classmethod
    def template_fallback(cls) -> QwenIntentResolution:
        return cls(intent_source=IntentSource.TEMPLATE, plan=None)


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidIntentPlan("duplicate JSON object keys are forbidden")
        result[key] = value
    return result


def validate_intent_plan(
    raw_json: str,
    *,
    allowed_fact_reference_ids: set[str] | frozenset[str],
    allowed_catalog_fragment_ids: set[str] | frozenset[str],
    fact_reference_intents: Mapping[str, Set[str]],
    catalog_fragment_intents: Mapping[str, Set[str]],
) -> QwenIntentPlan:
    """Parse strict JSON and bind references to both current IDs and intent semantics."""

    if not isinstance(raw_json, str) or not raw_json:
        raise InvalidIntentPlan("intent plan must be non-empty UTF-8 JSON within 16 KiB")
    try:
        if len(raw_json.encode("utf-8")) > 16_384:
            raise InvalidIntentPlan("intent plan must be non-empty UTF-8 JSON within 16 KiB")
        _validate_intent_mapping(allowed_fact_reference_ids, fact_reference_intents, "fact")
        _validate_intent_mapping(allowed_catalog_fragment_ids, catalog_fragment_intents, "catalog")
        decoded = json.loads(raw_json, object_pairs_hook=_reject_duplicate_json_keys)
        if type(decoded) is dict:
            for field_name in ("fact_reference_ids", "catalog_fragment_ids"):
                raw_references = decoded.get(field_name)
                if type(raw_references) is list:
                    decoded[field_name] = tuple(raw_references)
        plan = QwenIntentPlan.model_validate(decoded)
    except InvalidIntentPlan:
        raise
    except (json.JSONDecodeError, UnicodeEncodeError, ValidationError, TypeError) as exc:
        raise InvalidIntentPlan(
            "model output does not match the strict intent-plan schema"
        ) from exc

    if not set(plan.fact_reference_ids).issubset(allowed_fact_reference_ids):
        raise InvalidIntentPlan(
            "intent plan contains a fact reference outside the current explanation"
        )
    if not set(plan.catalog_fragment_ids).issubset(allowed_catalog_fragment_ids):
        raise InvalidIntentPlan(
            "intent plan contains a catalog fragment outside the current policy"
        )
    for reference_id in plan.fact_reference_ids:
        if plan.intent not in fact_reference_intents[reference_id]:
            raise InvalidIntentPlan("intent plan uses a fact reference with incompatible semantics")
    for fragment_id in plan.catalog_fragment_ids:
        if plan.intent not in catalog_fragment_intents[fragment_id]:
            raise InvalidIntentPlan(
                "intent plan uses a catalog fragment with incompatible semantics"
            )
    if (
        not plan.fact_reference_ids
        and not plan.catalog_fragment_ids
        and plan.clarification_code == "NONE"
    ):
        raise InvalidIntentPlan(
            "intent plan without approved references must request clarification"
        )
    if plan.clarification_code == "ASK_WHICH_FIELD" and plan.intent != "DISPUTED_DATA":
        raise InvalidIntentPlan("ASK_WHICH_FIELD is only valid for DISPUTED_DATA")
    if plan.clarification_code == "ASK_WHICH_CALCULATION" and plan.intent != "CALCULATION":
        raise InvalidIntentPlan("ASK_WHICH_CALCULATION is only valid for CALCULATION")
    return plan


def _validate_intent_mapping(
    allowed_ids: set[str] | frozenset[str],
    compatibility: Mapping[str, Set[str]],
    reference_kind: str,
) -> None:
    if not isinstance(allowed_ids, (set, frozenset)):
        raise InvalidIntentPlan(f"allowed {reference_kind} IDs must be a set")
    if not isinstance(compatibility, Mapping) or set(compatibility) != set(allowed_ids):
        raise InvalidIntentPlan(
            f"every allowed {reference_kind} ID requires an exact semantic compatibility entry"
        )
    for reference_id, intents in compatibility.items():
        if (
            not isinstance(reference_id, str)
            or not reference_id
            or len(reference_id) > 96
            or not isinstance(intents, (set, frozenset))
            or not intents
            or not intents.issubset(_ALLOWED_INTENTS)
        ):
            raise InvalidIntentPlan(f"allowed {reference_kind} semantic compatibility is malformed")
