"""Fail-closed, facts-only conditional scenarios; never predicts bank decisions."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from creditshield.core.explanations import (
    DisclosurePolicy,
    _fact_value_displayable,
    assertion_is_disclosable,
)
from creditshield.domain.explanations import DecisionSnapshot, EvidenceRecord

UTILIZATION_FIELD = "RevolvingUtilizationOfUnsecuredLines"
SCENARIO_UNSUPPORTED = "SCENARIO_UNSUPPORTED"
type ScenarioValue = Decimal | int


@dataclass(frozen=True, slots=True)
class ScenarioChanges:
    values: tuple[tuple[str, ScenarioValue], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.values, tuple) or any(
            not isinstance(item, tuple) or len(item) != 2 for item in self.values
        ):
            raise ValueError("scenario changes must be an immutable tuple of field/value pairs")
        names: list[str] = []
        for name, value in self.values:
            if (
                not isinstance(name, str)
                or not name.strip()
                or isinstance(value, bool)
                or not isinstance(value, (int, Decimal))
            ):
                raise ValueError("scenario values must be named strict integers or Decimals")
            if isinstance(value, Decimal) and not value.is_finite():
                raise ValueError("scenario values must be finite")
            names.append(name)
        if not names or len(set(names)) != len(names):
            raise ValueError("scenario must contain unique changed fields")


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    supported: bool
    code: str | None
    decision_id: str
    revision_id: str
    base_revision_version: int
    snapshot_hash: str
    profile_version: str
    catalog_version: str
    policy_version: str
    changed_fields: tuple[str, ...]
    original_values: tuple[tuple[str, ScenarioValue], ...]
    hypothetical_values: tuple[tuple[str, ScenarioValue], ...]
    explanation: str
    risk_prediction_available: bool = False
    bank_decision_simulation_available: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.supported, bool):
            raise ValueError("scenario supported flag must be boolean")
        if self.supported != (self.code is None):
            raise ValueError(
                "supported scenarios have no error code; unsupported scenarios require one"
            )
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (
                self.decision_id,
                self.revision_id,
                self.profile_version,
                self.catalog_version,
                self.policy_version,
                self.explanation,
            )
        ):
            raise ValueError("scenario identifiers, versions and explanation must be non-empty")
        if (
            isinstance(self.base_revision_version, bool)
            or not isinstance(self.base_revision_version, int)
            or self.base_revision_version < 1
        ):
            raise ValueError("scenario base revision version must be positive")
        if (
            not isinstance(self.snapshot_hash, str)
            or len(self.snapshot_hash) != 64
            or any(character not in "0123456789abcdef" for character in self.snapshot_hash)
        ):
            raise ValueError("scenario snapshot_hash must be a lowercase SHA-256 digest")
        if (
            not isinstance(self.changed_fields, tuple)
            or not isinstance(self.original_values, tuple)
            or not isinstance(self.hypothetical_values, tuple)
        ):
            raise ValueError("scenario field/value collections must be immutable tuples")
        if any(not isinstance(field, str) or not field.strip() for field in self.changed_fields):
            raise ValueError("scenario changed fields must be non-empty strings")
        if len(set(self.changed_fields)) != len(self.changed_fields):
            raise ValueError("scenario changed fields must be unique")
        for values in (self.original_values, self.hypothetical_values):
            if any(
                not isinstance(item, tuple)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not item[0].strip()
                or isinstance(item[1], bool)
                or not isinstance(item[1], (int, Decimal))
                or (isinstance(item[1], Decimal) and not item[1].is_finite())
                for item in values
            ):
                raise ValueError("scenario values must be immutable field/finite numeric pairs")
        if any(
            not isinstance(flag, bool)
            for flag in (self.risk_prediction_available, self.bank_decision_simulation_available)
        ):
            raise ValueError("scenario capability flags must be booleans")
        if self.risk_prediction_available or self.bank_decision_simulation_available:
            raise ValueError(
                "scenario must never claim a risk prediction or bank decision simulation"
            )
        if self.supported:
            if (
                self.changed_fields != (UTILIZATION_FIELD,)
                or tuple(name for name, _ in self.original_values) != self.changed_fields
                or tuple(name for name, _ in self.hypothetical_values) != self.changed_fields
            ):
                raise ValueError("supported scenario must contain one matched utilization change")
        elif self.code != SCENARIO_UNSUPPORTED or any(
            (self.changed_fields, self.original_values, self.hypothetical_values)
        ):
            raise ValueError("unsupported scenarios must be empty and use SCENARIO_UNSUPPORTED")


def simulate(
    snapshot: DecisionSnapshot,
    changes: ScenarioChanges,
    policy: DisclosurePolicy,
    evidence: tuple[EvidenceRecord, ...],
) -> ScenarioResult:
    """Apply a narrow utilization-only hypothetical while preserving the source snapshot."""

    if not isinstance(evidence, tuple) or any(
        not isinstance(item, EvidenceRecord) for item in evidence
    ):
        raise ValueError("scenario evidence must be an immutable tuple of typed records")
    evidence_by_id = {item.evidence_id: item for item in evidence}
    if len(evidence_by_id) != len(evidence):
        raise ValueError("evidence IDs must be unique")
    unsupported = _unsupported(snapshot, changes, policy, evidence_by_id)
    if unsupported:
        return ScenarioResult(
            supported=False,
            code=SCENARIO_UNSUPPORTED,
            decision_id=snapshot.decision_id,
            revision_id=snapshot.revision_id,
            base_revision_version=snapshot.revision_version,
            snapshot_hash=snapshot.snapshot_hash,
            profile_version=snapshot.profile_version,
            catalog_version=snapshot.catalog_version,
            policy_version=policy.version,
            changed_fields=(),
            original_values=(),
            hypothetical_values=(),
            explanation="Для этих изменений недостаточно согласованных данных или разрешений.",
        )

    fact = next(item for item in snapshot.facts if item.field == UTILIZATION_FIELD)
    new_value = changes.values[0][1]
    old_value = Decimal(str(fact.value))
    new_decimal = Decimal(new_value)
    return ScenarioResult(
        supported=True,
        code=None,
        decision_id=snapshot.decision_id,
        revision_id=snapshot.revision_id,
        base_revision_version=snapshot.revision_version,
        snapshot_hash=snapshot.snapshot_hash,
        profile_version=snapshot.profile_version,
        catalog_version=snapshot.catalog_version,
        policy_version=policy.version,
        changed_fields=(UTILIZATION_FIELD,),
        original_values=((UTILIZATION_FIELD, old_value),),
        hypothetical_values=((UTILIZATION_FIELD, new_decimal),),
        explanation=(
            f"Условный расчёт: доля использования лимита изменена с "
            f"{_display_value(old_value)} на {_display_value(new_decimal)}. "
            "Прогноз риска и решение банка не рассчитываются."
        ),
    )


def _unsupported(
    snapshot: DecisionSnapshot,
    changes: ScenarioChanges,
    policy: DisclosurePolicy,
    evidence: dict[str, EvidenceRecord],
) -> bool:
    if len(changes.values) != 1:
        return True
    field, value = changes.values[0]
    if field != UTILIZATION_FIELD or field not in policy.editable_scenario_fields:
        return True
    if snapshot.profile_version not in policy.allowed_profile_versions:
        return True
    if snapshot.catalog_version not in policy.allowed_catalog_versions:
        return True
    if value < 0:
        return True
    fact = next((item for item in snapshot.facts if item.field == field), None)
    if fact is None or fact.value is None:
        return True
    try:
        original_value = Decimal(str(fact.value))
    except (ArithmeticError, ValueError):
        return True
    if not original_value.is_finite() or original_value < 0:
        return True
    if not _fact_value_displayable(fact, policy):
        return True
    if fact.unit != "percent":
        return True
    if value > 1:
        maximum = dict(policy.max_raw_ratio_by_field).get(field)
        if maximum is None or Decimal(value) > maximum:
            return True
    if fact.field not in policy.allowed_fact_fields:
        return True
    if not assertion_is_disclosable(
        fact, snapshot.decision_id, evidence, policy, snapshot.decision_at
    ):
        return True
    # A model-backed scenario requires a full, version-pinned model replay.
    # This facts-only path has no model executor, so it must fail closed.
    return snapshot.model_availability.value == "AVAILABLE"


def _display_value(value: Decimal) -> str:
    if value > 1:
        return f"{value} (исходный коэффициент)"
    rendered = format(value * Decimal(100), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return f"{rendered}%"
