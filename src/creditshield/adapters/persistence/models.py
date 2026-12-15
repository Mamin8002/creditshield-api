"""Tenant-scoped PostgreSQL persistence model for CreditShield P5."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creditshield.adapters.persistence.base import Base
from creditshield.core.explanations import DisclosurePolicy as CoreDisclosurePolicy

DISCLOSURE_POLICY_JSON_FIELDS = frozenset(
    {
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
    }
)


def disclosure_policy_from_json(payload: dict[str, Any]) -> CoreDisclosurePolicy:
    """Validate the persisted policy document and map it to the Core value type.

    The JSON contract is deliberately closed. Decimal maxima are encoded as
    strings so policy thresholds never pass through binary floating point.
    """

    if type(payload) is not dict or set(payload) != DISCLOSURE_POLICY_JSON_FIELDS:
        raise ValueError("disclosure policy JSON must contain exactly the supported fields")

    def string_set(field: str) -> frozenset[str]:
        values = payload[field]
        if type(values) is not list or any(
            type(value) is not str or not value.strip() for value in values
        ):
            raise ValueError(f"disclosure policy {field} must be an array of non-empty strings")
        if len(set(values)) != len(values):
            raise ValueError(f"disclosure policy {field} must not contain duplicates")
        return frozenset(values)

    maxima = payload["max_raw_ratio_by_field"]
    if type(maxima) is not dict:
        raise ValueError("disclosure policy max_raw_ratio_by_field must be an object")
    parsed_maxima: list[tuple[str, Decimal]] = []
    for field, raw_value in maxima.items():
        if (
            type(field) is not str
            or not field.strip()
            or type(raw_value) is not str
            or re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw_value) is None
        ):
            raise ValueError("disclosure policy raw ratio maxima must use string keys and values")
        try:
            value = Decimal(raw_value)
        except InvalidOperation as exc:
            raise ValueError(
                "disclosure policy raw ratio maximum must be a decimal string"
            ) from exc
        if not value.is_finite() or value <= 1:
            raise ValueError(
                "disclosure policy raw ratio maxima must be finite and greater than one"
            )
        parsed_maxima.append((field, value))

    if (
        type(payload["allow_official_reasons"]) is not bool
        or type(payload["allow_model_factors"]) is not bool
    ):
        raise ValueError("disclosure policy switches must be booleans")

    return CoreDisclosurePolicy(
        version=payload["version"],
        allowed_permission_ids=string_set("allowed_permission_ids"),
        allowed_source_ids=string_set("allowed_source_ids"),
        allowed_fact_fields=string_set("allowed_fact_fields"),
        allowed_reason_codes=string_set("allowed_reason_codes"),
        allowed_risk_codes=string_set("allowed_risk_codes"),
        allowed_model_versions=string_set("allowed_model_versions"),
        allowed_profile_versions=string_set("allowed_profile_versions"),
        allowed_catalog_versions=string_set("allowed_catalog_versions"),
        allowed_recommendation_codes=string_set("allowed_recommendation_codes"),
        max_raw_ratio_by_field=tuple(sorted(parsed_maxima)),
        allow_official_reasons=payload["allow_official_reasons"],
        allow_model_factors=payload["allow_model_factors"],
        editable_scenario_fields=string_set("editable_scenario_fields"),
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','SUSPENDED','DELETED')", name="status_valid"),
    )


class Integration(Base, TimestampMixin):
    __tablename__ = "integrations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("creditshield.organizations.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    environment: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    permissions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("environment IN ('test','production')", name="environment_valid"),
        CheckConstraint("status IN ('ACTIVE','SUSPENDED','REVOKED')", name="status_valid"),
    )


class Subject(Base, TimestampMixin):
    __tablename__ = "subjects"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("creditshield.organizations.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    external_ref_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    __table_args__ = (
        UniqueConstraint("organization_id", "external_ref_hash"),
        CheckConstraint(
            "status IN ('ACTIVE','RESTRICTED','ERASURE_PENDING','ERASED')", name="status_valid"
        ),
    )


class DecisionContext(Base, TimestampMixin):
    __tablename__ = "decision_contexts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    context_version: Mapped[int] = mapped_column(Integer, nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    related_decision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    subject_binding_ref_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    product_code: Mapped[str] = mapped_column(String(80), nullable=False)
    profile_version: Mapped[str] = mapped_column(String(96), nullable=False)
    trusted_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    data_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "subject_id"),
        UniqueConstraint("organization_id", "id", "subject_id", "integration_id"),
        UniqueConstraint(
            "organization_id", "integration_id", "subject_id", "operation", "context_version"
        ),
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "related_decision_id", "subject_id", "integration_id"],
            [
                "creditshield.decisions.organization_id",
                "creditshield.decisions.id",
                "creditshield.decisions.subject_id",
                "creditshield.decisions.integration_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "operation <> 'REGISTER_DECISION' OR related_decision_id IS NULL",
            name="register_context_has_no_related_decision",
        ),
        Index(
            "ix_decision_contexts_related_decision",
            "organization_id",
            "related_decision_id",
            "subject_id",
            "integration_id",
            postgresql_where=text("related_decision_id IS NOT NULL"),
        ),
        CheckConstraint("context_version > 0", name="version_positive"),
        CheckConstraint(
            "operation IN ('REGISTER_DECISION','REVISE_DECISION')", name="operation_valid"
        ),
        CheckConstraint("data_hash ~ '^[0-9a-f]{64}$'", name="data_hash_format"),
        CheckConstraint(
            "subject_binding_ref_hash IS NULL OR octet_length(subject_binding_ref_hash) = 32",
            name="subject_binding_hash_length",
        ),
        CheckConstraint(
            "operation <> 'REVISE_DECISION' OR related_decision_id IS NOT NULL",
            name="revision_context_has_related_decision",
        ),
        CheckConstraint("subject_binding_ref_hash IS NOT NULL", name="subject_binding_required"),
    )


class Decision(Base, TimestampMixin):
    __tablename__ = "decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    external_decision_ref_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "subject_id"),
        UniqueConstraint("organization_id", "id", "subject_id", "integration_id"),
        UniqueConstraint("organization_id", "integration_id", "external_decision_ref_hash"),
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "current_revision_id",
                "id",
                "subject_id",
                "integration_id",
            ],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
                "creditshield.decision_revisions.integration_id",
            ],
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint("current_version >= 0", name="version_nonnegative"),
        CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','ERASURE_PENDING','ERASED')", name="status_valid"
        ),
    )


class DecisionRevision(Base, TimestampMixin):
    __tablename__ = "decision_revisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    context_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    previous_revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    revision_version: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(100), nullable=False)
    feature_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    trusted_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    data_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(96))
    __table_args__ = (
        UniqueConstraint("organization_id", "decision_id", "revision_version"),
        UniqueConstraint("organization_id", "id", "decision_id", "subject_id"),
        UniqueConstraint("organization_id", "id", "subject_id"),
        UniqueConstraint("organization_id", "id", "decision_id", "subject_id", "integration_id"),
        ForeignKeyConstraint(
            ["organization_id", "decision_id", "subject_id", "integration_id"],
            [
                "creditshield.decisions.organization_id",
                "creditshield.decisions.id",
                "creditshield.decisions.subject_id",
                "creditshield.decisions.integration_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "context_id", "subject_id", "integration_id"],
            [
                "creditshield.decision_contexts.organization_id",
                "creditshield.decision_contexts.id",
                "creditshield.decision_contexts.subject_id",
                "creditshield.decision_contexts.integration_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "previous_revision_id",
                "decision_id",
                "subject_id",
                "integration_id",
            ],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
                "creditshield.decision_revisions.integration_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("revision_version > 0", name="version_positive"),
        CheckConstraint("data_hash ~ '^[0-9a-f]{64}$'", name="data_hash_format"),
    )


class Explanation(Base, TimestampMixin):
    __tablename__ = "explanations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="QUEUED")
    result_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    failure_code: Mapped[str | None] = mapped_column(String(80))
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "subject_id"),
        UniqueConstraint("organization_id", "id", "decision_id", "subject_id"),
        UniqueConstraint(
            "organization_id",
            "id",
            "decision_id",
            "subject_id",
            "revision_id",
            name="uq_explanations_org_id_decision_subject_revision",
        ),
        UniqueConstraint("organization_id", "revision_id"),
        ForeignKeyConstraint(
            ["organization_id", "revision_id", "decision_id", "subject_id"],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','COMPLETED','LIMITED','FAILED','SUPERSEDED')",
            name="status_valid",
        ),
        CheckConstraint("result_version >= 0", name="result_version_nonnegative"),
        Index(
            "uq_explanations_current_decision",
            "organization_id",
            "decision_id",
            unique=True,
            postgresql_where=text("current IS TRUE"),
        ),
    )


class ExplanationJob(Base, TimestampMixin):
    __tablename__ = "explanation_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="QUEUED")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(120))
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','DONE','DEAD','SUPERSEDED')", name="status_valid"
        ),
        CheckConstraint(
            "attempts >= 0 AND max_attempts > 0 AND fencing_token >= 0",
            name="attempts_valid",
        ),
        Index("ix_explanation_jobs_claim", "status", "available_at", "locked_until"),
    )


class EvidenceRecord(Base, TimestampMixin):
    __tablename__ = "evidence_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    field_names: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resource_version: Mapped[str] = mapped_column(String(100), nullable=False)
    permission_code: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "revision_id", "subject_id"],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("evidence_hash ~ '^[0-9a-f]{64}$'", name="evidence_hash_format"),
    )


class Projection(Base, TimestampMixin):
    __tablename__ = "projections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    result_version: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str | None] = mapped_column(String(20))
    projection: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    projection_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "explanation_id", "subject_id"),
        UniqueConstraint("organization_id", "explanation_id", "result_version", "rule_version"),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "mode IS NULL OR mode IN ('FACTS_ONLY','INDEPENDENT','VERIFIED')", name="mode_valid"
        ),
        CheckConstraint("projection_hash ~ '^[0-9a-f]{64}$'", name="projection_hash_format"),
    )


class Scenario(Base, TimestampMixin):
    __tablename__ = "scenarios"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    base_revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    base_version: Mapped[int] = mapped_column(Integer, nullable=False)
    patch: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "base_revision_id", "decision_id", "subject_id"],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id", "base_revision_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
                "creditshield.explanations.revision_id",
            ],
            name="fk_scenarios_explanation_revision_match",
            ondelete="RESTRICT",
        ),
        CheckConstraint("base_version > 0", name="base_version_positive"),
        CheckConstraint("status IN ('SUPPORTED','UNSUPPORTED','FAILED')", name="status_valid"),
    )


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="ACTIVE")
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "subject_id"),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "revision_id", "decision_id", "subject_id"],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id", "revision_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
                "creditshield.explanations.revision_id",
            ],
            name="fk_conversations_explanation_revision_match",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        CheckConstraint("status IN ('ACTIVE','EXPIRED','CLOSED')", name="status_valid"),
    )


class ConversationMessage(Base, TimestampMixin):
    __tablename__ = "conversation_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(12), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(40))
    idempotency_ref: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    __table_args__ = (
        UniqueConstraint("organization_id", "conversation_id", "sequence"),
        ForeignKeyConstraint(
            ["organization_id", "conversation_id", "subject_id"],
            [
                "creditshield.conversations.organization_id",
                "creditshield.conversations.id",
                "creditshield.conversations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("sequence > 0", name="sequence_positive"),
        CheckConstraint("role IN ('USER','ASSISTANT','SYSTEM')", name="role_valid"),
    )


class Review(Base, TimestampMixin):
    __tablename__ = "reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, server_default="CREATED")
    state_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    frozen: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("organization_id", "id", "subject_id"),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state_version > 0", name="state_version_positive"),
        CheckConstraint(
            "state IN ('CREATED','QUEUED','DELIVERED','IN_REVIEW',"
            "'ADDITIONAL_INFO_REQUIRED','RESOLVED','REJECTED','CANCELLED')",
            name="state_valid",
        ),
    )


class ReviewEvent(Base, TimestampMixin):
    __tablename__ = "review_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    review_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_version: Mapped[int] = mapped_column(Integer, nullable=False)
    resulting_state: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "event_id"),
        ForeignKeyConstraint(
            ["organization_id", "review_id", "subject_id"],
            [
                "creditshield.reviews.organization_id",
                "creditshield.reviews.id",
                "creditshield.reviews.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("expected_version > 0", name="expected_version_positive"),
    )


class IdempotencyRecord(Base, TimestampMixin):
    __tablename__ = "idempotency_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    operation_id: Mapped[str] = mapped_column(String(100), nullable=False)
    target_key: Mapped[str] = mapped_column(String(160), nullable=False, server_default="")
    key_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "integration_id",
            "operation_id",
            "target_key",
            "key_hash",
            name="uq_idempotency_scope_key",
        ),
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_format"),
        CheckConstraint("response_status BETWEEN 200 AND 299", name="response_status_valid"),
        Index("ix_idempotency_expiry", "expires_at"),
    )


class ServiceAPIKey(Base, TimestampMixin):
    __tablename__ = "service_api_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    verification_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    token_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    environment: Mapped[str] = mapped_column(String(12), nullable=False)
    permissions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_from_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "id", "integration_id"),
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "rotated_from_id", "integration_id"],
            [
                "creditshield.service_api_keys.organization_id",
                "creditshield.service_api_keys.id",
                "creditshield.service_api_keys.integration_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("environment IN ('test','production')", name="environment_valid"),
        Index("ix_service_api_keys_org_integration", "organization_id", "integration_id"),
        Index(
            "uq_service_api_keys_rotated_from_id",
            "rotated_from_id",
            unique=True,
            postgresql_where=text("rotated_from_id IS NOT NULL"),
        ),
    )


class AuditEvent(Base, TimestampMixin):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(160), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(60), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(160), nullable=False)
    resource_version: Mapped[str | None] = mapped_column(String(100))
    evidence_refs: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    check_result: Mapped[str] = mapped_column(String(20), nullable=False)
    metadata_safe: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "actor_type IN ('SERVICE','WORKER','SYSTEM','ADMIN')", name="actor_type_valid"
        ),
        CheckConstraint("check_result IN ('ALLOWED','DENIED','FAILED')", name="check_result_valid"),
        Index("ix_audit_events_org_created", "organization_id", "created_at"),
        Index(
            "ix_audit_events_org_integration_created",
            "organization_id",
            "integration_id",
            "created_at",
        ),
    )


class DeliveryToken(Base, TimestampMixin):
    __tablename__ = "delivery_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    projection_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(100), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "projection_id", "explanation_id", "subject_id"],
            [
                "creditshield.projections.organization_id",
                "creditshield.projections.id",
                "creditshield.projections.explanation_id",
                "creditshield.projections.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "revision_id", "decision_id", "subject_id"],
            [
                "creditshield.decision_revisions.organization_id",
                "creditshield.decision_revisions.id",
                "creditshield.decision_revisions.decision_id",
                "creditshield.decision_revisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id", "revision_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
                "creditshield.explanations.revision_id",
            ],
            name="fk_delivery_tokens_explanation_revision_match",
            ondelete="RESTRICT",
        ),
        CheckConstraint("expires_at > issued_at", name="expiry_after_issue"),
    )


class DeliveryReceipt(Base, TimestampMixin):
    __tablename__ = "delivery_receipts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    explanation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    delivery_id: Mapped[str] = mapped_column(String(160), nullable=False)
    projection_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(100), nullable=False)
    displayed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "delivery_id"),
        UniqueConstraint("organization_id", "id", "decision_id", "subject_id"),
        ForeignKeyConstraint(
            ["organization_id", "explanation_id", "decision_id", "subject_id"],
            [
                "creditshield.explanations.organization_id",
                "creditshield.explanations.id",
                "creditshield.explanations.decision_id",
                "creditshield.explanations.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "decision_id", "subject_id"],
            [
                "creditshield.decisions.organization_id",
                "creditshield.decisions.id",
                "creditshield.decisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "projection_id", "explanation_id", "subject_id"],
            [
                "creditshield.projections.organization_id",
                "creditshield.projections.id",
                "creditshield.projections.explanation_id",
                "creditshield.projections.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("payload_hash ~ '^[0-9a-f]{64}$'", name="payload_hash_format"),
    )


class UsageOperation(Base, TimestampMixin):
    __tablename__ = "usage_operations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    operation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "decision_id"),
        ForeignKeyConstraint(
            ["organization_id", "receipt_id", "decision_id", "subject_id"],
            [
                "creditshield.delivery_receipts.organization_id",
                "creditshield.delivery_receipts.id",
                "creditshield.delivery_receipts.decision_id",
                "creditshield.delivery_receipts.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "decision_id", "subject_id"],
            [
                "creditshield.decisions.organization_id",
                "creditshield.decisions.id",
                "creditshield.decisions.subject_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("operation_type = 'CLIENT_DISPLAYED'", name="operation_type_valid"),
    )


class OutboxEvent(Base, TimestampMixin):
    __tablename__ = "outbox_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(80), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="8")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(120))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('PENDING','RUNNING','DELIVERED','DEAD','SUPERSEDED')",
            name="status_valid",
        ),
        CheckConstraint(
            "attempts >= 0 AND max_attempts > 0 AND fencing_token >= 0",
            name="attempts_valid",
        ),
        Index("ix_outbox_pending", "status", "available_at"),
        Index(
            "ix_outbox_dispatch_claim",
            "status",
            "available_at",
            "created_at",
            postgresql_where=text("event_type = 'explanation.ready'"),
        ),
        Index(
            "ix_outbox_org_integration_status_available",
            "organization_id",
            "integration_id",
            "status",
            "available_at",
        ),
        Index(
            "uq_outbox_ready_business_event",
            "organization_id",
            text("(payload->>'decision_id')"),
            text("(payload->>'revision_id')"),
            text("(payload->>'result_version')"),
            unique=True,
            postgresql_where=text("event_type = 'explanation.ready'"),
        ),
    )


class ResourceVersion(Base, TimestampMixin):
    __tablename__ = "resource_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    resource_type: Mapped[str] = mapped_column(String(60), nullable=False)
    resource_key: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[str] = mapped_column(String(100), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    __table_args__ = (
        UniqueConstraint("organization_id", "resource_type", "resource_key", "version"),
        ForeignKeyConstraint(
            ["organization_id"], ["creditshield.organizations.id"], ondelete="RESTRICT"
        ),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash_format"),
        CheckConstraint("status IN ('ACTIVE','REVOKED','RETIRED')", name="status_valid"),
    )


class RetentionPolicy(Base, TimestampMixin):
    __tablename__ = "retention_policies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    retention_days: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    __table_args__ = (
        UniqueConstraint("organization_id", "category"),
        ForeignKeyConstraint(
            ["organization_id"], ["creditshield.organizations.id"], ondelete="RESTRICT"
        ),
        CheckConstraint(
            "retention_days IS NULL OR retention_days > 0", name="retention_days_positive"
        ),
        CheckConstraint("action IN ('DELETE','ANONYMIZE','RESTRICT')", name="action_valid"),
    )


class DeletionRequest(Base, TimestampMixin):
    __tablename__ = "deletion_requests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    integration_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    reason_code: Mapped[str] = mapped_column(String(80), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "subject_id"],
            ["creditshield.subjects.organization_id", "creditshield.subjects.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('PENDING','IN_PROGRESS','COMPLETED','BLOCKED')", name="status_valid"
        ),
        Index(
            "ix_deletion_requests_org_integration_subject",
            "organization_id",
            "integration_id",
            "subject_id",
        ),
    )


class DisclosurePolicy(Base, TimestampMixin):
    """Immutable, versioned disclosure rules for one organization integration."""

    __tablename__ = "disclosure_policies"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    integration_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    version: Mapped[str] = mapped_column(String(96), primary_key=True)
    policy_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    policy_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="DRAFT")
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(160), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "integration_id"],
            ["creditshield.integrations.organization_id", "creditshield.integrations.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("version = policy_json ->> 'version'", name="version_matches_json"),
        CheckConstraint("policy_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("status IN ('DRAFT','ACTIVE','REVOKED')", name="status_valid"),
        CheckConstraint(
            "expires_at IS NULL OR expires_at > effective_at", name="expiry_after_effective"
        ),
        CheckConstraint("actor_type IN ('ADMIN','SYSTEM')", name="actor_type_valid"),
        CheckConstraint("length(btrim(actor_id)) > 0", name="actor_id_nonempty"),
        Index(
            "uq_disclosure_policies_one_active",
            "organization_id",
            "integration_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index(
            "ix_disclosure_policies_current_lookup",
            "organization_id",
            "integration_id",
            "effective_at",
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )
