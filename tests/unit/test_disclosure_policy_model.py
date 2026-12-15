"""Strict mapping of persisted disclosure policy JSON into the Core value type."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

import pytest

from creditshield.adapters.persistence.models import (
    DISCLOSURE_POLICY_JSON_FIELDS,
    disclosure_policy_from_json,
)


@pytest.fixture
def policy_json() -> dict[str, object]:
    return {
        "version": "synthetic-test-v1",
        "allowed_permission_ids": ["explanation:read"],
        "allowed_source_ids": ["bank:test"],
        "allowed_fact_fields": ["DebtRatio"],
        "allowed_reason_codes": [],
        "allowed_risk_codes": ["risk:synthetic"],
        "allowed_model_versions": ["model:test-v1"],
        "allowed_profile_versions": ["profile:test-v1"],
        "allowed_catalog_versions": ["catalog:test-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {"DebtRatio": "1.25"},
        "allow_official_reasons": False,
        "allow_model_factors": True,
        "editable_scenario_fields": ["MonthlyIncome"],
    }


def test_policy_json_maps_all_core_fields_without_mutability(
    policy_json: dict[str, object],
) -> None:
    policy = disclosure_policy_from_json(policy_json)

    assert policy.version == "synthetic-test-v1"
    assert policy.allowed_permission_ids == frozenset({"explanation:read"})
    assert policy.allowed_fact_fields == frozenset({"DebtRatio"})
    assert policy.max_raw_ratio_by_field == (("DebtRatio", Decimal("1.25")),)
    assert policy.allow_official_reasons is False
    assert policy.allow_model_factors is True
    assert policy.editable_scenario_fields == frozenset({"MonthlyIncome"})


@pytest.mark.parametrize(
    "mutation", ["missing", "extra", "duplicate", "empty", "float", "exponent", "flag"]
)
def test_policy_json_rejects_non_strict_documents(
    policy_json: dict[str, object], mutation: str
) -> None:
    payload = deepcopy(policy_json)
    if mutation == "missing":
        payload.pop("allow_model_factors")
    elif mutation == "extra":
        payload["tenant_id"] = "caller-controlled"
    elif mutation == "duplicate":
        payload["allowed_fact_fields"] = ["DebtRatio", "DebtRatio"]
    elif mutation == "empty":
        payload["allowed_fact_fields"] = [" "]
    elif mutation == "float":
        payload["max_raw_ratio_by_field"] = {"DebtRatio": 1.25}
    elif mutation == "exponent":
        payload["max_raw_ratio_by_field"] = {"DebtRatio": "1.25e1"}
    else:
        payload["allow_model_factors"] = 1

    with pytest.raises(ValueError):
        disclosure_policy_from_json(payload)


def test_policy_json_field_contract_matches_core_policy_fields() -> None:
    assert {
        "version",
        "allowed_permission_ids",
        "allowed_source_ids",
        "allowed_fact_fields",
        "allowed_reason_codes",
        "allowed_risk_codes",
        "allowed_model_versions",
        "allowed_profile_versions",
        "allowed_catalog_versions",
        "allowed_recommendation_codes",
        "max_raw_ratio_by_field",
        "allow_official_reasons",
        "allow_model_factors",
        "editable_scenario_fields",
    } == DISCLOSURE_POLICY_JSON_FIELDS
