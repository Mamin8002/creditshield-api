"""Deterministic arithmetic and grouping checks for injected model contributions."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ContributionComponent:
    component_id: str
    group_code: str
    value: Decimal

    def __post_init__(self) -> None:
        if (
            not isinstance(self.component_id, str)
            or not self.component_id.strip()
            or not isinstance(self.group_code, str)
            or not self.group_code.strip()
        ):
            raise ValueError("contribution component and group IDs must be non-empty")
        if not isinstance(self.value, Decimal) or not self.value.is_finite():
            raise ValueError("contribution component must be finite")


@dataclass(frozen=True, slots=True)
class AdditivityResult:
    output_scale: str
    valid: bool
    base_value: Decimal
    contribution_sum: Decimal
    expected_output: Decimal
    actual_output: Decimal
    residual: Decimal
    tolerance: Decimal


def verify_additivity(
    *,
    base_value: Decimal,
    contributions: tuple[Decimal, ...],
    explained_output: Decimal,
    tolerance: Decimal,
    output_scale: str,
) -> AdditivityResult:
    """Verify base + signed contributions equals the raw explained output."""

    if not isinstance(contributions, tuple) or any(
        not isinstance(item, Decimal) for item in contributions
    ):
        raise ValueError("contributions must be an immutable tuple of Decimals")
    values = (base_value, explained_output, tolerance, *contributions)
    if any(not isinstance(item, Decimal) or not item.is_finite() for item in values):
        raise ValueError("additivity inputs must be finite Decimals")
    if tolerance < 0:
        raise ValueError("additivity tolerance cannot be negative")
    if not isinstance(output_scale, str) or not output_scale.startswith("raw_"):
        raise ValueError("additivity must be checked on an explicit uncalibrated raw output scale")
    contribution_sum = sum(contributions, start=Decimal(0))
    expected = base_value + contribution_sum
    residual = explained_output - expected
    return AdditivityResult(
        output_scale=output_scale,
        valid=abs(residual) <= tolerance,
        base_value=base_value,
        contribution_sum=contribution_sum,
        expected_output=expected,
        actual_output=explained_output,
        residual=residual,
        tolerance=tolerance,
    )


def group_contributions(
    components: tuple[ContributionComponent, ...],
) -> tuple[tuple[str, Decimal], ...]:
    """Sum signed components once per group, in stable lexical group order."""

    if not isinstance(components, tuple) or any(
        not isinstance(item, ContributionComponent) for item in components
    ):
        raise ValueError("components must be an immutable tuple of typed contributions")
    component_ids = [item.component_id for item in components]
    if len(set(component_ids)) != len(component_ids):
        raise ValueError("each contribution component must be counted exactly once")
    grouped: dict[str, Decimal] = {}
    for item in components:
        grouped[item.group_code] = grouped.get(item.group_code, Decimal(0)) + item.value
    return tuple(sorted(grouped.items()))


def verify_sha256(canonical_payload: bytes, expected_sha256: str) -> bool:
    """Verify a caller-canonicalized immutable snapshot payload against its SHA-256."""

    if not isinstance(canonical_payload, bytes):
        raise ValueError("canonical snapshot payload must be bytes")
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
    ):
        raise ValueError("expected_sha256 must be a lowercase SHA-256 digest")
    return hashlib.sha256(canonical_payload).hexdigest() == expected_sha256
