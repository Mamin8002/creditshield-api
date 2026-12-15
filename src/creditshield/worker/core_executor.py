"""Deterministic, model-free explanation job executor."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.authorization import current_disclosure_policy
from creditshield.adapters.persistence.feature_evidence import (
    FEATURE_EVIDENCE_SCHEMA,
    REASON_EVIDENCE_SCHEMA,
)
from creditshield.adapters.persistence.jobs import ClaimedExplanationJob
from creditshield.adapters.persistence.models import EvidenceRecord as PersistedEvidenceRecord
from creditshield.adapters.persistence.models import Projection, disclosure_policy_from_json
from creditshield.adapters.persistence.typed_projection_codec import serialize_typed_material
from creditshield.core.explanations import explain, verify
from creditshield.domain.canonical_json import canonical_sha256, parse_json_preserving_numbers
from creditshield.domain.explanations import (
    CatalogEntry,
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ExplanationCatalog,
    ModelAvailability,
    OfficialBankReason,
    VerifiedFact,
)
from creditshield.worker.runtime import JobExecutionReceipt, PermanentJobFailure

_RULE_VERSION = "creditshield.core-explanation.v1"


class CoreJobExecutor:
    """Build and persist a verified client projection without invoking a model."""

    def is_authorized(self) -> bool:
        return True

    async def execute(
        self, session: AsyncSession, job: ClaimedExplanationJob
    ) -> JobExecutionReceipt:
        row = await session.execute(
            text(
                "SELECT e.id AS explanation_id, e.decision_id, e.revision_id, "
                "e.subject_id, e.current AS explanation_current, j.locked_by AS worker_id, "
                "d.current_revision_id, d.current_version, r.revision_version, "
                "r.schema_version, r.feature_snapshot::text AS feature_snapshot_json, "
                "r.trusted_snapshot, r.data_hash "
                "FROM creditshield.explanation_jobs j "
                "JOIN creditshield.explanations e ON e.organization_id=j.organization_id "
                "AND e.id=j.explanation_id AND e.subject_id=j.subject_id "
                "JOIN creditshield.decisions d ON d.organization_id=e.organization_id "
                "AND d.id=e.decision_id AND d.subject_id=e.subject_id "
                "AND d.integration_id=:integration_id "
                "JOIN creditshield.decision_revisions r ON r.organization_id=e.organization_id "
                "AND r.id=e.revision_id AND r.decision_id=e.decision_id "
                "AND r.subject_id=e.subject_id AND r.integration_id=d.integration_id "
                "WHERE j.id=:job_id AND j.organization_id=:organization_id "
                "AND j.subject_id=:subject_id AND j.status='RUNNING'"
            ),
            {
                "job_id": job.job_id,
                "organization_id": job.organization_id,
                "subject_id": job.subject_id,
                "integration_id": job.integration_id,
            },
        )
        context = row.mappings().one_or_none()
        if context is None:
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        if (
            context["explanation_current"] is not True
            or context["current_revision_id"] != context["revision_id"]
            or context["current_version"] != context["revision_version"]
            or context["revision_version"] < 1
        ):
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")

        policy_row = await current_disclosure_policy(session)
        policy_payload = policy_row.get("policy_json")
        if not isinstance(policy_payload, dict):
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        policy = disclosure_policy_from_json(policy_payload)

        trusted_snapshot = context["trusted_snapshot"]
        if not isinstance(trusted_snapshot, dict):
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        trusted = trusted_snapshot.get("trusted_metadata")
        if not isinstance(trusted, dict):
            trusted = {}
        source_system = trusted.get("source_system")
        profile_version = trusted_snapshot.get("profile_version")
        if not isinstance(source_system, str) or not source_system.strip():
            source_system = ""
        if not isinstance(profile_version, str) or not profile_version.strip():
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")

        parsed_features = parse_json_preserving_numbers(context["feature_snapshot_json"])
        if not isinstance(parsed_features, dict):
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        evidence_rows = list(
            (
                await session.scalars(
                    select(PersistedEvidenceRecord).where(
                        PersistedEvidenceRecord.organization_id == job.organization_id,
                        PersistedEvidenceRecord.subject_id == job.subject_id,
                        PersistedEvidenceRecord.revision_id == context["revision_id"],
                    )
                )
            ).all()
        )
        reason_refs = trusted.get("official_reason_refs", [])
        evidence: list[EvidenceRecord] = []
        facts: list[VerifiedFact] = []
        reasons: list[OfficialBankReason] = []
        catalog_entries: list[CatalogEntry] = []
        catalog_versions: set[str] = set()
        decision_at = _trusted_datetime(trusted.get("decision_at"))
        feature_refs = trusted.get("feature_evidence", [])
        if isinstance(feature_refs, list) and decision_at is not None and source_system:
            for reference in feature_refs:
                if not isinstance(reference, dict):
                    continue
                field = reference.get("field")
                catalog_version = reference.get("catalog_version")
                title = reference.get("title")
                explanation = reference.get("explanation")
                permission = reference.get("permission_id")
                source_ref = reference.get("source_ref")
                observed_at = _trusted_datetime(reference.get("observed_at"))
                resource_version = reference.get("resource_version")
                value = parsed_features.get(field) if isinstance(field, str) else None
                if (
                    not isinstance(field, str)
                    or not isinstance(catalog_version, str)
                    or not isinstance(title, str)
                    or not isinstance(explanation, str)
                    or not isinstance(permission, str)
                    or not isinstance(source_ref, str)
                    or observed_at is None
                    or not isinstance(resource_version, str)
                    or not _strict_feature_value(value)
                    or field not in policy.allowed_fact_fields
                    or permission not in policy.allowed_permission_ids
                    or source_system not in policy.allowed_source_ids
                    or profile_version not in policy.allowed_profile_versions
                    or catalog_version not in policy.allowed_catalog_versions
                ):
                    continue
                match = next(
                    (
                        item
                        for item in evidence_rows
                        if item.evidence_type == "BANK_FEATURE_FIELD"
                        and item.field_names == [field]
                        and item.source_ref == source_ref
                        and item.observed_at == observed_at
                        and item.resource_version == resource_version
                        and item.permission_code == permission
                    ),
                    None,
                )
                if match is None:
                    continue
                if not _feature_evidence_hash_matches(
                    match,
                    revision_id=context["revision_id"],
                    source_system=source_system,
                    reference=reference,
                    value=value,
                ):
                    continue
                assertion_id = str(match.id)
                evidence.append(_core_evidence_record(match, context, source_system))
                facts.append(
                    VerifiedFact(
                        assertion_id,
                        field,
                        value,
                        reference.get("unit"),
                        title,
                        explanation,
                        (assertion_id,),
                    )
                )
                catalog_entries.append(CatalogEntry(f"fact:{field}", title, explanation))
                catalog_versions.add(catalog_version)

        if (
            isinstance(reason_refs, list)
            and decision_at is not None
            and source_system
            and policy.allow_official_reasons
        ):
            for reference in reason_refs:
                if not isinstance(reference, dict):
                    continue
                code = reference.get("code")
                catalog_version = reference.get("catalog_version")
                title = reference.get("title")
                explanation = reference.get("explanation")
                permission = reference.get("permission_id")
                source_ref = reference.get("source_record_ref")
                observed_at = _trusted_datetime(reference.get("observed_at"))
                resource_version = reference.get("resource_version")
                if (
                    not all(
                        isinstance(value, str) and value.strip()
                        for value in (
                            code,
                            catalog_version,
                            title,
                            explanation,
                            permission,
                            source_ref,
                            resource_version,
                        )
                    )
                    or observed_at is None
                    or code not in policy.allowed_reason_codes
                    or catalog_version not in policy.allowed_catalog_versions
                    or permission not in policy.allowed_permission_ids
                    or source_system not in policy.allowed_source_ids
                    or profile_version not in policy.allowed_profile_versions
                ):
                    continue
                match = next(
                    (
                        item
                        for item in evidence_rows
                        if item.evidence_type == "BANK_OFFICIAL_REASON"
                        and item.field_names == ["official_reason_code"]
                        and item.source_ref == source_ref
                        and item.observed_at == observed_at
                        and item.resource_version == resource_version
                        and item.permission_code == permission
                    ),
                    None,
                )
                if match is None:
                    continue
                if not _reason_evidence_hash_matches(
                    match,
                    revision_id=context["revision_id"],
                    source_system=source_system,
                    reference=reference,
                ):
                    continue
                assertion_id = str(match.id)
                evidence.append(
                    _core_evidence_record(
                        match, context, source_system, version=cast(str, catalog_version)
                    )
                )
                reasons.append(
                    OfficialBankReason(
                        assertion_id,
                        cast(str, code),
                        cast(str, title),
                        cast(str, explanation),
                        cast(str, catalog_version),
                        (assertion_id,),
                    )
                )
                catalog_entries.append(
                    CatalogEntry(f"reason:{code}", cast(str, title), cast(str, explanation))
                )
                catalog_versions.add(cast(str, catalog_version))

        if len(catalog_versions) > 1:
            # Mixed trusted catalogs cannot be represented as one immutable Core snapshot.
            facts.clear()
            reasons.clear()
            catalog_entries.clear()
            catalog_versions.clear()
        catalog_version = next(iter(catalog_versions), "unavailable")
        catalog = ExplanationCatalog(catalog_version, tuple(catalog_entries))
        snapshot = DecisionSnapshot(
            decision_id=str(context["decision_id"]),
            revision_id=str(context["revision_id"]),
            revision_version=int(context["revision_version"]),
            decision_at=decision_at,
            snapshot_hash=str(context["data_hash"]),
            facts=tuple(facts),
            official_reasons=tuple(reasons),
            model_availability=ModelAvailability.NOT_EXPECTED,
            profile_version=profile_version,
            policy_version=policy.version,
            catalog_version=catalog_version,
        )
        result = explain(snapshot, policy, catalog, tuple(evidence))
        report = verify(result, tuple(evidence), policy, catalog)
        if not report.valid:
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        material = serialize_typed_material(snapshot, tuple(evidence), catalog)
        worker_id = context["worker_id"]
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        version_result = await session.execute(
            text(
                "SELECT creditshield.next_explanation_result_version("
                ":job_id, :worker_id, :fencing_token, :revision_id)"
            ),
            {
                "job_id": job.job_id,
                "worker_id": worker_id,
                "fencing_token": job.fencing_token,
                "revision_id": context["revision_id"],
            },
        )
        result_version = version_result.scalar_one_or_none()
        if type(result_version) is not int or result_version <= 0:
            raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")
        projection = Projection(
            id=uuid4(),
            organization_id=job.organization_id,
            subject_id=job.subject_id,
            explanation_id=context["explanation_id"],
            result_version=result_version,
            rule_version=_RULE_VERSION,
            mode=result.mode.value if result.mode is not None else None,
            projection=cast(dict[str, Any], material),
            projection_hash=canonical_sha256(material),
        )
        session.add(projection)
        await session.flush()
        return JobExecutionReceipt(
            output_id=projection.id,
            output_persisted=True,
            source="deterministic_core",
            result_kind="client_projection",
            revision_current=True,
            policy_current=True,
            projection_verified=True,
        )


def _trusted_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None:
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            return parsed
    return None


def _strict_feature_value(value: object) -> bool:
    return type(value) is int or isinstance(value, Decimal) and value.is_finite()


def _core_evidence_record(
    row: PersistedEvidenceRecord,
    context: Any,
    source_system: str,
    *,
    version: str | None = None,
) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=str(row.id),
        decision_id=str(context["decision_id"]),
        source_id=source_system,
        field_refs=tuple(row.field_names),
        observed_at=row.observed_at,
        rule_or_formula=row.evidence_type,
        version=version or row.resource_version,
        permission_id=row.permission_code,
        status=EvidenceStatus.VERIFIED,
    )


def _feature_evidence_hash_matches(
    row: PersistedEvidenceRecord,
    *,
    revision_id: UUID,
    source_system: str,
    reference: dict[str, Any],
    value: object,
) -> bool:
    try:
        observed_at = _trusted_datetime(reference.get("observed_at"))
        if observed_at is None:
            return False
        hash_payload: dict[str, Any] = {
            "schema": FEATURE_EVIDENCE_SCHEMA,
            "revision_id": str(revision_id),
            "source_system": source_system,
            "field": reference["field"],
            "value_hash": canonical_sha256(value),
            "source_ref": reference["source_ref"],
            "observed_at": observed_at.astimezone(UTC).isoformat(),
            "resource_version": reference["resource_version"],
            "permission_id": reference["permission_id"],
        }
        if reference.get("catalog_version") is not None:
            hash_payload.update(
                {
                    "catalog_version": reference["catalog_version"],
                    "title": reference["title"],
                    "explanation": reference["explanation"],
                    "unit": reference.get("unit"),
                }
            )
        expected_hash = canonical_sha256(hash_payload)
    except (KeyError, TypeError, ValueError):
        return False
    return _constant_time_hash_matches(row.evidence_hash, expected_hash)


def _reason_evidence_hash_matches(
    row: PersistedEvidenceRecord,
    *,
    revision_id: UUID,
    source_system: str,
    reference: dict[str, Any],
) -> bool:
    try:
        observed_at = _trusted_datetime(reference.get("observed_at"))
        if observed_at is None:
            return False
        expected_hash = canonical_sha256(
            {
                "schema": REASON_EVIDENCE_SCHEMA,
                "revision_id": str(revision_id),
                "source_system": source_system,
                "code": reference["code"],
                "catalog_version": reference["catalog_version"],
                "title": reference["title"],
                "explanation": reference["explanation"],
                "source_ref": reference["source_record_ref"],
                "observed_at": observed_at.astimezone(UTC).isoformat(),
                "resource_version": reference["resource_version"],
                "permission_id": reference["permission_id"],
            }
        )
    except (KeyError, TypeError, ValueError):
        return False
    return _constant_time_hash_matches(row.evidence_hash, expected_hash)


def _constant_time_hash_matches(persisted_hash: object, expected_hash: str) -> bool:
    if not isinstance(persisted_hash, str):
        return False
    try:
        return hmac.compare_digest(persisted_hash, expected_hash)
    except TypeError:
        return False
