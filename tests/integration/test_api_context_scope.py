"""PostgreSQL tenant binding through DecisionContext and disclosure policy isolation."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.ops.recovery import (
    FileRecoveryJournal,
    Reconciliation,
    RestoreQuarantine,
)
from creditshield.api.main import create_app
from creditshield.domain.canonical_json import decision_data_hash, parse_json_preserving_numbers

_API_PERMISSIONS = ["contexts:write", "decisions:write", "explanations:read"]


def _required_url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for API context-scope PostgreSQL tests")
    return value


def _policy(version: str) -> dict[str, object]:
    return {
        "version": version,
        "allowed_permission_ids": ["explanation:read"],
        "allowed_source_ids": ["synthetic:test"],
        "allowed_fact_fields": ["DebtRatio"],
        "allowed_reason_codes": [],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["synthetic-profile-v1"],
        "allowed_catalog_versions": ["synthetic-catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {"DebtRatio": "1.25"},
        "allow_official_reasons": False,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _api_features() -> dict[str, object]:
    return {
        "RevolvingUtilizationOfUnsecuredLines": 0.73,
        "age": 37,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.42,
        "MonthlyIncome": 62000,
        "NumberOfOpenCreditLinesAndLoans": 3,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }


def _api_features_hash(features: dict[str, object]) -> str:
    parsed = parse_json_preserving_numbers(json.dumps(features, separators=(",", ":")))
    return decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=parsed,
    )


def _initialize_recovery_state(root: Path) -> RestoreQuarantine:
    journal = FileRecoveryJournal(root / "journal.jsonl")
    quarantine = RestoreQuarantine(root / "quarantine.json", journal)
    quarantine.quarantine("ASGI_CONTEXT_SCOPE_INTEGRATION_TEST")
    journal_id = f"context-scope-{uuid4().hex}"
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": journal_id,
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(Reconciliation(journal_id, 0, 0, 0, True))
    assert not quarantine.quarantined
    return quarantine


@pytest.mark.postgres
def test_context_scope_and_disclosure_policy_are_tenant_bound_and_fail_closed() -> None:
    migration_url = _required_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _required_url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _required_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    admin_url = _required_url("CREDITSHIELD_TEST_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(api_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        admin_engine = create_async_engine(admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)

        organization_a, organization_b = uuid4(), uuid4()
        integration_a, integration_b, integration_future, integration_missing = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        subject_a, subject_b = uuid4(), uuid4()
        context_a, context_b, context_future, context_missing = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        token_a = f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}"
        token_b = f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}"
        token_future = f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}"
        token_missing = f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}"
        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for organization_id, slug in (
                    (organization_a, "context-a"),
                    (organization_b, "context-b"),
                ):
                    await session.execute(
                        text("""INSERT INTO creditshield.organizations
                            (id, slug, display_name, status)
                            VALUES (:id, :slug, :name, 'ACTIVE')"""),
                        {
                            "id": organization_id,
                            "slug": f"{slug}-{organization_id.hex}",
                            "name": slug,
                        },
                    )
                for integration_id, organization_id, name in (
                    (integration_a, organization_a, "A"),
                    (integration_future, organization_a, "future"),
                    (integration_missing, organization_a, "missing"),
                    (integration_b, organization_b, "B"),
                ):
                    await session.execute(
                        text("""INSERT INTO creditshield.integrations
                            (id, organization_id, name, environment, status, permissions)
                            VALUES (:id, :org, :name, 'test', 'ACTIVE',
                                    jsonb_build_array('decisions:write','explanation:read'))"""),
                        {"id": integration_id, "org": organization_id, "name": name},
                    )
                for organization_id, subject_id, ref in (
                    (organization_a, subject_a, b"subject-a"),
                    (organization_b, subject_b, b"subject-b"),
                ):
                    await session.execute(
                        text("""INSERT INTO creditshield.subjects
                            (organization_id, id, external_ref_hash, status)
                            VALUES (:org, :id, :ref_hash, 'ACTIVE')"""),
                        {
                            "org": organization_id,
                            "id": subject_id,
                            "ref_hash": hashlib.sha256(ref).digest(),
                        },
                    )
                for context_id, organization_id, integration_id, subject_id in (
                    (context_a, organization_a, integration_a, subject_a),
                    (context_b, organization_b, integration_b, subject_b),
                    (context_future, organization_a, integration_future, subject_a),
                    (context_missing, organization_a, integration_missing, subject_a),
                ):
                    await session.execute(
                        text("""INSERT INTO creditshield.decision_contexts
                            (id, organization_id, integration_id, subject_id, context_version,
                             operation, related_decision_id, subject_binding_ref_hash,
                             product_code, profile_version, trusted_metadata, data_hash)
                            VALUES (:id, :org, :integration, :subject, 1, 'REGISTER_DECISION',
                                    NULL, :binding_hash, 'synthetic-product',
                                    'synthetic-profile-v1', '{}'::jsonb, :data_hash)"""),
                        {
                            "id": context_id,
                            "org": organization_id,
                            "integration": integration_id,
                            "subject": subject_id,
                            "binding_hash": hashlib.sha256(str(subject_id).encode()).digest(),
                            "data_hash": hashlib.sha256(str(context_id).encode()).hexdigest(),
                        },
                    )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                for organization_id, integration_id, service_token in (
                    (organization_a, integration_a, token_a),
                    (organization_b, integration_b, token_b),
                    (organization_a, integration_future, token_future),
                    (organization_a, integration_missing, token_missing),
                ):
                    issued_id = await connection.scalar(
                        text("""SELECT creditshield.key_admin_issue(
                            :org, :integration, :prefix, :verification_hash, :token_digest,
                            'test', jsonb_build_array('decisions:write','explanation:read'),
                            NULL, NULL)"""),
                        {
                            "org": organization_id,
                            "integration": integration_id,
                            "prefix": service_token.rsplit("_", 1)[0],
                            "verification_hash": hashlib.sha256(
                                f"verification:{integration_id}".encode()
                            ).digest(),
                            "token_digest": hashlib.sha256(service_token.encode()).digest(),
                        },
                    )
                    assert issued_id is not None

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for integration_id, policy_version, effective_delta, expiry_delta in (
                    (integration_a, "synthetic-active-v1", "-1 hour", "+1 hour"),
                    (integration_b, "synthetic-expired-v1", "-2 hours", "-1 hour"),
                    (integration_future, "synthetic-future-v1", "+1 hour", "+2 hours"),
                ):
                    policy_json = json.dumps(_policy(policy_version), separators=(",", ":"))
                    await session.execute(
                        text(f"""INSERT INTO creditshield.disclosure_policies
                            (organization_id, integration_id, version, policy_json,
                             policy_sha256, status, effective_at, expires_at,
                             actor_type, actor_id)
                            VALUES (:org, :integration, :version, CAST(:policy AS jsonb),
                                encode(sha256(convert_to(
                                    CAST(:policy AS jsonb)::text, 'UTF8')), 'hex'),
                                'ACTIVE', clock_timestamp() + interval '{effective_delta}',
                                clock_timestamp() + interval '{expiry_delta}',
                                'ADMIN', 'synthetic-test-fixture')"""),
                        {
                            "org": organization_a
                            if integration_id != integration_b
                            else organization_b,
                            "integration": integration_id,
                            "version": policy_version,
                            "policy": policy_json,
                        },
                    )

            # A valid token plus a context from another integration/org, an unknown
            # context, and an invalid token all produce the same public DB failure.
            async def denied_scope(service_token: str, context_id: UUID) -> tuple[str | None, str]:
                try:
                    async with api_engine.begin() as connection:
                        await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                        await connection.execute(
                            text(
                                "SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"
                            ),
                            {"token": service_token, "id": context_id},
                        )
                except DBAPIError as exc:
                    original = exc.orig
                    state = getattr(original, "sqlstate", getattr(original, "pgcode", None))
                    message = str(original).splitlines()[0]
                    return state, message
                raise AssertionError("invalid credential/context unexpectedly established scope")

            foreign_failure = await denied_scope(token_a, context_b)
            unknown_failure = await denied_scope(token_a, uuid4())
            invalid_token_failure = await denied_scope("invalid-token", context_a)
            assert foreign_failure == unknown_failure == invalid_token_failure
            assert foreign_failure[0] == "42501"
            assert "service credential or decision context is unavailable" in foreign_failure[1]

            for service_token, valid_context in (
                (token_b, context_b),
                (token_future, context_future),
                (token_missing, context_missing),
            ):
                async with api_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": service_token, "id": valid_context},
                    )
                    assert (
                        await connection.scalar(
                            text("SELECT count(*) FROM creditshield.current_disclosure_policy()")
                        )
                        == 0
                    )

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": token_a, "id": context_a},
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_organization_id()"))
                    == organization_a
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_integration_id()"))
                    == integration_a
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                    == subject_a
                )
                visible = (
                    (
                        await connection.execute(
                            text(
                                "SELECT version FROM creditshield.disclosure_policies "
                                "ORDER BY version"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert visible == ["synthetic-active-v1"]
                current = (
                    await connection.execute(
                        text(
                            "SELECT version, policy_json "
                            "FROM creditshield.current_disclosure_policy()"
                        )
                    )
                ).one()
                assert current.version == "synthetic-active-v1"
                assert current.policy_json["version"] == current.version
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege(current_user, "
                            "'creditshield.disclosure_policies', 'INSERT,UPDATE,DELETE')"
                        )
                    )
                    is False
                )
                with pytest.raises(DBAPIError):
                    await connection.execute(
                        text("INSERT INTO creditshield.disclosure_policies DEFAULT VALUES")
                    )

            # Scope is transaction-local and cannot leak through a pooled connection.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM creditshield.current_disclosure_policy()")
                    )
                    == 0
                )
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM creditshield.disclosure_policies")
                    )
                    == 0
                )

            # Worker has read-only table access under its own RLS scope.
            async with admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await connection.execute(
                    text("""INSERT INTO creditshield_private.tenant_scopes
                        (backend_pid, transaction_id, actor_role, organization_id,
                         integration_id, subject_id, credential_id)
                        VALUES (pg_backend_pid(), txid_current(), 'creditshield_worker',
                                :org, :integration, :subject, NULL)"""),
                    {"org": organization_a, "integration": integration_a, "subject": subject_a},
                )
                await connection.execute(text("RESET ROLE"))
                await connection.execute(text("SET LOCAL ROLE creditshield_worker"))
                worker_visible = (
                    (
                        await connection.execute(
                            text("SELECT version FROM creditshield.disclosure_policies")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert worker_visible == ["synthetic-active-v1"]
                worker_current = (
                    (
                        await connection.execute(
                            text("SELECT version FROM creditshield.current_disclosure_policy()")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert worker_current == ["synthetic-active-v1"]
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege(current_user, "
                            "'creditshield.disclosure_policies', 'INSERT,UPDATE,DELETE')"
                        )
                    )
                    is False
                )
                with pytest.raises(DBAPIError):
                    await connection.execute(
                        text("INSERT INTO creditshield.disclosure_policies DEFAULT VALUES")
                    )

            # The key-admin role has no policy-table or context-scope function access.
            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege(current_user, "
                            "'creditshield.disclosure_policies', 'SELECT')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege(current_user, "
                            "'creditshield.set_api_tenant_scope_from_context(text,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is False
                )
                with pytest.raises(DBAPIError):
                    await connection.execute(text("SELECT * FROM creditshield.disclosure_policies"))

            # Future-effective and expired policies remain unavailable; no policy
            # row is seeded for any other integration. Revoke removes a formerly
            # current policy immediately on the next function call.
            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await connection.execute(
                    text(
                        "UPDATE creditshield.disclosure_policies SET status='REVOKED' "
                        "WHERE version='synthetic-active-v1'"
                    )
                )

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": token_a, "id": context_a},
                )
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM creditshield.current_disclosure_policy()")
                    )
                    == 0
                )

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM creditshield.disclosure_policies "
                            "WHERE status='ACTIVE' AND expires_at <= clock_timestamp()"
                        )
                    )
                    == 1
                )
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM creditshield.disclosure_policies "
                            "WHERE status='ACTIVE' AND effective_at > clock_timestamp()"
                        )
                    )
                    == 1
                )

            # Policy payload, hash, and audit identity cannot be rewritten or deleted;
            # a revoked version cannot be reactivated. A second active version is
            # rejected by the partial unique index.
            for statement in (
                "UPDATE creditshield.disclosure_policies SET policy_json='{}'::jsonb "
                "WHERE version='synthetic-active-v1'",
                "UPDATE creditshield.disclosure_policies SET policy_sha256=repeat('0',64) "
                "WHERE version='synthetic-active-v1'",
                "UPDATE creditshield.disclosure_policies SET actor_id='tampered' "
                "WHERE version='synthetic-active-v1'",
                "UPDATE creditshield.disclosure_policies SET effective_at=clock_timestamp() "
                "WHERE version='synthetic-expired-v1'",
                "DELETE FROM creditshield.disclosure_policies WHERE version='synthetic-active-v1'",
                "UPDATE creditshield.disclosure_policies SET status='ACTIVE' "
                "WHERE version='synthetic-active-v1'",
            ):
                with pytest.raises(DBAPIError):
                    async with migration_engine.begin() as connection:
                        await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                        await connection.execute(text(statement))

            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                duplicate_policy = json.dumps(
                    _policy("synthetic-expired-v2"), separators=(",", ":")
                )
                with pytest.raises(DBAPIError):
                    await connection.execute(
                        text("""INSERT INTO creditshield.disclosure_policies
                            (organization_id, integration_id, version, policy_json,
                             policy_sha256, status, effective_at, actor_type, actor_id)
                            VALUES (:org, :integration, 'synthetic-expired-v2',
                                CAST(:policy AS jsonb),
                                encode(sha256(convert_to(
                                    CAST(:policy AS jsonb)::text,'UTF8')),'hex'),
                                'ACTIVE', clock_timestamp()-interval '1 minute',
                                'ADMIN','synthetic-test-fixture')"""),
                        {
                            "org": organization_b,
                            "integration": integration_b,
                            "policy": duplicate_policy,
                        },
                    )

            invalid_policy = _policy("synthetic-invalid-v1")
            invalid_policy["untrusted_tenant_id"] = str(organization_b)
            invalid_policy_json = json.dumps(invalid_policy, separators=(",", ":"))
            with pytest.raises(DBAPIError):
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text("""INSERT INTO creditshield.disclosure_policies
                            (organization_id, integration_id, version, policy_json,
                             policy_sha256, status, effective_at, actor_type, actor_id)
                            VALUES (:org, :integration, 'synthetic-invalid-v1',
                                CAST(:policy AS jsonb),
                                encode(sha256(convert_to(
                                    CAST(:policy AS jsonb)::text,'UTF8')),'hex'),
                                'DRAFT', clock_timestamp(), 'ADMIN','synthetic-test-fixture')"""),
                        {
                            "org": organization_a,
                            "integration": integration_a,
                            "policy": invalid_policy_json,
                        },
                    )

            valid_hash_mismatch_policy = json.dumps(
                _policy("synthetic-hash-mismatch-v1"), separators=(",", ":")
            )
            with pytest.raises(DBAPIError):
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text("""INSERT INTO creditshield.disclosure_policies
                            (organization_id, integration_id, version, policy_json,
                             policy_sha256, status, effective_at, actor_type, actor_id)
                            VALUES (:org, :integration, 'synthetic-hash-mismatch-v1',
                                CAST(:policy AS jsonb), repeat('0',64),
                                'DRAFT', clock_timestamp(), 'ADMIN','synthetic-test-fixture')"""),
                        {
                            "org": organization_a,
                            "integration": integration_a,
                            "policy": valid_hash_mismatch_policy,
                        },
                    )

            cross_tenant_policy = json.dumps(
                _policy("synthetic-cross-tenant-v1"), separators=(",", ":")
            )
            with pytest.raises(DBAPIError):
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text("""INSERT INTO creditshield.disclosure_policies
                            (organization_id, integration_id, version, policy_json,
                             policy_sha256, status, effective_at, actor_type, actor_id)
                            VALUES (:org, :integration, 'synthetic-cross-tenant-v1',
                                CAST(:policy AS jsonb),
                                encode(sha256(convert_to(
                                    CAST(:policy AS jsonb)::text,'UTF8')),'hex'),
                                'DRAFT', clock_timestamp(), 'ADMIN','synthetic-test-fixture')"""),
                        {
                            "org": organization_a,
                            "integration": integration_b,
                            "policy": cross_tenant_policy,
                        },
                    )

            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_api', "
                            "'creditshield.disclosure_policies', 'SELECT')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_worker', "
                            "'creditshield.disclosure_policies', 'SELECT')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_key_admin', "
                            "'creditshield.disclosure_policies', 'SELECT')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_api', "
                            "'creditshield.set_api_tenant_scope_from_context(text,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_worker', "
                            "'creditshield.set_api_tenant_scope_from_context(text,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_worker', "
                            "'creditshield.current_disclosure_policy()', 'EXECUTE')"
                        )
                    )
                    is True
                )
                policy_audit = (
                    await connection.execute(
                        text(
                            "SELECT actor_type, actor_id FROM creditshield.disclosure_policies "
                            "WHERE version='synthetic-active-v1'"
                        )
                    )
                ).one()
                assert policy_audit == ("ADMIN", "synthetic-test-fixture")

        finally:
            await admin_engine.dispose()
            await key_admin_engine.dispose()
            await api_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())


@pytest.mark.postgres
def test_real_postgres_asgi_context_and_resource_access_isolation(tmp_path: Path) -> None:
    """Foreign tenant contexts and resources are indistinguishable from unavailable IDs."""

    migration_url = _required_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _required_url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _required_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    worker_url = _required_url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        organization_a, organization_b = uuid4(), uuid4()
        integration_a, integration_b = uuid4(), uuid4()
        token_a = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        token_b = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        api_pepper = "context-scope-api-pepper-" + secrets.token_hex(24)
        subject_pepper = "context-scope-subject-pepper-" + secrets.token_hex(24)
        idempotency_pepper = "context-scope-idempotency-pepper-" + secrets.token_hex(24)

        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for organization_id, slug in (
                    (organization_a, "asgi-scope-a"),
                    (organization_b, "asgi-scope-b"),
                ):
                    await session.execute(
                        text(
                            """INSERT INTO creditshield.organizations
                                (id, slug, display_name, status)
                                VALUES (:id, :slug, :name, 'ACTIVE')"""
                        ),
                        {
                            "id": organization_id,
                            "slug": f"{slug}-{organization_id.hex}",
                            "name": slug,
                        },
                    )
                for integration_id, organization_id, name in (
                    (integration_a, organization_a, "asgi-scope-A"),
                    (integration_b, organization_b, "asgi-scope-B"),
                ):
                    await session.execute(
                        text(
                            """INSERT INTO creditshield.integrations
                                (id, organization_id, name, environment, status, permissions)
                                VALUES (:id, :org, :name, 'test', 'ACTIVE',
                                        CAST(:permissions AS jsonb))"""
                        ),
                        {
                            "id": integration_id,
                            "org": organization_id,
                            "name": name,
                            "permissions": json.dumps(_API_PERMISSIONS),
                        },
                    )

                policy_json = json.dumps(
                    _policy("synthetic-asgi-scope-v1"), sort_keys=True, separators=(",", ":")
                )
                for organization_id, integration_id in (
                    (organization_a, integration_a),
                    (organization_b, integration_b),
                ):
                    await session.execute(
                        text(
                            """INSERT INTO creditshield.disclosure_policies
                                (organization_id, integration_id, version, policy_json,
                                 policy_sha256, status, effective_at, expires_at,
                                 actor_type, actor_id)
                                VALUES (:org, :integration, 'synthetic-asgi-scope-v1',
                                    CAST(:policy AS jsonb),
                                    encode(sha256(convert_to(
                                        CAST(:policy AS jsonb)::text, 'UTF8')), 'hex'),
                                    'ACTIVE', clock_timestamp() - interval '1 minute', NULL,
                                    'ADMIN', 'synthetic-asgi-context-scope-test')"""
                        ),
                        {
                            "org": organization_id,
                            "integration": integration_id,
                            "policy": policy_json,
                        },
                    )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                for organization_id, integration_id, token in (
                    (organization_a, integration_a, token_a),
                    (organization_b, integration_b, token_b),
                ):
                    await connection.execute(
                        text(
                            """SELECT creditshield.key_admin_issue(
                                :org, :integration, :prefix, :verification_hash, :token_digest,
                                'test', CAST(:permissions AS jsonb), NULL, NULL)"""
                        ),
                        {
                            "org": organization_id,
                            "integration": integration_id,
                            "prefix": "_".join(token.split("_")[:3]),
                            "verification_hash": hmac.new(
                                api_pepper.encode(), token.encode("ascii"), hashlib.sha256
                            ).digest(),
                            "token_digest": hashlib.sha256(token.encode("ascii")).digest(),
                            "permissions": json.dumps(_API_PERMISSIONS),
                        },
                    )

            settings = Settings(
                environment="test",
                database_url=SecretStr(api_url),
                worker_database_url=SecretStr(worker_url),
                api_key_pepper=SecretStr(api_pepper),
                subject_reference_pepper=SecretStr(subject_pepper),
                idempotency_key_pepper=SecretStr(idempotency_pepper),
                recovery_marker_path=tmp_path / "recovery" / "quarantine.json",
                recovery_journal_path=tmp_path / "recovery" / "journal.jsonl",
            )
            app = create_app(
                settings=settings,
                recovery_quarantine=_initialize_recovery_state(tmp_path / "recovery"),
            )
            transport = httpx.ASGITransport(app=app)
            features = _api_features()
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=transport, base_url="http://creditshield.test"
                ) as client,
            ):
                context_response = await client.post(
                    "/v1/decision-contexts",
                    headers={
                        "Authorization": f"Bearer {token_b}",
                        "Idempotency-Key": "foreign-tenant-context-registration",
                    },
                    json={
                        "schema_version": "decision-context.v1",
                        "data_hash": _api_features_hash(features),
                        "subject_ref": "synthetic-cross-tenant-subject",
                        "subject_binding_ref": "synthetic-cross-tenant-binding",
                        "product_code": "synthetic-product",
                        "profile_version": "synthetic-profile-v1",
                        "target_operation": "REGISTER_DECISION",
                        "trusted_metadata": {
                            "decision_outcome": "DECLINED",
                            "external_decision_id": "synthetic-cross-tenant-decision",
                            "decision_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                            "source_system": "synthetic-bank-test",
                            "official_reason_refs": [],
                            "additional_amounts": [],
                        },
                    },
                )
                assert context_response.status_code == 201, context_response.text
                foreign_context_id = context_response.json()["id"]

                decision_response = await client.post(
                    "/v1/decisions",
                    headers={
                        "Authorization": f"Bearer {token_b}",
                        "Decision-Context-Id": foreign_context_id,
                        "Idempotency-Key": "foreign-tenant-decision-registration",
                    },
                    json=features,
                )
                assert decision_response.status_code == 201, decision_response.text
                foreign_decision = decision_response.json()

                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    resource_ids = (
                        await connection.execute(
                            text(
                                """SELECT explanation.id AS explanation_id, job.id AS job_id
                                FROM creditshield.explanations AS explanation
                                JOIN creditshield.explanation_jobs AS job
                                  ON job.organization_id = explanation.organization_id
                                 AND job.explanation_id = explanation.id
                                 AND job.subject_id = explanation.subject_id
                                WHERE explanation.revision_id=:revision_id"""
                            ),
                            {"revision_id": foreign_decision["revision_id"]},
                        )
                    ).one()
                foreign_explanation_id = resource_ids.explanation_id
                foreign_job_id = resource_ids.job_id

                denied_context = await client.post(
                    "/v1/decisions",
                    headers={
                        "Authorization": f"Bearer {token_a}",
                        "Decision-Context-Id": foreign_context_id,
                        "Idempotency-Key": "attempt-foreign-context-with-own-token",
                    },
                    json=features,
                )
                assert denied_context.status_code == 403, denied_context.text
                assert denied_context.json()["code"] == "PERMISSION_DENIED"
                assert foreign_context_id not in denied_context.text

                denied_resource = await client.get(
                    f"/v1/explanations/{foreign_explanation_id}",
                    headers={"Authorization": f"Bearer {token_a}"},
                )
                assert denied_resource.status_code == 403, denied_resource.text
                assert denied_resource.json()["code"] == "PERMISSION_DENIED"
                assert foreign_decision["id"] not in denied_resource.text
                assert str(foreign_explanation_id) not in denied_resource.text

                # The owning integration can still read its own explanation.
                allowed_resource = await client.get(
                    f"/v1/explanations/{foreign_explanation_id}",
                    headers={"Authorization": f"Bearer {token_b}"},
                )
                assert allowed_resource.status_code == 200, allowed_resource.text
                assert allowed_resource.json()["status"] == "QUEUED"
                assert allowed_resource.json()["decision_id"] == foreign_decision["id"]

                # Remove only this fixture's mutable synthetic job so the test
                # cannot affect later worker-queue tests in the shared DB.
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    deleted = await connection.execute(
                        text("DELETE FROM creditshield.explanation_jobs WHERE id=:job_id"),
                        {"job_id": foreign_job_id},
                    )
                    assert deleted.rowcount == 1

        finally:
            await key_admin_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
