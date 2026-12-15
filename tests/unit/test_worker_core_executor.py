from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from creditshield.adapters.persistence.feature_evidence import build_feature_evidence_records
from creditshield.adapters.persistence.typed_projection_codec import deserialize_typed_material
from creditshield.domain.canonical_json import parse_json_preserving_numbers
from creditshield.worker import core_executor
from creditshield.worker.core_executor import CoreJobExecutor
from creditshield.worker.runtime import PermanentJobFailure


def _policy(*, official: bool = True) -> dict[str, object]:
    return {
        "version": "policy-v1",
        "allowed_permission_ids": ["display"],
        "allowed_source_ids": ["bank-system"],
        "allowed_fact_fields": ["DebtRatio"],
        "allowed_reason_codes": ["RISK_POLICY"],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["profile-v1"],
        "allowed_catalog_versions": ["catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {},
        "allow_official_reasons": official,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _fixture(*, official: bool = False, denied: bool = False, legacy: bool = False):
    organization_id, subject_id, integration_id = UUID(int=1), UUID(int=2), UUID(int=3)
    decision_id, revision_id, explanation_id = UUID(int=4), UUID(int=5), UUID(int=6)
    fact_id, reason_id = UUID(int=7), UUID(int=8)
    observed = datetime(2026, 12, 1, tzinfo=UTC)
    feature_ref = {
        "field": "DebtRatio",
        "source_ref": "application-field-1",
        "observed_at": observed.isoformat(),
        "resource_version": "source-v1",
        "permission_id": "display" if not denied else "hidden",
        "catalog_version": "catalog-v1",
        "title": "Debt ratio",
        "explanation": "The bank supplied this debt ratio.",
    }
    reason_ref = {
        "code": "RISK_POLICY",
        "catalog_version": "catalog-v1",
        "source_record_ref": "bank-reason-1",
        "title": "Bank policy",
        "explanation": "The bank recorded this official reason.",
        "observed_at": observed.isoformat(),
        "resource_version": "reason-v1",
        "permission_id": "display",
    }
    if legacy:
        reason_ref = {
            "code": "RISK_POLICY",
            "catalog_version": "catalog-v1",
            "source_record_ref": "bank-reason-1",
        }
    trusted = {
        "source_system": "bank-system",
        "decision_at": observed.isoformat(),
        "feature_evidence": [feature_ref],
        "official_reason_refs": [reason_ref] if official or legacy else [],
    }
    context = {
        "explanation_id": explanation_id,
        "organization_id": organization_id,
        "integration_id": integration_id,
        "decision_id": decision_id,
        "revision_id": revision_id,
        "subject_id": subject_id,
        "explanation_current": True,
        "worker_id": "creditshield-core-worker",
        "current_revision_id": revision_id,
        "current_version": 3,
        "revision_version": 3,
        "schema_version": "features-v1",
        "feature_snapshot_json": '{"DebtRatio":0.123456789012345678901}',
        "trusted_snapshot": {"profile_version": "profile-v1", "trusted_metadata": trusted},
        "data_hash": "a" * 64,
    }
    rows = build_feature_evidence_records(
        organization_id=organization_id,
        subject_id=subject_id,
        revision_id=revision_id,
        feature_snapshot=parse_json_preserving_numbers(context["feature_snapshot_json"]),
        trusted_metadata=trusted,
    )
    rows[0].id = fact_id
    if official:
        rows[1].id = reason_id
    job = SimpleNamespace(
        job_id=uuid4(),
        organization_id=organization_id,
        subject_id=subject_id,
        integration_id=integration_id,
        fencing_token=7,
    )
    return context, rows, job


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _Session:
    def __init__(self, context, rows, *, result_version=1):
        self.context = context
        self.rows = rows
        self.result_version = result_version
        self.added = []
        self.version_call = None

    async def execute(self, *_args, **_kwargs):
        if _args and "next_explanation_result_version" in str(_args[0]):
            self.version_call = _kwargs.get("params", _args[1] if len(_args) > 1 else {})
            return SimpleNamespace(scalar_one_or_none=lambda: self.result_version)
        params = _kwargs.get("params", _args[1] if len(_args) > 1 else {})
        matches = (
            params.get("organization_id") == self.context["organization_id"]
            and params.get("subject_id") == self.context["subject_id"]
            and params.get("integration_id") == self.context["integration_id"]
        )
        context = self.context if matches else None
        return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: context))

    async def scalars(self, *_args, **_kwargs):
        return _Scalars(self.rows)

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


async def _run(
    monkeypatch,
    *,
    official=False,
    denied=False,
    legacy=False,
    official_allowed=True,
    no_date=False,
    tamper_feature_value=False,
    tamper_feature_hash=False,
    tamper_reason_title=False,
    tamper_reason_hash=False,
):
    context, rows, job = _fixture(official=official, denied=denied, legacy=legacy)
    if no_date:
        context["trusted_snapshot"]["trusted_metadata"]["decision_at"] = None
    if tamper_feature_value:
        context["feature_snapshot_json"] = '{"DebtRatio":0.123456789012345678902}'
    if tamper_feature_hash:
        rows[0].evidence_hash = "f" * 64
    if tamper_reason_title:
        context["trusted_snapshot"]["trusted_metadata"]["official_reason_refs"][0]["title"] = (
            "Tampered bank reason"
        )
    if tamper_reason_hash:
        rows[1].evidence_hash = "f" * 64
    session = _Session(context, rows)
    monkeypatch.setattr(
        core_executor,
        "current_disclosure_policy",
        lambda _session: asyncio.sleep(
            0, result={"policy_json": _policy(official=official_allowed)}
        ),
    )
    receipt = await CoreJobExecutor().execute(session, job)
    return receipt, session


def test_core_executor_builds_facts_only_and_preserves_decimal(monkeypatch):
    async def scenario():
        receipt, session = await _run(monkeypatch)
        projection = session.added[0]
        assert receipt.source == "deterministic_core"
        assert projection.result_version == 1
        assert isinstance(session.version_call["job_id"], UUID)
        assert session.version_call["worker_id"] == "creditshield-core-worker"
        assert session.version_call["fencing_token"] == 7
        assert session.version_call["revision_id"] == session.context["revision_id"]
        assert projection.mode == "FACTS_ONLY"
        material = deserialize_typed_material(
            projection.projection,
            expected_decision_id=str(session.context["decision_id"]),
            expected_revision_id=str(session.context["revision_id"]),
            expected_revision_version=3,
            expected_profile_version="profile-v1",
            expected_snapshot_hash="a" * 64,
        )
        assert material.snapshot.facts[0].value == Decimal("0.123456789012345678901")
        assert not material.snapshot.official_reasons
        assert not material.snapshot.risk_factors

    asyncio.run(scenario())


def test_core_executor_builds_verified_official_reason(monkeypatch):
    async def scenario():
        receipt, session = await _run(monkeypatch, official=True)
        assert receipt.source == "deterministic_core"
        assert session.added[0].mode == "VERIFIED"
        material = deserialize_typed_material(
            session.added[0].projection,
            expected_decision_id=str(session.context["decision_id"]),
            expected_revision_id=str(session.context["revision_id"]),
            expected_revision_version=3,
            expected_profile_version="profile-v1",
            expected_snapshot_hash="a" * 64,
        )
        assert material.snapshot.official_reasons[0].code == "RISK_POLICY"

    asyncio.run(scenario())


def test_denied_and_legacy_reason_metadata_never_become_assertions(monkeypatch):
    async def scenario():
        _, denied_session = await _run(monkeypatch, denied=True)
        assert denied_session.added[0].mode is None
        _, legacy_session = await _run(monkeypatch, legacy=True)
        material = legacy_session.added[0].projection["snapshot"]
        assert material["official_reasons"] == []

    asyncio.run(scenario())


def test_official_reason_policy_denial_and_missing_decision_time_are_neutral(monkeypatch):
    async def scenario():
        _, policy_denied = await _run(monkeypatch, official=True, official_allowed=False)
        assert policy_denied.added[0].mode == "FACTS_ONLY"
        assert policy_denied.added[0].projection["snapshot"]["official_reasons"] == []
        _, no_date = await _run(monkeypatch, official=True, no_date=True)
        assert no_date.added[0].mode is None
        snapshot = no_date.added[0].projection["snapshot"]
        assert snapshot["decision_at"] is None
        assert snapshot["facts"] == []
        assert snapshot["official_reasons"] == []

    asyncio.run(scenario())


@pytest.mark.parametrize("tamper", ["feature_value", "feature_hash"])
def test_tampered_feature_value_or_evidence_hash_never_becomes_a_fact(monkeypatch, tamper):
    async def scenario():
        _, session = await _run(
            monkeypatch,
            tamper_feature_value=tamper == "feature_value",
            tamper_feature_hash=tamper == "feature_hash",
        )
        projection = session.added[0]
        assert projection.projection["snapshot"]["facts"] == []
        assert projection.projection["snapshot"]["official_reasons"] == []
        assert projection.projection["evidence"] == []
        assert projection.mode is None

    asyncio.run(scenario())


@pytest.mark.parametrize("tamper", ["reason_title", "reason_hash"])
def test_tampered_official_reason_title_or_evidence_hash_never_becomes_a_claim(monkeypatch, tamper):
    async def scenario():
        _, session = await _run(
            monkeypatch,
            official=True,
            tamper_reason_title=tamper == "reason_title",
            tamper_reason_hash=tamper == "reason_hash",
        )
        snapshot = session.added[0].projection["snapshot"]
        assert snapshot["official_reasons"] == []
        # The independently hash-valid feature assertion remains available.
        assert [fact["field"] for fact in snapshot["facts"]] == ["DebtRatio"]
        assert [item["rule_or_formula"] for item in session.added[0].projection["evidence"]] == [
            "BANK_FEATURE_FIELD"
        ]
        assert session.added[0].mode == "FACTS_ONLY"

    asyncio.run(scenario())


def test_core_executor_fails_closed_for_stale_revision(monkeypatch):
    async def scenario():
        context, rows, job = _fixture()
        context["current_version"] = 2
        session = _Session(context, rows)
        with pytest.raises(PermanentJobFailure):
            await CoreJobExecutor().execute(session, job)
        assert not session.added

    asyncio.run(scenario())


def test_core_executor_fails_closed_for_cross_tenant_or_integration_job(monkeypatch):
    async def scenario():
        context, rows, job = _fixture()
        job.organization_id = uuid4()
        session = _Session(context, rows)
        with pytest.raises(PermanentJobFailure):
            await CoreJobExecutor().execute(session, job)
        assert not session.added

    asyncio.run(scenario())


@pytest.mark.parametrize("result_version", [None, 0, -1, True, "1"])
def test_core_executor_fails_closed_when_result_version_function_returns_invalid_value(
    monkeypatch, result_version
):
    async def scenario():
        context, rows, job = _fixture()
        job.fencing_token = 7
        session = _Session(context, rows, result_version=result_version)
        monkeypatch.setattr(
            core_executor,
            "current_disclosure_policy",
            lambda _session: asyncio.sleep(0, result={"policy_json": _policy()}),
        )
        with pytest.raises(PermanentJobFailure):
            await CoreJobExecutor().execute(session, job)
        assert session.version_call is not None
        assert not session.added

    asyncio.run(scenario())


def test_envelope_hash_is_deterministic(monkeypatch):
    async def scenario():
        _, first = await _run(monkeypatch)
        _, second = await _run(monkeypatch)
        assert first.added[0].projection_hash == second.added[0].projection_hash

    asyncio.run(scenario())
