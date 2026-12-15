"""Real-PostgreSQL tests for tenant isolation, trusted scopes and concurrency."""

from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.audit import append_audit_event
from creditshield.adapters.persistence.authorization import (
    bind_client_subject,
    register_client_subject,
    resolve_client_subject,
)
from creditshield.adapters.persistence.credentials import (
    InvalidServiceCredential,
    issue_api_key,
    revoke_api_key,
    rotate_api_key,
    verify_api_key,
)
from creditshield.adapters.persistence.decisions import (
    RevisionConflict,
    StoredDecision,
    append_decision_revision,
    next_decision_context_version,
    register_decision,
    register_decision_context,
)
from creditshield.adapters.persistence.idempotency import (
    IdempotencyConflict,
    reserve_idempotency,
)
from creditshield.adapters.persistence.jobs import (
    ClaimedExplanationJob,
    claim_next_explanation_job,
    complete_explanation_job,
)
from creditshield.adapters.persistence.models import (
    AuditEvent,
    Conversation,
    Decision,
    DecisionContext,
    DecisionRevision,
    DeletionRequest,
    DeliveryToken,
    Explanation,
    ExplanationJob,
    Integration,
    Organization,
    OutboxEvent,
    Projection,
    RetentionPolicy,
    Scenario,
    ServiceAPIKey,
    Subject,
)
from creditshield.adapters.persistence.retention import execute_deletion_request
from creditshield.adapters.persistence.scope import TenantScope
from creditshield.adapters.persistence.typed_projection_codec import serialize_typed_material
from creditshield.api.main import create_app
from creditshield.domain.canonical_json import (
    canonical_json_text,
    canonical_sha256,
    decision_data_hash,
    parse_decimal_lexeme,
)
from creditshield.domain.explanations import (
    CatalogEntry,
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ExplanationCatalog,
    ModelAvailability,
    VerifiedFact,
)
from creditshield.domain.features import FEATURE_KEYS

API_PEPPER = "postgres-integration-test-pepper-000000000000"


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for PostgreSQL storage tests")
    return value


def _typed_test_projection(
    *, decision_id: UUID, revision_id: UUID, snapshot_hash: str, profile_version: str
) -> tuple[dict[str, object], str]:
    observed_at = datetime(2026, 12, 1, tzinfo=UTC)
    evidence_id = "synthetic-storage-evidence"
    title = "Synthetic monthly income"
    explanation = "Synthetic evidence used only by the PostgreSQL storage test."
    fact = VerifiedFact(
        assertion_id="synthetic-storage-income",
        field="MonthlyIncome",
        value=1200,
        unit="currency",
        title=title,
        explanation=explanation,
        evidence_refs=(evidence_id,),
    )
    snapshot = DecisionSnapshot(
        decision_id=str(decision_id),
        revision_id=str(revision_id),
        revision_version=1,
        decision_at=observed_at,
        snapshot_hash=snapshot_hash,
        facts=(fact,),
        model_availability=ModelAvailability.NOT_EXPECTED,
        profile_version=profile_version,
        policy_version="synthetic-storage-policy-v1",
        catalog_version="synthetic-storage-catalog-v1",
    )
    evidence = (
        EvidenceRecord(
            evidence_id=evidence_id,
            decision_id=str(decision_id),
            source_id="synthetic-storage-bank",
            field_refs=("MonthlyIncome",),
            observed_at=observed_at,
            rule_or_formula="BANK_FEATURE_FIELD",
            version="synthetic-storage-resource-v1",
            permission_id="feature:read",
            status=EvidenceStatus.VERIFIED,
        ),
    )
    catalog = ExplanationCatalog(
        version="synthetic-storage-catalog-v1",
        entries=(CatalogEntry("fact:MonthlyIncome", title, explanation),),
    )
    projection = serialize_typed_material(snapshot, evidence, catalog)
    return projection, canonical_sha256(projection)


@pytest.mark.postgres
def test_postgresql_storage_security_and_concurrency() -> None:
    admin_url = _url("CREDITSHIELD_TEST_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")

    async def scenario() -> None:
        admin_engine = create_async_engine(admin_url, pool_pre_ping=True)
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(
            api_url,
            pool_size=5,
            max_overflow=0,
            pool_pre_ping=True,
            json_serializer=canonical_json_text,
        )
        api_pool_engine = create_async_engine(
            api_url,
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
            json_serializer=canonical_json_text,
        )
        worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        api_database = SQLAlchemyDatabase(
            api_engine, role="api", api_key_pepper=API_PEPPER, expected_environment="test"
        )
        api_pool_database = SQLAlchemyDatabase(
            api_pool_engine, role="api", api_key_pepper=API_PEPPER, expected_environment="test"
        )
        worker_database = SQLAlchemyDatabase(worker_engine, role="worker")

        org_a, org_b = uuid4(), uuid4()
        integration_a, integration_a2, integration_b = uuid4(), uuid4(), uuid4()
        subject_shared, subject_a2, subject_b2 = uuid4(), uuid4(), uuid4()
        retention_request_id = uuid4()
        deletion_request_a2_id = uuid4()
        deletion_request_legacy_id = uuid4()
        audit_a2_subject_id, audit_a2_unbound_id = uuid4(), uuid4()
        audit_legacy_unbound_id = uuid4()
        outbox_a2_subject_id, outbox_a2_unbound_id = uuid4(), uuid4()
        outbox_legacy_unbound_id = uuid4()
        suspended_org_job_id = uuid4()
        decisions: dict[str, tuple[UUID, UUID, UUID, UUID]] = {}
        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add_all(
                    [
                        Organization(id=org_a, slug=f"test-{org_a.hex}", display_name="Test A"),
                        Organization(id=org_b, slug=f"test-{org_b.hex}", display_name="Test B"),
                    ]
                )
                await session.flush()
                session.add_all(
                    [
                        Integration(
                            id=integration_a,
                            organization_id=org_a,
                            name="Integration A",
                            environment="test",
                            permissions=[
                                "contexts:write",
                                "decisions:write",
                                "decisions:revise",
                                "explanation:read",
                                "review:write",
                            ],
                        ),
                        Integration(
                            id=integration_b,
                            organization_id=org_b,
                            name="Integration B",
                            environment="test",
                            permissions=["contexts:write", "decisions:write", "explanation:read"],
                        ),
                        Integration(
                            id=integration_a2,
                            organization_id=org_a,
                            name="Integration A2",
                            environment="test",
                            permissions=["contexts:write", "decisions:write", "explanation:read"],
                        ),
                        Subject(
                            organization_id=org_a,
                            id=subject_shared,
                            external_ref_hash=b"a" * 32,
                        ),
                        Subject(
                            organization_id=org_b,
                            id=subject_shared,
                            external_ref_hash=b"b" * 32,
                        ),
                        Subject(
                            organization_id=org_a,
                            id=subject_a2,
                            external_ref_hash=b"c" * 32,
                        ),
                        Subject(
                            organization_id=org_b,
                            id=subject_b2,
                            external_ref_hash=b"d" * 32,
                        ),
                    ]
                )
                await session.flush()

                seed_items = [
                    ("a1", org_a, integration_a, subject_shared),
                    ("a3", org_a, integration_a2, subject_shared),
                    ("a4", org_a, integration_a2, subject_a2),
                    ("b1", org_b, integration_b, subject_shared),
                    ("b2", org_b, integration_b, subject_b2),
                ]
                for label, organization_id, integration_id, subject_id in seed_items:
                    context_id, decision_id, revision_id, explanation_id = (
                        uuid4(),
                        uuid4(),
                        uuid4(),
                        uuid4(),
                    )
                    decisions[label] = (context_id, decision_id, revision_id, explanation_id)
                    digest = hashlib.sha256(label.encode()).hexdigest()
                    session.add(
                        DecisionContext(
                            id=context_id,
                            organization_id=organization_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_version=1,
                            operation="REGISTER_DECISION",
                            subject_binding_ref_hash=hashlib.sha256(
                                f"{label}-binding".encode()
                            ).digest(),
                            product_code="TEST_PRODUCT",
                            profile_version="profile-1",
                            trusted_metadata={"bank_event_id": label},
                            data_hash=digest,
                        )
                    )
                    session.add(
                        Decision(
                            id=decision_id,
                            organization_id=organization_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            external_decision_ref_hash=hashlib.sha256(label.encode()).digest(),
                        )
                    )
                    session.add(
                        DecisionRevision(
                            id=revision_id,
                            organization_id=organization_id,
                            decision_id=decision_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=1,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={
                                "MonthlyIncome": 1200,
                                "feature_count": 10,
                                "synthetic": True,
                            },
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        )
                    )
                    session.add(
                        Explanation(
                            id=explanation_id,
                            organization_id=organization_id,
                            decision_id=decision_id,
                            revision_id=revision_id,
                            subject_id=subject_id,
                            status="QUEUED",
                            result_version=1,
                        )
                    )
                    projection_payload, projection_hash = _typed_test_projection(
                        decision_id=decision_id,
                        revision_id=revision_id,
                        snapshot_hash=digest,
                        profile_version="profile-1",
                    )
                    session.add(
                        Projection(
                            id=uuid4(),
                            organization_id=organization_id,
                            subject_id=subject_id,
                            explanation_id=explanation_id,
                            result_version=1,
                            rule_version="creditshield.core-explanation.v1",
                            mode="FACTS_ONLY",
                            projection=projection_payload,
                            projection_hash=projection_hash,
                        )
                    )
                await session.flush()
                for label, organization_id, _integration_id, _subject_id in seed_items:
                    _context_id, decision_id, revision_id, explanation_id = decisions[label]
                    await session.execute(
                        text(
                            "UPDATE creditshield.decisions SET current_revision_id=:revision_id, "
                            "current_version=1 WHERE organization_id=:organization_id "
                            "AND id=:decision_id"
                        ),
                        {
                            "revision_id": revision_id,
                            "organization_id": organization_id,
                            "decision_id": decision_id,
                        },
                    )
                    if label in {"a1", "a3", "b1"}:
                        session.add(
                            ExplanationJob(
                                id=suspended_org_job_id if label == "b1" else uuid4(),
                                organization_id=organization_id,
                                subject_id=_subject_id,
                                explanation_id=explanation_id,
                                status="QUEUED",
                                available_at=(
                                    datetime.now(UTC) - timedelta(minutes=1)
                                    if label in {"a1", "a3"}
                                    else datetime.now(UTC)
                                ),
                                attempts=0,
                                max_attempts=3,
                            )
                        )
                session.add_all(
                    [
                        RetentionPolicy(
                            id=uuid4(),
                            organization_id=org_b,
                            category="decision_revisions",
                            retention_days=365,
                            action="DELETE",
                            legal_hold=True,
                            enabled=True,
                        ),
                        DeletionRequest(
                            id=retention_request_id,
                            organization_id=org_b,
                            integration_id=integration_b,
                            subject_id=subject_shared,
                            category="decision_revisions",
                            status="PENDING",
                            reason_code="CUSTOMER_REQUEST",
                        ),
                        DeletionRequest(
                            id=deletion_request_a2_id,
                            organization_id=org_a,
                            integration_id=integration_a2,
                            subject_id=subject_shared,
                            category="decision_revisions",
                            status="PENDING",
                            reason_code="CUSTOMER_REQUEST",
                        ),
                        DeletionRequest(
                            id=deletion_request_legacy_id,
                            organization_id=org_a,
                            integration_id=None,
                            subject_id=subject_shared,
                            category="decision_revisions",
                            status="PENDING",
                            reason_code="LEGACY_UNBOUND",
                        ),
                        AuditEvent(
                            id=audit_a2_subject_id,
                            organization_id=org_a,
                            integration_id=integration_a2,
                            subject_id=subject_shared,
                            actor_type="SYSTEM",
                            actor_id="integration-a2",
                            action="A2_SUBJECT_AUDIT",
                            resource_type="decision",
                            resource_id=str(decisions["a3"][1]),
                            check_result="ALLOWED",
                        ),
                        AuditEvent(
                            id=audit_a2_unbound_id,
                            organization_id=org_a,
                            integration_id=integration_a2,
                            subject_id=None,
                            actor_type="SYSTEM",
                            actor_id="integration-a2",
                            action="A2_UNBOUND_AUDIT",
                            resource_type="integration",
                            resource_id=str(integration_a2),
                            check_result="ALLOWED",
                        ),
                        AuditEvent(
                            id=audit_legacy_unbound_id,
                            organization_id=org_a,
                            integration_id=None,
                            subject_id=None,
                            actor_type="SYSTEM",
                            actor_id="legacy-import",
                            action="LEGACY_UNBOUND_AUDIT",
                            resource_type="organization",
                            resource_id=str(org_a),
                            check_result="ALLOWED",
                        ),
                        OutboxEvent(
                            id=outbox_a2_subject_id,
                            event_id=uuid4(),
                            organization_id=org_a,
                            integration_id=integration_a2,
                            subject_id=subject_shared,
                            event_type="A2_SUBJECT_EVENT",
                            schema_version="v1",
                            payload={"source": "integration-a2"},
                        ),
                        OutboxEvent(
                            id=outbox_a2_unbound_id,
                            event_id=uuid4(),
                            organization_id=org_a,
                            integration_id=integration_a2,
                            subject_id=None,
                            event_type="A2_UNBOUND_EVENT",
                            schema_version="v1",
                            payload={"source": "integration-a2"},
                        ),
                        OutboxEvent(
                            id=outbox_legacy_unbound_id,
                            event_id=uuid4(),
                            organization_id=org_a,
                            integration_id=None,
                            subject_id=None,
                            event_type="LEGACY_UNBOUND_EVENT",
                            schema_version="v1",
                            payload={"source": "legacy"},
                        ),
                    ]
                )

            # Database constraints require trusted contexts to carry a subject
            # binding and revision contexts to name their decision.
            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        DecisionContext(
                            id=uuid4(),
                            organization_id=org_a,
                            integration_id=integration_a,
                            subject_id=subject_shared,
                            context_version=2,
                            operation="REGISTER_DECISION",
                            product_code="TEST_PRODUCT",
                            profile_version="profile-1",
                            trusted_metadata={},
                            data_hash=hashlib.sha256(b"missing-binding").hexdigest(),
                        )
                    )
                    await session.flush()
            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        DecisionContext(
                            id=uuid4(),
                            organization_id=org_a,
                            integration_id=integration_a,
                            subject_id=subject_shared,
                            context_version=1,
                            operation="REVISE_DECISION",
                            subject_binding_ref_hash=b"b" * 32,
                            product_code="TEST_PRODUCT",
                            profile_version="profile-1",
                            trusted_metadata={},
                            data_hash=hashlib.sha256(b"missing-related-decision").hexdigest(),
                        )
                    )
                    await session.flush()

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                key_a = await issue_api_key(
                    session,
                    organization_id=org_a,
                    integration_id=integration_a,
                    permissions={
                        "contexts:write",
                        "decisions:write",
                        "decisions:revise",
                        "explanation:read",
                        "review:write",
                    },
                    environment="test",
                    pepper=API_PEPPER,
                )
                key_b = await issue_api_key(
                    session,
                    organization_id=org_b,
                    integration_id=integration_b,
                    permissions={"contexts:write", "decisions:write"},
                    environment="test",
                    pepper=API_PEPPER,
                )
                key_a2 = await issue_api_key(
                    session,
                    organization_id=org_a,
                    integration_id=integration_a2,
                    permissions={"contexts:write", "decisions:write"},
                    environment="test",
                    pepper=API_PEPPER,
                )
                key_a_restricted = await issue_api_key(
                    session,
                    organization_id=org_a,
                    integration_id=integration_a,
                    permissions={"contexts:write"},
                    environment="test",
                    pepper=API_PEPPER,
                )

            # Exercise the actual authenticated HTTP route against PostgreSQL. The
            # route rebinds the subject inside the already-authenticated transaction.
            subject_pepper = "route-subject-reference-pepper-0000000000"
            idempotency_pepper = "route-idempotency-pepper-000000000000"
            route_app = create_app(
                Settings(
                    _env_file=None,
                    environment="test",
                    api_key_pepper=SecretStr(API_PEPPER),
                    subject_reference_pepper=SecretStr(subject_pepper),
                    idempotency_key_pepper=SecretStr(idempotency_pepper),
                ),  # type: ignore[call-arg]
                database_health=api_database,
                database=api_database,
                recovery_quarantine=type("OpenQuarantine", (), {"quarantined": False})(),
                disclosure_policy_health=type(
                    "HealthyPolicy", (), {"check": staticmethod(lambda: None)}
                )(),
            )

            async def exercise_context_route() -> None:
                body = {
                    "schema_version": "decision-context.v1",
                    "data_hash": "a" * 64,
                    "subject_ref": "api-route-subject-01",
                    "subject_binding_ref": "api-route-binding-01",
                    "product_code": "TEST_PRODUCT",
                    "profile_version": "profile-1",
                    "target_operation": "REGISTER_DECISION",
                    "trusted_metadata": {
                        "decision_outcome": "DECLINED",
                        "source_system": "integration-test-bank",
                        "external_decision_id": "api-route-decision-01",
                    },
                }
                headers = {
                    "Authorization": f"Bearer {key_a.token}",
                    "Idempotency-Key": "api-route-context-retry-01",
                }
                async with route_app.router.lifespan_context(route_app):
                    transport = httpx.ASGITransport(app=route_app)
                    async with httpx.AsyncClient(
                        transport=transport, base_url="http://testserver"
                    ) as client:
                        created = await client.post(
                            "/v1/decision-contexts", headers=headers, json=body
                        )
                        replayed = await client.post(
                            "/v1/decision-contexts", headers=headers, json=body
                        )
                        changed = await client.post(
                            "/v1/decision-contexts",
                            headers=headers,
                            json={**body, "product_code": "CHANGED_PRODUCT"},
                        )
                assert created.status_code == 201, created.text
                assert replayed.status_code == 201, replayed.text
                assert created.json()["id"] == replayed.json()["id"]
                assert changed.status_code == 409, changed.text
                assert changed.json()["code"] == "IDEMPOTENCY_CONFLICT"

            await exercise_context_route()

            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=key_b.token,
                        pepper="wrong-pepper-000000000000000000000000",
                        expected_environment="test",
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                last_used = await session.scalar(
                    select(ServiceAPIKey.last_used_at).where(
                        ServiceAPIKey.id == key_b.credential_id
                    )
                )
                assert last_used is None

            # HMAC verification, environment binding and one-time raw key handling.
            async with api_database._sessions() as session:
                identity_a = await verify_api_key(
                    session, token=key_a.token, pepper=API_PEPPER, expected_environment="test"
                )
                assert identity_a.organization_id == org_a
                assert identity_a.integration_id == integration_a
                async with api_database._sessions() as session:
                    identity_a_restricted = await verify_api_key(
                        session,
                        token=key_a_restricted.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )
                wrong_pepper_database = SQLAlchemyDatabase(
                    api_engine,
                    role="api",
                    api_key_pepper="wrong-pepper-000000000000000000000000",
                    expected_environment="test",
                )
                with pytest.raises(InvalidServiceCredential):
                    async with wrong_pepper_database.tenant_transaction(
                        service_token=key_a.token, subject_ref_hash=b"a" * 32
                    ):
                        pass
                wrong_environment_database = SQLAlchemyDatabase(
                    api_engine,
                    role="api",
                    api_key_pepper=API_PEPPER,
                    expected_environment="production",
                )
                with pytest.raises(InvalidServiceCredential):
                    async with wrong_environment_database.tenant_transaction(
                        service_token=key_a.token, subject_ref_hash=b"a" * 32
                    ):
                        pass
            async with api_database._sessions() as session:
                await verify_api_key(
                    session, token=key_b.token, pepper=API_PEPPER, expected_environment="test"
                )
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=key_a.token,
                        pepper="wrong-pepper-000000000000000000000000",
                        expected_environment="test",
                    )
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=key_a.token,
                        pepper=API_PEPPER,
                        expected_environment="production",
                    )

            # Tenant RLS uses a private transaction-scope row; user-settable GUCs cannot spoof it.
            async with api_database._sessions() as session:
                await session.execute(text("SET LOCAL ROLE creditshield_api"))
                assert await session.scalar(select(func.count()).select_from(Organization)) == 0
                assert (
                    await session.scalar(text("SELECT creditshield.current_organization_id()"))
                    is None
                )

            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Organization)) == 1
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1
                assert await session.scalar(select(func.count()).select_from(Integration)) == 1
                assert await session.scalar(text("SELECT current_user")) == "creditshield_api"
                await session.execute(
                    text("SELECT set_config('app.organization_id', :org, true)"),
                    {"org": str(org_b)},
                )
                assert await session.scalar(select(func.count()).select_from(Organization)) == 1
                assert (
                    await session.scalar(select(Organization.id).where(Organization.id == org_a))
                    == org_a
                )

            # A second integration inside the same organization shares the
            # pseudonymous subject but cannot read the first integration's
            # decision, explanation or worker job.
            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1
                assert await session.scalar(select(func.count()).select_from(Explanation)) == 1
                assert await session.scalar(select(func.count()).select_from(ExplanationJob)) == 1
            async with api_database.tenant_transaction(
                service_token=key_a2.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1
                assert await session.scalar(select(func.count()).select_from(Explanation)) == 1
                assert await session.scalar(select(func.count()).select_from(ExplanationJob)) == 1

            # Operational records are isolated by organization, integration
            # and exact subject binding, including NULL-subject records.
            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_a2_subject_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_a2_subject_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(DeletionRequest.id).where(
                            DeletionRequest.id == deletion_request_a2_id
                        )
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(DeletionRequest.id).where(
                            DeletionRequest.id == deletion_request_legacy_id
                        )
                    )
                    is None
                )
                result = await execute_deletion_request(
                    session,
                    scope=TenantScope(org_a, subject_shared, integration_a),
                    request_id=deletion_request_a2_id,
                )
                assert result.status == "NOT_FOUND"

            async with api_database.tenant_transaction(
                service_token=key_a2.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_a2_subject_id)
                    )
                    == audit_a2_subject_id
                )
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_a2_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_legacy_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_a2_subject_id)
                    )
                    == outbox_a2_subject_id
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_a2_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_legacy_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(DeletionRequest.id).where(
                            DeletionRequest.id == deletion_request_a2_id
                        )
                    )
                    == deletion_request_a2_id
                )
                assert (
                    await session.scalar(
                        select(DeletionRequest.id).where(
                            DeletionRequest.id == deletion_request_legacy_id
                        )
                    )
                    is None
                )
                result = await execute_deletion_request(
                    session,
                    scope=TenantScope(org_a, subject_shared, integration_a2),
                    request_id=deletion_request_a2_id,
                )
                assert result.status == "BLOCKED"
                assert result.reason == "POLICY_MISSING"

            # NULL-subject records are available only in an integration-scoped
            # transaction that has not been bound to a specific subject.
            async with api_database.tenant_transaction(service_token=key_a2.token) as session:
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_a2_unbound_id)
                    )
                    == audit_a2_unbound_id
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_a2_unbound_id)
                    )
                    == outbox_a2_unbound_id
                )
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.id == audit_legacy_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(OutboxEvent.id).where(OutboxEvent.id == outbox_legacy_unbound_id)
                    )
                    is None
                )
                assert (
                    await session.scalar(
                        select(DeletionRequest.id).where(
                            DeletionRequest.id == deletion_request_legacy_id
                        )
                    )
                    is None
                )

            # Client scope is resolved from the pseudonymous bank reference; a
            # caller cannot substitute another client's UUID or reference hash.
            with pytest.raises(DBAPIError):
                async with api_database.tenant_transaction(
                    service_token=key_a.token, subject_ref_hash=b"d" * 32
                ):
                    pass

            # A key with fewer grants cannot borrow a broader identity object,
            # and it cannot perform decision registration without decisions:write.
            with pytest.raises(PermissionError):
                async with api_database.tenant_transaction(
                    service_token=key_a_restricted.token, subject_ref_hash=b"a" * 32
                ) as session:
                    await register_decision_context(
                        session,
                        identity=identity_a,
                        context_version=2,
                        operation="REGISTER_DECISION",
                        subject_binding_ref_hash=hashlib.sha256(b"restricted-binding").digest(),
                        product_code="TEST_PRODUCT",
                        profile_version="profile-1",
                        trusted_metadata={"bank_event_id": "restricted"},
                        data_hash="0" * 64,
                    )
            with pytest.raises(PermissionError):
                async with api_database.tenant_transaction(
                    service_token=key_a_restricted.token, subject_ref_hash=b"a" * 32
                ) as session:
                    await register_decision(
                        session,
                        identity=identity_a_restricted,
                        external_decision_ref_hash=hashlib.sha256(b"restricted").digest(),
                        context_id=uuid4(),
                        feature_snapshot={},
                        data_hash="0" * 64,
                    )

            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"c" * 32
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1
                assert await session.scalar(select(func.count()).select_from(Decision)) == 0
            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Organization)) == 1
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1

            features = {key: 1 for key in FEATURE_KEYS}
            features["DebtRatio"] = parse_decimal_lexeme("0.940")
            features["MonthlyIncome"] = None
            features["NumberOfDependents"] = None
            initial_hash = decision_data_hash(
                schema_version="creditshield.decision-features.v1",
                operation="REGISTER_DECISION",
                body=features,
            )
            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"c" * 32
            ) as session:
                register_context_id = await register_decision_context(
                    session,
                    identity=identity_a,
                    context_version=1,
                    operation="REGISTER_DECISION",
                    subject_binding_ref_hash=hashlib.sha256(b"a2-binding-v1").digest(),
                    product_code="TEST_PRODUCT",
                    profile_version="profile-1",
                    trusted_metadata={"bank_event_id": "a2-v1"},
                    data_hash=initial_hash,
                )
                registered_a2 = await register_decision(
                    session,
                    identity=identity_a,
                    external_decision_ref_hash=hashlib.sha256(b"bank-a2").digest(),
                    context_id=register_context_id,
                    feature_snapshot=features,
                    data_hash=initial_hash,
                    max_attempts=3,
                )
            decisions["a2"] = (
                register_context_id,
                registered_a2.decision_id,
                registered_a2.revision_id,
                registered_a2.explanation_id,
            )

            async def register_additional_context(label: str) -> tuple[UUID, int]:
                async with api_database.tenant_transaction(
                    service_token=key_a.token, subject_ref_hash=b"c" * 32
                ) as session:
                    context_version = await next_decision_context_version(
                        session, identity=identity_a, operation="REGISTER_DECISION"
                    )
                    context_id = await register_decision_context(
                        session,
                        identity=identity_a,
                        context_version=context_version,
                        operation="REGISTER_DECISION",
                        subject_binding_ref_hash=hashlib.sha256(
                            f"additional-binding-{label}".encode()
                        ).digest(),
                        product_code="TEST_PRODUCT",
                        profile_version="profile-1",
                        trusted_metadata={"bank_event_id": f"additional-{label}"},
                        data_hash=initial_hash,
                    )
                    return context_id, context_version

            additional_contexts = await asyncio.gather(
                register_additional_context("one"), register_additional_context("two")
            )
            assert {version for _, version in additional_contexts} == {2, 3}
            assert len({context_id for context_id, _ in additional_contexts}) == 2

            revised_features = {**features, "age": 2}
            revision_body = {
                "previous_revision_id": str(registered_a2.revision_id),
                "expected_version": 1,
                "reason_code": "BANK_SOURCE_CORRECTION",
                "features": revised_features,
            }
            revision_hash = decision_data_hash(
                schema_version="creditshield.decision-revision.v1",
                operation="REVISE_DECISION",
                body=revision_body,
            )
            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"c" * 32
            ) as session:
                revise_context_id = await register_decision_context(
                    session,
                    identity=identity_a,
                    context_version=1,
                    operation="REVISE_DECISION",
                    related_decision_id=registered_a2.decision_id,
                    subject_binding_ref_hash=hashlib.sha256(b"a2-binding-v2").digest(),
                    product_code="TEST_PRODUCT",
                    profile_version="profile-1",
                    trusted_metadata={"bank_event_id": "a2-v2"},
                    data_hash=revision_hash,
                )

            async def append_revision() -> StoredDecision:
                async with api_database.tenant_transaction(
                    service_token=key_a.token, subject_ref_hash=b"c" * 32
                ) as session:
                    return await append_decision_revision(
                        session,
                        identity=identity_a,
                        decision_id=registered_a2.decision_id,
                        expected_version=1,
                        previous_revision_id=registered_a2.revision_id,
                        reason_code="BANK_SOURCE_CORRECTION",
                        context_id=revise_context_id,
                        feature_snapshot=revised_features,
                        data_hash=revision_hash,
                        max_attempts=3,
                    )

            revision_race = await asyncio.gather(
                append_revision(), append_revision(), return_exceptions=True
            )
            assert sum(isinstance(result, StoredDecision) for result in revision_race) == 1
            assert sum(isinstance(result, RevisionConflict) for result in revision_race) == 1
            revised_a2 = next(
                result for result in revision_race if isinstance(result, StoredDecision)
            )
            decisions["a2"] = (
                register_context_id,
                revised_a2.decision_id,
                revised_a2.revision_id,
                revised_a2.explanation_id,
            )
            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"c" * 32
            ) as session:
                assert (
                    await session.scalar(
                        select(Decision.current_version).where(
                            Decision.id == revised_a2.decision_id
                        )
                    )
                    == 2
                )
                assert (
                    await session.scalar(
                        select(Explanation.status).where(
                            Explanation.id == registered_a2.explanation_id
                        )
                    )
                    == "SUPERSEDED"
                )
                assert (
                    await session.scalar(
                        select(Explanation.current).where(
                            Explanation.id == registered_a2.explanation_id
                        )
                    )
                    is False
                )
                assert (
                    await session.scalar(
                        select(Explanation.current).where(
                            Explanation.id == revised_a2.explanation_id
                        )
                    )
                    is True
                )

            # Derived artifacts must reference the exact immutable revision
            # behind their explanation, even when both revisions share a decision.
            projection_id = uuid4()
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Projection(
                        id=projection_id,
                        organization_id=org_a,
                        subject_id=subject_a2,
                        explanation_id=registered_a2.explanation_id,
                        result_version=1,
                        rule_version="rule-v1",
                        mode="FACTS_ONLY",
                        projection={"status": "UNAVAILABLE"},
                        projection_hash=hashlib.sha256(b"projection-v1").hexdigest(),
                    )
                )

            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        Conversation(
                            id=uuid4(),
                            organization_id=org_a,
                            subject_id=subject_a2,
                            explanation_id=registered_a2.explanation_id,
                            decision_id=registered_a2.decision_id,
                            revision_id=revised_a2.revision_id,
                            expires_at=datetime.now(UTC) + timedelta(hours=1),
                        )
                    )
                    await session.flush()
            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        Scenario(
                            id=uuid4(),
                            organization_id=org_a,
                            subject_id=subject_a2,
                            explanation_id=registered_a2.explanation_id,
                            decision_id=registered_a2.decision_id,
                            base_revision_id=revised_a2.revision_id,
                            base_version=2,
                            patch={},
                            status="SUPPORTED",
                        )
                    )
                    await session.flush()
            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        DeliveryToken(
                            id=uuid4(),
                            organization_id=org_a,
                            subject_id=subject_a2,
                            explanation_id=registered_a2.explanation_id,
                            decision_id=registered_a2.decision_id,
                            revision_id=revised_a2.revision_id,
                            projection_id=projection_id,
                            token_hash=hashlib.sha256(b"wrong-revision-token").digest(),
                            rule_version="rule-v1",
                            issued_at=datetime.now(UTC),
                            expires_at=datetime.now(UTC) + timedelta(minutes=5),
                        )
                    )
                    await session.flush()

            # Reuse a single physical connection across different tenants.
            async with api_pool_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert await session.scalar(select(Organization.id)) == org_a
            async with api_pool_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"d" * 32
            ) as session:
                assert await session.scalar(select(Organization.id)) == org_b
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1
            async with api_pool_database._sessions() as session:
                await session.execute(text("SET LOCAL ROLE creditshield_api"))
                assert (
                    await session.scalar(text("SELECT creditshield.current_organization_id()"))
                    is None
                )

            # Subject lookup/registration runs through narrow SECURITY DEFINER functions.
            async with api_database.tenant_transaction(service_token=key_a.token) as session:
                resolved = await resolve_client_subject(session, external_ref_hash=b"a" * 32)
                assert resolved == subject_shared
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1
            async with api_database.tenant_transaction(service_token=key_a.token) as session:
                registered = await register_client_subject(session, external_ref_hash=b"e" * 32)
                assert registered != subject_shared
                assert await session.scalar(select(func.count()).select_from(Subject)) == 1

            async with api_database.tenant_transaction(
                service_token=key_a.token, subject_ref_hash=b"a" * 32
            ) as session:
                assert (
                    await bind_client_subject(
                        session, identity=identity_a, subject_id=subject_shared
                    )
                ).subject_id == subject_shared

            # Cross-tenant writes are denied by RLS; composite FKs independently reject
            # a privileged insert that binds an org-A decision to an org-B-only subject.
            with pytest.raises(DBAPIError):
                async with api_database.tenant_transaction(
                    service_token=key_a.token, subject_ref_hash=b"a" * 32
                ) as session:
                    session.add(
                        Decision(
                            id=uuid4(),
                            organization_id=org_b,
                            integration_id=integration_b,
                            subject_id=subject_shared,
                            external_decision_ref_hash=hashlib.sha256(b"cross-org").digest(),
                        )
                    )
                    await session.flush()
            with pytest.raises(IntegrityError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        Decision(
                            id=uuid4(),
                            organization_id=org_a,
                            integration_id=integration_a,
                            subject_id=subject_b2,
                            external_decision_ref_hash=hashlib.sha256(b"foreign-subject").digest(),
                        )
                    )
                    await session.flush()

            with pytest.raises(IntegrityError):
                async with api_database.tenant_transaction(
                    service_token=key_b.token, subject_ref_hash=b"b" * 32
                ) as session:
                    session.add(
                        Decision(
                            id=uuid4(),
                            organization_id=org_b,
                            integration_id=integration_b,
                            subject_id=subject_shared,
                            external_decision_ref_hash=hashlib.sha256(b"b1").digest(),
                        )
                    )
                    await session.flush()

            # The API/worker cannot inspect credential hashes or private tenant scopes.
            for statement in (
                "SELECT * FROM creditshield.service_api_keys",
                "SELECT * FROM creditshield_private.tenant_scopes",
            ):
                with pytest.raises(DBAPIError):
                    async with api_database.tenant_transaction(
                        service_token=key_a.token, subject_ref_hash=b"a" * 32
                    ) as session:
                        await session.execute(text(statement))

            # Staged rotation keeps both credentials valid until the old one is
            # explicitly revoked after deployment of the replacement.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                integration = await session.scalar(
                    select(Integration).where(Integration.id == integration_a)
                )
                assert integration is not None
                integration.permissions = ["contexts:write"]
                rotated = await rotate_api_key(
                    session,
                    identity=identity_a,
                    credential_id=key_a.credential_id,
                    pepper=API_PEPPER,
                )
            async with api_database._sessions() as session:
                old_identity_after_rotation = await verify_api_key(
                    session, token=key_a.token, pepper=API_PEPPER, expected_environment="test"
                )
                assert old_identity_after_rotation.credential_id == key_a.credential_id
            async with api_database._sessions() as session:
                rotated_identity = await verify_api_key(
                    session, token=rotated.token, pepper=API_PEPPER, expected_environment="test"
                )
            assert rotated_identity.permissions == frozenset({"contexts:write"})
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(func.count(ServiceAPIKey.id)).where(
                            ServiceAPIKey.rotated_from_id == key_a.credential_id
                        )
                    )
                    == 1
                )
                assert (
                    await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.action == "SERVICE_KEY_ROTATED",
                            AuditEvent.resource_id == str(key_a.credential_id),
                        )
                    )
                    == 1
                )
            # The database must reject a second child even when a privileged
            # writer bypasses the adapter's parent-row rotation lock.
            with pytest.raises(IntegrityError) as duplicate_child_error:
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    session.add(
                        ServiceAPIKey(
                            organization_id=org_a,
                            integration_id=integration_a,
                            key_prefix=f"cs_test_{uuid4().hex[:12]}",
                            verification_hash=hashlib.sha256(uuid4().bytes).digest(),
                            token_digest=hashlib.sha256(uuid4().bytes).digest(),
                            environment="test",
                            permissions=["contexts:write"],
                            rotated_from_id=key_a.credential_id,
                        )
                    )
                    await session.flush()
            assert duplicate_child_error.value.orig.sqlstate == "23505"
            assert (
                duplicate_child_error.value.orig.diag.constraint_name
                == "uq_service_api_keys_rotated_from_id"
            )

            # A unique parent pointer still permits a valid multi-step linear
            # chain: root -> replacement -> next replacement.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                rotated_again = await rotate_api_key(
                    session,
                    identity=rotated_identity,
                    credential_id=rotated.credential_id,
                    pepper=API_PEPPER,
                )
            async with api_database._sessions() as session:
                rotated_again_identity = await verify_api_key(
                    session,
                    token=rotated_again.token,
                    pepper=API_PEPPER,
                    expected_environment="test",
                )
                assert rotated_again_identity.credential_id == rotated_again.credential_id
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(func.count(ServiceAPIKey.id)).where(
                            ServiceAPIKey.rotated_from_id == rotated.credential_id
                        )
                    )
                    == 1
                )
            with pytest.raises(InvalidServiceCredential, match="already has a replacement"):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await rotate_api_key(
                        session,
                        identity=identity_a,
                        credential_id=key_a.credential_id,
                        pepper=API_PEPPER,
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert await revoke_api_key(
                    session, identity=identity_a, credential_id=key_a.credential_id
                )
                revoked_last_used = await session.scalar(
                    select(ServiceAPIKey.last_used_at).where(
                        ServiceAPIKey.id == key_a.credential_id
                    )
                )
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=key_a.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(ServiceAPIKey.last_used_at).where(
                            ServiceAPIKey.id == key_a.credential_id
                        )
                    )
                    == revoked_last_used
                )
                replacement_revoked_at = await session.scalar(
                    select(ServiceAPIKey.revoked_at).where(
                        ServiceAPIKey.id == rotated.credential_id
                    )
                )
                assert replacement_revoked_at is None
            async with api_database._sessions() as session:
                assert (
                    await verify_api_key(
                        session,
                        token=rotated.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )
                ).credential_id == rotated.credential_id
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert await revoke_api_key(
                    session, identity=rotated_identity, credential_id=rotated.credential_id
                )
                assert await revoke_api_key(
                    session, identity=rotated_identity, credential_id=rotated.credential_id
                )
                revoke_audit_count = await session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.action == "SERVICE_KEY_REVOKED",
                        AuditEvent.resource_id == str(rotated.credential_id),
                    )
                )
                assert revoke_audit_count == 1
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=rotated.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )

            # Concurrent rotations of one parent serialize to exactly one child.
            rotation_barrier = asyncio.Barrier(2)

            async def concurrent_rotate():
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await rotation_barrier.wait()
                    return await rotate_api_key(
                        session,
                        identity=identity_a_restricted,
                        credential_id=key_a_restricted.credential_id,
                        pepper=API_PEPPER,
                    )

            concurrent_results = await asyncio.gather(
                concurrent_rotate(), concurrent_rotate(), return_exceptions=True
            )
            staged_replacements = [
                result for result in concurrent_results if not isinstance(result, Exception)
            ]
            rotation_errors = [
                result for result in concurrent_results if isinstance(result, Exception)
            ]
            assert len(staged_replacements) == 1
            assert len(rotation_errors) == 1
            assert isinstance(rotation_errors[0], InvalidServiceCredential)
            staged_replacement = staged_replacements[0]
            async with api_database._sessions() as session:
                assert (
                    await verify_api_key(
                        session,
                        token=key_a_restricted.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )
                ).credential_id == key_a_restricted.credential_id
                staged_identity = await verify_api_key(
                    session,
                    token=staged_replacement.token,
                    pepper=API_PEPPER,
                    expected_environment="test",
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert await revoke_api_key(
                    session,
                    identity=identity_a_restricted,
                    credential_id=key_a_restricted.credential_id,
                )
                assert await revoke_api_key(
                    session,
                    identity=staged_identity,
                    credential_id=staged_replacement.credential_id,
                )

            # Immutable snapshots and audit events are protected by database triggers.
            _context_id, decision_a1, revision_a1, _explanation_id = decisions["a1"]
            with pytest.raises(DBAPIError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await session.execute(
                        text(
                            "UPDATE creditshield.decision_revisions SET reason_code='changed' "
                            "WHERE id=:revision_id"
                        ),
                        {"revision_id": revision_a1},
                    )

            # Two concurrent requests with the same idempotency key yield one insert and one replay.
            request_key = "same-client-request-key"
            expires_at = datetime.now(UTC) + timedelta(hours=2)

            async def reserve(resource_id: UUID):
                async with api_database.tenant_transaction(
                    service_token=key_b.token, subject_ref_hash=b"b" * 32
                ) as session:
                    result = await reserve_idempotency(
                        session,
                        organization_id=org_b,
                        integration_id=integration_b,
                        subject_id=subject_shared,
                        operation_id="createDecision",
                        target_key="external-decision-b1",
                        idempotency_key=request_key,
                        payload={"decision": "declined", "version": 1},
                        resource_type="decision",
                        resource_id=resource_id,
                        response_status=201,
                        expires_at=expires_at,
                        pepper=API_PEPPER,
                    )
                    await asyncio.sleep(0.1)
                    return result

            reservations = await asyncio.gather(reserve(uuid4()), reserve(uuid4()))
            assert sorted(result.replayed for result in reservations) == [False, True]
            assert reservations[0].resource_id == reservations[1].resource_id
            with pytest.raises(IdempotencyConflict):
                async with api_database.tenant_transaction(
                    service_token=key_b.token, subject_ref_hash=b"b" * 32
                ) as session:
                    await reserve_idempotency(
                        session,
                        organization_id=org_b,
                        integration_id=integration_b,
                        subject_id=subject_shared,
                        operation_id="createDecision",
                        target_key="external-decision-b1",
                        idempotency_key=request_key,
                        payload={"decision": "approved", "version": 1},
                        resource_type="decision",
                        resource_id=uuid4(),
                        response_status=201,
                        expires_at=datetime.now(UTC) + timedelta(hours=2),
                        pepper=API_PEPPER,
                    )

            future_now = datetime.now(UTC) + timedelta(days=3)
            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                renewed = await reserve_idempotency(
                    session,
                    organization_id=org_b,
                    integration_id=integration_b,
                    subject_id=subject_shared,
                    operation_id="createDecision",
                    target_key="external-decision-b1",
                    idempotency_key=request_key,
                    payload={"decision": "declined", "version": 1},
                    resource_type="decision",
                    resource_id=uuid4(),
                    response_status=201,
                    expires_at=future_now + timedelta(hours=2),
                    pepper=API_PEPPER,
                    now=future_now,
                )
                assert not renewed.replayed

            # Worker claims are serialized with SKIP LOCKED. A reclaimed lease receives
            # a higher fencing token; the stale worker cannot complete it.
            async def claim(worker_id: str, lease_seconds: int = 60):
                async with worker_sessions() as session, session.begin():
                    return await claim_next_explanation_job(
                        session, worker_id=worker_id, lease_seconds=lease_seconds
                    )

            lease_a, lease_b = await asyncio.gather(claim("worker-a"), claim("worker-b"))
            assert lease_a is not None and lease_b is not None
            assert lease_a.job_id != lease_b.job_id
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(ExplanationJob.status).where(
                            ExplanationJob.id == registered_a2.job_id
                        )
                    )
                    == "SUPERSEDED"
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.explanation_jobs SET locked_until=now()-"
                        "interval '1 second' "
                        "WHERE id=:job_id"
                    ),
                    {"job_id": lease_a.job_id},
                )
            lease_c = await claim("worker-c")
            assert lease_c is not None and lease_c.job_id == lease_a.job_id
            assert lease_c.fencing_token > lease_a.fencing_token
            with pytest.raises(DBAPIError):
                async with worker_database.worker_transaction(
                    job_id=lease_a.job_id, worker_id="worker-a"
                ):
                    pass
            with pytest.raises(DBAPIError):
                async with worker_database.worker_transaction(
                    job_id=lease_c.job_id, worker_id="worker-c"
                ) as session:
                    stale = ClaimedExplanationJob(
                        lease_c.job_id,
                        lease_c.organization_id,
                        lease_c.subject_id,
                        lease_c.integration_id,
                        lease_a.fencing_token,
                    )
                    await complete_explanation_job(
                        session,
                        job=stale,
                        worker_id="worker-c",
                        final_status="DONE",
                    )
            async with worker_database.worker_transaction(
                job_id=lease_c.job_id, worker_id="worker-c"
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1
                await complete_explanation_job(
                    session, job=lease_c, worker_id="worker-c", final_status="DONE"
                )
            with pytest.raises(DBAPIError):
                async with worker_database.worker_transaction(
                    job_id=lease_b.job_id, worker_id="worker-b"
                ) as session:
                    await session.execute(
                        text("UPDATE creditshield.decisions SET status='SUSPENDED' WHERE id=:id"),
                        {"id": decisions["a2"][1]},
                    )

            async with worker_database.worker_transaction(
                job_id=lease_b.job_id, worker_id="worker-b"
            ) as session:
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1
                await complete_explanation_job(
                    session, job=lease_b, worker_id="worker-b", final_status="DONE"
                )

            # A queued job is invisible to claim while its organization is suspended.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                organization_b = await session.get(Organization, org_b, with_for_update=True)
                assert organization_b is not None
                organization_b.status = "SUSPENDED"
            while (unrelated_claim := await claim("worker-suspended-queue")) is not None:
                assert unrelated_claim.organization_id != org_b
                async with worker_database.worker_transaction(
                    job_id=unrelated_claim.job_id, worker_id="worker-suspended-queue"
                ) as session:
                    explanation_id = await session.scalar(
                        select(ExplanationJob.explanation_id).where(
                            ExplanationJob.id == unrelated_claim.job_id
                        )
                    )
                    assert explanation_id is not None
                    projection_count = await session.scalar(
                        select(func.count(Projection.id)).where(
                            Projection.explanation_id == explanation_id,
                            Projection.mode == "FACTS_ONLY",
                            Projection.result_version == 1,
                        )
                    )
                    assert projection_count in {0, 1}
                    await complete_explanation_job(
                        session,
                        job=unrelated_claim,
                        worker_id="worker-suspended-queue",
                        final_status="DONE" if projection_count == 1 else "DEAD",
                        error_code=(None if projection_count == 1 else "NO_TYPED_PROJECTION"),
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                suspended_job = await session.get(ExplanationJob, suspended_org_job_id)
                assert suspended_job is not None
                assert suspended_job.status == "QUEUED"
                assert suspended_job.attempts == 0
                organization_b = await session.get(Organization, org_b, with_for_update=True)
                assert organization_b is not None
                organization_b.status = "ACTIVE"

            # Reactivation makes the same queued job claimable. Suspending it after
            # lease acquisition blocks both scope setup and a completion call even
            # if a previously verified worker scope row is present.
            suspended_lease = await claim("worker-suspended-lease", lease_seconds=300)
            assert suspended_lease is not None
            assert suspended_lease.job_id == suspended_org_job_id
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                organization_b = await session.get(Organization, org_b, with_for_update=True)
                assert organization_b is not None
                organization_b.status = "SUSPENDED"
            with pytest.raises(DBAPIError):
                async with worker_database.worker_transaction(
                    job_id=suspended_lease.job_id, worker_id="worker-suspended-lease"
                ):
                    pass
            with pytest.raises(DBAPIError):
                async with admin_engine.connect() as connection, connection.begin():
                    await connection.execute(
                        text(
                            "INSERT INTO creditshield_private.tenant_scopes "
                            "(backend_pid, transaction_id, actor_role, organization_id, "
                            "integration_id, subject_id) "
                            "VALUES (pg_backend_pid(), txid_current(), 'creditshield_worker', "
                            ":organization_id, :integration_id, :subject_id)"
                        ),
                        {
                            "organization_id": org_b,
                            "integration_id": integration_b,
                            "subject_id": subject_shared,
                        },
                    )
                    await connection.execute(text("SET LOCAL ROLE creditshield_worker"))
                    await connection.execute(
                        text(
                            "SELECT creditshield.complete_explanation_job("
                            ":job_id, :worker_id, :fencing_token, 'DONE', NULL)"
                        ),
                        {
                            "job_id": suspended_lease.job_id,
                            "worker_id": "worker-suspended-lease",
                            "fencing_token": suspended_lease.fencing_token,
                        },
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                suspended_job = await session.get(ExplanationJob, suspended_org_job_id)
                assert suspended_job is not None
                assert suspended_job.status == "RUNNING"
                organization_b = await session.get(Organization, org_b, with_for_update=True)
                assert organization_b is not None
                organization_b.status = "ACTIVE"
            async with worker_database.worker_transaction(
                job_id=suspended_lease.job_id, worker_id="worker-suspended-lease"
            ) as session:
                await complete_explanation_job(
                    session,
                    job=suspended_lease,
                    worker_id="worker-suspended-lease",
                    final_status="DONE",
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                resumed_job = await session.get(ExplanationJob, suspended_org_job_id)
                assert resumed_job is not None
                assert resumed_job.status == "DONE"
                resumed_explanation = await session.get(Explanation, decisions["b1"][3])
                assert resumed_explanation is not None
                assert resumed_explanation.status == "COMPLETED"

            # Integration suspension is enforced independently of organization
            # status. The queue skips that integration but still claims another
            # active tenant's job. A concurrent disable waits for an in-flight
            # worker transaction holding the integration share lock.
            active_integration_job_id = uuid4()
            disabled_integration_job_id = uuid4()
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add_all(
                    [
                        ExplanationJob(
                            id=active_integration_job_id,
                            organization_id=org_a,
                            subject_id=subject_a2,
                            explanation_id=decisions["a4"][3],
                            status="QUEUED",
                            available_at=datetime.now(UTC) - timedelta(minutes=1),
                            attempts=0,
                            max_attempts=3,
                        ),
                        ExplanationJob(
                            id=disabled_integration_job_id,
                            organization_id=org_b,
                            subject_id=subject_b2,
                            explanation_id=decisions["b2"][3],
                            status="QUEUED",
                            available_at=datetime.now(UTC),
                            attempts=0,
                            max_attempts=3,
                        ),
                    ]
                )
                integration_b_record = await session.get(
                    Integration, integration_b, with_for_update=True
                )
                assert integration_b_record is not None
                integration_b_record.status = "SUSPENDED"

            active_integration_lease = await claim("worker-active-integration", lease_seconds=300)
            assert active_integration_lease is not None
            assert active_integration_lease.job_id == active_integration_job_id
            assert active_integration_lease.organization_id == org_a
            assert active_integration_lease.integration_id == integration_a2

            worker_scope_ready = asyncio.Event()
            release_worker_scope = asyncio.Event()
            disable_started = asyncio.Event()

            async def finish_active_integration_job() -> None:
                async with worker_database.worker_transaction(
                    job_id=active_integration_lease.job_id,
                    worker_id="worker-active-integration",
                ) as session:
                    worker_scope_ready.set()
                    await release_worker_scope.wait()
                    await complete_explanation_job(
                        session,
                        job=active_integration_lease,
                        worker_id="worker-active-integration",
                        final_status="DONE",
                    )

            async def suspend_active_integration() -> None:
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    disable_started.set()
                    integration_a2_record = await session.get(
                        Integration, integration_a2, with_for_update=True
                    )
                    assert integration_a2_record is not None
                    integration_a2_record.status = "SUSPENDED"

            worker_task = asyncio.create_task(finish_active_integration_job())
            await worker_scope_ready.wait()
            disable_task = asyncio.create_task(suspend_active_integration())
            await disable_started.wait()
            await asyncio.sleep(0.1)
            assert not disable_task.done()
            release_worker_scope.set()
            await worker_task
            await disable_task
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                integration_a2_record = await session.get(
                    Integration, integration_a2, with_for_update=True
                )
                assert integration_a2_record is not None
                assert integration_a2_record.status == "SUSPENDED"
                integration_a2_record.status = "ACTIVE"

            assert await claim("worker-disabled-integration-queue") is None
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                disabled_job = await session.get(ExplanationJob, disabled_integration_job_id)
                assert disabled_job is not None
                assert disabled_job.status == "QUEUED"
                assert disabled_job.attempts == 0
                integration_b_record = await session.get(
                    Integration, integration_b, with_for_update=True
                )
                assert integration_b_record is not None
                integration_b_record.status = "ACTIVE"

            disabled_integration_lease = await claim(
                "worker-disabled-integration", lease_seconds=300
            )
            assert disabled_integration_lease is not None
            assert disabled_integration_lease.job_id == disabled_integration_job_id
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                integration_b_record = await session.get(
                    Integration, integration_b, with_for_update=True
                )
                assert integration_b_record is not None
                integration_b_record.status = "SUSPENDED"
            with pytest.raises(DBAPIError):
                async with worker_database.worker_transaction(
                    job_id=disabled_integration_lease.job_id,
                    worker_id="worker-disabled-integration",
                ):
                    pass
            with pytest.raises(DBAPIError):
                async with admin_engine.connect() as connection, connection.begin():
                    await connection.execute(
                        text(
                            "INSERT INTO creditshield_private.tenant_scopes "
                            "(backend_pid, transaction_id, actor_role, organization_id, "
                            "integration_id, subject_id) "
                            "VALUES (pg_backend_pid(), txid_current(), 'creditshield_worker', "
                            ":organization_id, :integration_id, :subject_id)"
                        ),
                        {
                            "organization_id": org_b,
                            "integration_id": integration_b,
                            "subject_id": subject_b2,
                        },
                    )
                    await connection.execute(text("SET LOCAL ROLE creditshield_worker"))
                    await connection.execute(
                        text(
                            "SELECT creditshield.complete_explanation_job("
                            ":job_id, :worker_id, :fencing_token, 'DONE', NULL)"
                        ),
                        {
                            "job_id": disabled_integration_lease.job_id,
                            "worker_id": "worker-disabled-integration",
                            "fencing_token": disabled_integration_lease.fencing_token,
                        },
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                disabled_job = await session.get(ExplanationJob, disabled_integration_job_id)
                assert disabled_job is not None
                assert disabled_job.status == "RUNNING"
                integration_b_record = await session.get(
                    Integration, integration_b, with_for_update=True
                )
                assert integration_b_record is not None
                integration_b_record.status = "ACTIVE"
            async with worker_database.worker_transaction(
                job_id=disabled_integration_lease.job_id,
                worker_id="worker-disabled-integration",
            ) as session:
                await complete_explanation_job(
                    session,
                    job=disabled_integration_lease,
                    worker_id="worker-disabled-integration",
                    final_status="DONE",
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                resumed_integration_job = await session.get(
                    ExplanationJob, disabled_integration_job_id
                )
                assert resumed_integration_job is not None
                assert resumed_integration_job.status == "DONE"
                integration_explanation = await session.get(Explanation, decisions["b2"][3])
                assert integration_explanation is not None
                assert integration_explanation.status == "COMPLETED"

            # Mandatory audit writes share the business transaction; unsafe metadata is rejected.
            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                audit_id = await append_audit_event(
                    session,
                    organization_id=org_b,
                    subject_id=subject_shared,
                    actor_type="SERVICE",
                    actor_id=str(key_b.credential_id),
                    action="INTEGRATION_TEST",
                    resource_type="decision",
                    resource_id=str(decisions["b1"][1]),
                    check_result="ALLOWED",
                    metadata_safe={"category": "synthetic_test"},
                )
                assert audit_id
                assert (
                    await session.scalar(
                        select(AuditEvent.integration_id).where(AuditEvent.id == audit_id)
                    )
                    == integration_b
                )
                with pytest.raises(ValueError):
                    await append_audit_event(
                        session,
                        organization_id=org_b,
                        subject_id=subject_shared,
                        actor_type="SERVICE",
                        actor_id="test",
                        action="REDACTED",
                        resource_type="decision",
                        resource_id=str(decisions["b1"][1]),
                        check_result="DENIED",
                        metadata_safe={"api_key": "must-not-be-stored"},
                    )

            with pytest.raises(DBAPIError):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await session.execute(
                        text("UPDATE creditshield.audit_events SET action='MUTATED' WHERE id=:id"),
                        {"id": audit_id},
                    )

            rollback_action = f"ROLLBACK_{uuid4().hex.upper()}"
            with pytest.raises(RuntimeError):
                async with api_database.tenant_transaction(
                    service_token=key_b.token, subject_ref_hash=b"b" * 32
                ) as session:
                    await append_audit_event(
                        session,
                        organization_id=org_b,
                        subject_id=subject_shared,
                        actor_type="SERVICE",
                        actor_id=str(key_b.credential_id),
                        action=rollback_action,
                        resource_type="decision",
                        resource_id=str(decisions["b1"][1]),
                        check_result="DENIED",
                    )
                    raise RuntimeError("force transaction rollback")
            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(AuditEvent)
                        .where(AuditEvent.action == rollback_action)
                    )
                    == 0
                )

            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                deletion_result = await execute_deletion_request(
                    session,
                    scope=TenantScope(org_b, subject_shared, integration_b),
                    request_id=retention_request_id,
                )
                assert deletion_result.status == "BLOCKED"
                assert deletion_result.reason == "LEGAL_HOLD_ACTIVE"
            async with api_database.tenant_transaction(
                service_token=key_b.token, subject_ref_hash=b"b" * 32
            ) as session:
                persisted_status = await session.scalar(
                    select(DeletionRequest.status).where(DeletionRequest.id == retention_request_id)
                )
                assert persisted_status == "BLOCKED"
                assert await session.scalar(select(func.count()).select_from(Decision)) == 1

            # Integration permission changes immediately reduce or revoke the
            # effective grants attached to an already-issued key.
            original_integration_permissions = [
                "contexts:write",
                "decisions:write",
                "explanation:read",
            ]
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                integration = await session.scalar(
                    select(Integration).where(Integration.id == integration_a2)
                )
                assert integration is not None
                integration.permissions = ["contexts:write"]
            async with api_database._sessions() as session:
                reduced_identity = await verify_api_key(
                    session,
                    token=key_a2.token,
                    pepper=API_PEPPER,
                    expected_environment="test",
                )
                assert reduced_identity.permissions == frozenset({"contexts:write"})
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                integration = await session.scalar(
                    select(Integration).where(Integration.id == integration_a2)
                )
                assert integration is not None
                integration.permissions = []
                no_grants_last_used = await session.scalar(
                    select(ServiceAPIKey.last_used_at).where(
                        ServiceAPIKey.id == key_a2.credential_id
                    )
                )
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential, match="no active permissions"):
                    await verify_api_key(
                        session,
                        token=key_a2.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(ServiceAPIKey.last_used_at).where(
                            ServiceAPIKey.id == key_a2.credential_id
                        )
                    )
                    == no_grants_last_used
                )
                integration = await session.scalar(
                    select(Integration).where(Integration.id == integration_a2)
                )
                assert integration is not None
                integration.permissions = original_integration_permissions

            # Organization suspension invalidates an existing, active key at
            # every database entry point, including direct scope setup and key touch.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.organizations SET status='SUSPENDED' "
                        "WHERE id=(SELECT organization_id FROM creditshield.service_api_keys "
                        "WHERE id=:credential_id)"
                    ),
                    {"credential_id": key_a2.credential_id},
                )
                previous_last_used = await session.scalar(
                    select(ServiceAPIKey.last_used_at).where(
                        ServiceAPIKey.id == key_a2.credential_id
                    )
                )

            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session,
                        token=key_a2.token,
                        pepper=API_PEPPER,
                        expected_environment="test",
                    )

            with pytest.raises(DBAPIError):
                async with api_database._sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_api"))
                    await session.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope(:token, :subject_hash, false)"
                        ),
                        {"token": key_a2.token, "subject_hash": b"a" * 32},
                    )

            async with api_database._sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_api"))
                await session.execute(
                    text("SELECT creditshield.touch_service_key(:token)"),
                    {"token": key_a2.token},
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        select(ServiceAPIKey.last_used_at).where(
                            ServiceAPIKey.id == key_a2.credential_id
                        )
                    )
                    == previous_last_used
                )

            # Role attributes, forced RLS, policies and append-only triggers are catalog checked.
            async with admin_engine.connect() as connection:
                role_rows = (
                    await connection.execute(
                        text(
                            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname IN ('creditshield_api','creditshield_worker',"
                            "'creditshield_migrator') ORDER BY rolname"
                        )
                    )
                ).all()
                assert role_rows == [
                    ("creditshield_api", False, False),
                    ("creditshield_migrator", False, True),
                    ("creditshield_worker", False, False),
                ]
                memberships = (
                    await connection.execute(
                        text(
                            "SELECT member.rolname, granted.rolname "
                            "FROM pg_auth_members m "
                            "JOIN pg_roles member ON member.oid=m.member "
                            "JOIN pg_roles granted ON granted.oid=m.roleid "
                            "WHERE member.rolname IN ('creditshield_api_login', "
                            "'creditshield_worker_login', 'creditshield_migrator_login') "
                            "ORDER BY member.rolname, granted.rolname"
                        )
                    )
                ).all()
                assert memberships == [
                    ("creditshield_api_login", "creditshield_api"),
                    ("creditshield_migrator_login", "creditshield_migrator"),
                    ("creditshield_worker_login", "creditshield_worker"),
                ]
                rls_counts = (
                    await connection.execute(
                        text(
                            "SELECT count(*), count(*) FILTER (WHERE relrowsecurity "
                            "AND relforcerowsecurity) FROM pg_class "
                            "WHERE relnamespace='creditshield'::regnamespace AND relkind='r'"
                        )
                    )
                ).one()
                assert rls_counts == (26, 26)
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM pg_policies WHERE schemaname='creditshield'")
                    )
                    == 26
                )
                trigger_rows = (
                    await connection.execute(
                        text(
                            "SELECT t.tgname, c.relname FROM pg_trigger t "
                            "JOIN pg_class c ON c.oid=t.tgrelid "
                            "WHERE c.relnamespace='creditshield'::regnamespace "
                            "AND NOT t.tgisinternal ORDER BY t.tgname"
                        )
                    )
                ).all()
                assert trigger_rows == sorted(
                    [
                        ("immutable_decision_contexts", "decision_contexts"),
                        ("immutable_decision_revisions", "decision_revisions"),
                        ("immutable_evidence_records", "evidence_records"),
                        ("immutable_projections", "projections"),
                        ("immutable_audit_events", "audit_events"),
                        ("immutable_delivery_receipts", "delivery_receipts"),
                        ("immutable_usage_operations", "usage_operations"),
                        ("immutable_review_events", "review_events"),
                        ("guard_disclosure_policy_mutation", "disclosure_policies"),
                        ("verify_disclosure_policy_hash", "disclosure_policies"),
                    ]
                )
                assert not await connection.scalar(
                    text(
                        "SELECT has_table_privilege('creditshield_api', "
                        "'creditshield.service_api_keys', 'SELECT')"
                    )
                )
                assert not await connection.scalar(
                    text(
                        "SELECT has_table_privilege('creditshield_worker', "
                        "'creditshield.explanation_jobs', 'UPDATE')"
                    )
                )
                assert not await connection.scalar(
                    text(
                        "SELECT has_schema_privilege('creditshield_api', "
                        "'creditshield_private', 'USAGE')"
                    )
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT count(*) FROM pg_default_acl d "
                            "JOIN pg_namespace n ON n.oid=d.defaclnamespace "
                            "CROSS JOIN LATERAL aclexplode(d.defaclacl) acl "
                            "WHERE d.defaclrole='creditshield_migrator'::regrole "
                            "AND n.nspname='creditshield' AND d.defaclobjtype='f' "
                            "AND acl.grantee=0 AND acl.privilege_type='EXECUTE'"
                        )
                    )
                    == 0
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT count(*) FROM pg_default_acl d "
                            "JOIN pg_namespace n ON n.oid=d.defaclnamespace "
                            "CROSS JOIN LATERAL aclexplode(d.defaclacl) acl "
                            "WHERE d.defaclrole='creditshield_migrator'::regrole "
                            "AND n.nspname='creditshield' AND d.defaclobjtype='r' "
                            "AND acl.grantee IN ('creditshield_api'::regrole, "
                            "'creditshield_worker'::regrole)"
                        )
                    )
                    == 0
                )

            # A suspended organization cannot receive or rotate credentials,
            # and its previously issued tokens stop authenticating immediately.
            async with api_database._sessions() as session:
                identity_b = await verify_api_key(
                    session, token=key_b.token, pepper=API_PEPPER, expected_environment="test"
                )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                organization_b = await session.get(Organization, org_b, with_for_update=True)
                assert organization_b is not None
                organization_b.status = "SUSPENDED"
            with pytest.raises(InvalidServiceCredential, match="organization is unavailable"):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await issue_api_key(
                        session,
                        organization_id=org_b,
                        integration_id=integration_b,
                        permissions={"contexts:write"},
                        environment="test",
                        pepper=API_PEPPER,
                    )
            with pytest.raises(InvalidServiceCredential, match="organization is unavailable"):
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await rotate_api_key(
                        session,
                        identity=identity_b,
                        credential_id=key_b.credential_id,
                        pepper=API_PEPPER,
                    )
            async with api_database._sessions() as session:
                with pytest.raises(InvalidServiceCredential):
                    await verify_api_key(
                        session, token=key_b.token, pepper=API_PEPPER, expected_environment="test"
                    )

        finally:
            await api_database.close()
            await api_pool_database.close()
            await worker_database.close()
            await migration_engine.dispose()
            await api_pool_engine.dispose()
            await admin_engine.dispose()

    asyncio.run(scenario())
