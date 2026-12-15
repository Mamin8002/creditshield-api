"""Real-PostgreSQL tests for tenant binding through owned resource identifiers."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.models import (
    Conversation,
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    Integration,
    Organization,
    Review,
    Subject,
)


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for API resource-scope PostgreSQL tests")
    return value


def _sqlstate(error: DBAPIError) -> str | None:
    original = error.orig
    return getattr(original, "sqlstate", getattr(original, "pgcode", None))


def _policy(version: str) -> dict[str, object]:
    return {
        "version": version,
        "allowed_permission_ids": ["explanation:read"],
        "allowed_source_ids": ["synthetic:test"],
        "allowed_fact_fields": ["DebtRatio"],
        "allowed_reason_codes": [],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["test-v1"],
        "allowed_catalog_versions": ["test-catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {"DebtRatio": "1.25"},
        "allow_official_reasons": False,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


@pytest.mark.postgres
def test_resource_scope_is_authenticated_tenant_bound_and_non_rebindable() -> None:
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    key_admin_url = _url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(api_url, pool_pre_ping=True)
        worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)

        org_a, org_b = uuid4(), uuid4()
        integration_a, integration_a2, integration_b = uuid4(), uuid4(), uuid4()
        subject_a, subject_a_other, subject_a2, subject_b = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        tokens = {
            "a": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "a_alt": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "a2": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "b": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "revoked": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "expired": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
        }
        resources: dict[str, dict[str, UUID]] = {}
        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add_all(
                    [
                        Organization(id=org_a, slug=f"resource-a-{org_a.hex}", display_name="A"),
                        Organization(id=org_b, slug=f"resource-b-{org_b.hex}", display_name="B"),
                    ]
                )
                await session.flush()
                session.add_all(
                    [
                        Integration(
                            id=integration_a,
                            organization_id=org_a,
                            name="A",
                            environment="test",
                            permissions=["decisions:write", "explanation:read"],
                        ),
                        Integration(
                            id=integration_a2,
                            organization_id=org_a,
                            name="A2",
                            environment="test",
                            permissions=["decisions:write", "explanation:read"],
                        ),
                        Integration(
                            id=integration_b,
                            organization_id=org_b,
                            name="B",
                            environment="test",
                            permissions=["decisions:write", "explanation:read"],
                        ),
                    ]
                )
                await session.flush()

                for label, org_id, integration_id, subject_id in (
                    ("a", org_a, integration_a, subject_a),
                    ("a_other", org_a, integration_a, subject_a_other),
                    ("a2", org_a, integration_a2, subject_a2),
                    ("b", org_b, integration_b, subject_b),
                ):
                    session.add(
                        Subject(
                            organization_id=org_id,
                            id=subject_id,
                            external_ref_hash=hashlib.sha256(label.encode()).digest(),
                        )
                    )
                    await session.flush()
                    context_id, decision_id, revision_id, explanation_id = (
                        uuid4(),
                        uuid4(),
                        uuid4(),
                        uuid4(),
                    )
                    session.add(
                        DecisionContext(
                            id=context_id,
                            organization_id=org_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_version=1,
                            operation="REGISTER_DECISION",
                            subject_binding_ref_hash=hashlib.sha256(
                                f"{label}-binding".encode()
                            ).digest(),
                            product_code="SYNTHETIC",
                            profile_version="test-v1",
                            trusted_metadata={},
                            data_hash=hashlib.sha256(label.encode()).hexdigest(),
                        )
                    )
                    session.add(
                        Decision(
                            id=decision_id,
                            organization_id=org_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            external_decision_ref_hash=hashlib.sha256(
                                f"decision-{label}".encode()
                            ).digest(),
                        )
                    )
                    session.add(
                        DecisionRevision(
                            id=revision_id,
                            organization_id=org_id,
                            decision_id=decision_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=1,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"synthetic": True},
                            trusted_snapshot={},
                            data_hash=hashlib.sha256(f"revision-{label}".encode()).hexdigest(),
                        )
                    )
                    session.add(
                        Explanation(
                            id=explanation_id,
                            organization_id=org_id,
                            decision_id=decision_id,
                            revision_id=revision_id,
                            subject_id=subject_id,
                        )
                    )
                    await session.flush()
                    await session.execute(
                        text(
                            "UPDATE creditshield.decisions SET current_revision_id=:revision, "
                            "current_version=1 WHERE organization_id=:org AND id=:decision"
                        ),
                        {"revision": revision_id, "org": org_id, "decision": decision_id},
                    )
                    review_id, conversation_id = uuid4(), uuid4()
                    session.add(
                        Review(
                            id=review_id,
                            organization_id=org_id,
                            subject_id=subject_id,
                            explanation_id=explanation_id,
                        )
                    )
                    session.add(
                        Conversation(
                            id=conversation_id,
                            organization_id=org_id,
                            subject_id=subject_id,
                            explanation_id=explanation_id,
                            decision_id=decision_id,
                            revision_id=revision_id,
                            expires_at=datetime.now(UTC) + timedelta(hours=1),
                        )
                    )
                    resources[label] = {
                        "CONTEXT": context_id,
                        "DECISION": decision_id,
                        "EXPLANATION": explanation_id,
                        "REVIEW": review_id,
                        "CONVERSATION": conversation_id,
                    }

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                for label, integration_id, token in (
                    ("a", integration_a, tokens["a"]),
                    ("a_alt", integration_a, tokens["a_alt"]),
                    ("a2", integration_a2, tokens["a2"]),
                    ("b", integration_b, tokens["b"]),
                    ("revoked", integration_a, tokens["revoked"]),
                    ("expired", integration_a, tokens["expired"]),
                ):
                    await connection.execute(
                        text("""SELECT creditshield.key_admin_issue(
                            :org, :integration, :prefix, :verification_hash, :token_digest,
                            'test', jsonb_build_array('decisions:write','explanation:read'),
                            NULL, NULL)"""),
                        {
                            "org": org_b if label == "b" else org_a,
                            "integration": integration_id,
                            "prefix": token.rsplit("_", 1)[0],
                            "verification_hash": hashlib.sha256(
                                f"verification-{label}".encode()
                            ).digest(),
                            "token_digest": hashlib.sha256(token.encode()).digest(),
                        },
                    )

            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await connection.execute(
                    text(
                        "UPDATE creditshield.service_api_keys SET revoked_at=clock_timestamp() "
                        "WHERE token_digest=:digest"
                    ),
                    {"digest": hashlib.sha256(tokens["revoked"].encode()).digest()},
                )
                await connection.execute(
                    text(
                        "UPDATE creditshield.service_api_keys SET expires_at=clock_timestamp() "
                        "WHERE token_digest=:digest"
                    ),
                    {"digest": hashlib.sha256(tokens["expired"].encode()).digest()},
                )
                policy_json = json.dumps(_policy("resource-policy-v1"), separators=(",", ":"))
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.disclosure_policies ("
                        "organization_id, integration_id, version, policy_json, policy_sha256, "
                        "status, effective_at, expires_at, actor_type, actor_id) "
                        "VALUES (:org, :integration, :version, CAST(:policy AS jsonb), "
                        "encode(sha256(convert_to(CAST(:policy AS jsonb)::text, 'UTF8')), 'hex'), "
                        "'ACTIVE', clock_timestamp() - interval '1 hour', "
                        "clock_timestamp() + interval '1 hour', 'SYSTEM', 'resource-scope-test')"
                    ),
                    {
                        "org": org_a,
                        "integration": integration_a,
                        "version": "resource-policy-v1",
                        "policy": policy_json,
                    },
                )

            async def bind(token: str, kind: str, resource_id: UUID) -> tuple[UUID, UUID, UUID]:
                async with api_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,:kind,:resource_id)"
                        ),
                        {"token": token, "kind": kind, "resource_id": resource_id},
                    )
                    return (
                        await connection.scalar(
                            text("SELECT creditshield.current_organization_id()")
                        ),
                        await connection.scalar(
                            text("SELECT creditshield.current_integration_id()")
                        ),
                        await connection.scalar(text("SELECT creditshield.current_subject_id()")),
                    )

            for kind, resource_id in resources["a"].items():
                if kind == "CONTEXT":
                    continue
                assert await bind(tokens["a"], kind, resource_id) == (
                    org_a,
                    integration_a,
                    subject_a,
                )

            async def failure(token: str, kind: str, resource_id: UUID) -> tuple[str | None, str]:
                try:
                    await bind(token, kind, resource_id)
                except DBAPIError as error:
                    return _sqlstate(error), str(error.orig).splitlines()[0]
                raise AssertionError("unauthorized resource unexpectedly established tenant scope")

            denied = [
                await failure(tokens["a"], "DECISION", resources["b"]["DECISION"]),
                await failure(tokens["a"], "DECISION", uuid4()),
                await failure("invalid-token", "DECISION", resources["a"]["DECISION"]),
                await failure(tokens["revoked"], "DECISION", resources["a"]["DECISION"]),
                await failure(tokens["expired"], "DECISION", resources["a"]["DECISION"]),
                await failure(tokens["a"], "DECISION", resources["a2"]["DECISION"]),
                await failure(tokens["a"], "UNSUPPORTED", resources["a"]["DECISION"]),
            ]
            assert len(set(denied)) == 1
            assert denied[0][0] == "42501"
            assert "resource is unavailable" in denied[0][1]

            # A context-level scope can be narrowed once, then replayed exactly.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope(:token,NULL,false)"),
                    {"token": tokens["a"]},
                )
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                    == subject_a
                )

            # A different subject or credential cannot rebind the same transaction.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                with pytest.raises(DBAPIError) as different_subject:
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,'DECISION',:resource_id)"
                        ),
                        {
                            "token": tokens["a"],
                            "resource_id": resources["a_other"]["DECISION"],
                        },
                    )
                assert _sqlstate(different_subject.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                with pytest.raises(DBAPIError) as different_integration:
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,'DECISION',:resource_id)"
                        ),
                        {"token": tokens["a2"], "resource_id": resources["a2"]["DECISION"]},
                    )
                assert _sqlstate(different_integration.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                with pytest.raises(DBAPIError) as different_organization:
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,'DECISION',:resource_id)"
                        ),
                        {"token": tokens["b"], "resource_id": resources["b"]["DECISION"]},
                    )
                assert _sqlstate(different_organization.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token,'DECISION',:resource_id)"
                    ),
                    {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                )
                with pytest.raises(DBAPIError) as different_credential:
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,'DECISION',:resource_id)"
                        ),
                        {"token": tokens["a_alt"], "resource_id": resources["a"]["DECISION"]},
                    )
                assert _sqlstate(different_credential.value) == "42501"

            # Role guard and pooled-connection transaction cleanup.
            async with worker_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_worker"))
                with pytest.raises(DBAPIError) as wrong_role:
                    await connection.execute(
                        text(
                            "SELECT creditshield.set_api_tenant_scope_from_resource("
                            ":token,'DECISION',:resource_id)"
                        ),
                        {"token": tokens["a"], "resource_id": resources["a"]["DECISION"]},
                    )
                assert _sqlstate(wrong_role.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                assert (
                    await connection.scalar(text("SELECT creditshield.current_organization_id()"))
                    is None
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                    is None
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege(current_user, "
                            "'creditshield.set_api_tenant_scope_from_resource(text,text,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is True
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege(current_user, "
                            "'creditshield.set_api_tenant_scope_from_resource(text,text,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT NOT EXISTS ("
                            "SELECT 1 FROM pg_proc, "
                            "aclexplode(coalesce(proacl, acldefault('f', proowner))) AS acl "
                            "WHERE oid='creditshield.set_api_tenant_scope_from_resource("
                            "text,text,uuid)'::regprocedure AND acl.grantee=0 "
                            "AND acl.privilege_type='EXECUTE')"
                        )
                    )
                    is True
                )

            # Existing context binding remains callable and establishes its prior scope.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                context_id = resources["a"]["CONTEXT"]
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": context_id},
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                    == subject_a
                )

            # Context binding now follows the same non-rebind rule as resource binding.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                with pytest.raises(DBAPIError) as context_subject_rebind:
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a"], "id": resources["a_other"]["CONTEXT"]},
                    )
                assert _sqlstate(context_subject_rebind.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                with pytest.raises(DBAPIError) as context_credential_rebind:
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a_alt"], "id": resources["a"]["CONTEXT"]},
                    )
                assert _sqlstate(context_credential_rebind.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                with pytest.raises(DBAPIError) as context_integration_rebind:
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a2"], "id": resources["a2"]["CONTEXT"]},
                    )
                assert _sqlstate(context_integration_rebind.value) == "42501"

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                policy_version = await connection.scalar(
                    text("SELECT version FROM creditshield.current_disclosure_policy()")
                )
                assert policy_version == "resource-policy-v1"

            # The policy read holds a shared row lock through transaction end.
            read_ready = asyncio.Event()
            release_read = asyncio.Event()

            async def hold_policy_read() -> None:
                async with api_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                    )
                    locked_version = await connection.scalar(
                        text("SELECT version FROM creditshield.current_disclosure_policy()")
                    )
                    assert locked_version == "resource-policy-v1"
                    read_ready.set()
                    await release_read.wait()

            async def revoke_policy() -> None:
                await read_ready.wait()
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text(
                            "UPDATE creditshield.disclosure_policies SET status='REVOKED' "
                            "WHERE organization_id=:org AND integration_id=:integration "
                            "AND version='resource-policy-v1'"
                        ),
                        {"org": org_a, "integration": integration_a},
                    )

            read_task = asyncio.create_task(hold_policy_read())
            revoke_task = asyncio.create_task(revoke_policy())
            try:
                await asyncio.wait_for(read_ready.wait(), timeout=5)
                await asyncio.sleep(0.1)
                assert not revoke_task.done(), "policy revocation bypassed the active read lock"
            finally:
                release_read.set()
            await asyncio.wait_for(asyncio.gather(read_task, revoke_task), timeout=5)

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                    {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                )
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM creditshield.current_disclosure_policy()")
                    )
                    == 0
                )

        finally:
            await migration_engine.dispose()
            await api_engine.dispose()
            await worker_engine.dispose()
            await key_admin_engine.dispose()

        # Exercise the actual Alembic downgrade boundary, not merely the SQL
        # text: the prior revision must regain its behavior and ACL contract.
        migration_env = os.environ.copy()
        subprocess.run(
            [sys.executable, "-m", "alembic", "downgrade", "7c2e9a1d5b40"],
            check=True,
            env=migration_env,
            capture_output=True,
            text=True,
        )
        try:
            restored_api_engine = create_async_engine(api_url, pool_pre_ping=True)
            restored_worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
            restored_key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
            try:
                async with restored_api_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT to_regprocedure("
                                "'creditshield.set_api_tenant_scope_from_resource(text,text,uuid)')"
                            )
                        )
                        is None
                    )
                    # The exact prior context binder replaced an existing scope.
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a"], "id": resources["a"]["CONTEXT"]},
                    )
                    assert (
                        await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                        == subject_a
                    )
                    await connection.execute(
                        text("SELECT creditshield.set_api_tenant_scope_from_context(:token,:id)"),
                        {"token": tokens["a"], "id": resources["a_other"]["CONTEXT"]},
                    )
                    assert (
                        await connection.scalar(text("SELECT creditshield.current_subject_id()"))
                        == subject_a_other
                    )
                    # The restored invoker-security policy function remains callable.
                    assert (
                        await connection.scalar(
                            text("SELECT count(*) FROM creditshield.current_disclosure_policy()")
                        )
                        == 0
                    )
                    function_contract = await connection.execute(
                        text(
                            "SELECT context_proc.prosecdef, context_lang.lanname, "
                            "policy_proc.prosecdef, policy_lang.lanname, "
                            "policy_proc.provolatile "
                            "FROM pg_proc AS context_proc "
                            "JOIN pg_language AS context_lang "
                            "ON context_lang.oid=context_proc.prolang "
                            "CROSS JOIN pg_proc AS policy_proc "
                            "JOIN pg_language AS policy_lang "
                            "ON policy_lang.oid=policy_proc.prolang "
                            "WHERE context_proc.oid = "
                            "'creditshield.set_api_tenant_scope_from_context(text,uuid)' "
                            "::regprocedure "
                            "AND policy_proc.oid = "
                            "'creditshield.current_disclosure_policy()'::regprocedure"
                        )
                    )
                    assert function_contract.one() == (True, "plpgsql", False, "sql", "v")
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
                                "SELECT NOT EXISTS (SELECT 1 FROM pg_proc p, "
                                "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl "
                                "WHERE p.oid = "
                                "'creditshield.set_api_tenant_scope_from_context(text,uuid)' "
                                "::regprocedure "
                                "AND acl.grantee=0 AND acl.privilege_type='EXECUTE')"
                            )
                        )
                        is True
                    )

                async with restored_worker_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_worker"))
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT has_function_privilege('creditshield_worker', "
                                "'creditshield.current_disclosure_policy()', 'EXECUTE')"
                            )
                        )
                        is True
                    )
                async with restored_key_admin_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT has_function_privilege('creditshield_key_admin', "
                                "'creditshield.current_disclosure_policy()', 'EXECUTE')"
                            )
                        )
                        is False
                    )
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT NOT EXISTS (SELECT 1 FROM pg_proc p, "
                                "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl "
                                "WHERE p.oid = 'creditshield.current_disclosure_policy()' "
                                "::regprocedure "
                                "AND acl.grantee=0 AND acl.privilege_type='EXECUTE')"
                            )
                        )
                        is True
                    )
            finally:
                await restored_api_engine.dispose()
                await restored_worker_engine.dispose()
                await restored_key_admin_engine.dispose()
        finally:
            # Leave the disposable test database at head even when an assertion
            # fails, so later integration tests observe the normal schema.
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                check=True,
                env=migration_env,
                capture_output=True,
                text=True,
            )

    asyncio.run(scenario())
