"""PostgreSQL regression tests for the compatibility API tenant-scope setter."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for legacy API scope PostgreSQL tests")
    return value


def _sqlstate(error: DBAPIError) -> str | None:
    original = error.orig
    return getattr(original, "sqlstate", getattr(original, "pgcode", None))


@pytest.mark.postgres
def test_legacy_api_scope_is_one_way_credential_bound_and_reversible() -> None:
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(api_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)

        organization_id = uuid4()
        integration_a, integration_a2 = uuid4(), uuid4()
        subject_a, subject_b = uuid4(), uuid4()
        context_a, decision_a = uuid4(), uuid4()
        hash_a = hashlib.sha256(b"legacy-scope-subject-a").digest()
        hash_b = hashlib.sha256(b"legacy-scope-subject-b").digest()
        hash_c = hashlib.sha256(b"legacy-scope-subject-c").digest()
        tokens = {
            "a": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "a_alt": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
            "a2": f"cs_test_{uuid4().hex[:12]}_{uuid4().hex}",
        }

        async def set_scope(
            connection,
            token: str,
            subject_hash: bytes | None,
            *,
            create_subject: bool = False,
        ) -> None:
            await connection.execute(
                text(
                    "SELECT creditshield.set_api_tenant_scope("
                    ":token, :subject_hash, :create_subject)"
                ),
                {
                    "token": token,
                    "subject_hash": subject_hash,
                    "create_subject": create_subject,
                },
            )

        async def current_subject(connection) -> UUID | None:
            return await connection.scalar(text("SELECT creditshield.current_subject_id()"))

        async def expect_denied(
            connection,
            token: str,
            subject_hash: bytes | None,
            *,
            create_subject: bool = False,
        ) -> None:
            with pytest.raises(DBAPIError) as denied:
                async with connection.begin_nested():
                    await set_scope(
                        connection,
                        token,
                        subject_hash,
                        create_subject=create_subject,
                    )
            assert _sqlstate(denied.value) == "42501"

        try:
            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.organizations "
                        "(id, slug, display_name, status) "
                        "VALUES (:id, :slug, 'Legacy scope test', 'ACTIVE')"
                    ),
                    {"id": organization_id, "slug": f"legacy-scope-{organization_id.hex}"},
                )
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.integrations "
                        "(id, organization_id, name, environment, status, permissions) "
                        "VALUES (:id, :org, :name, 'test', 'ACTIVE', "
                        "CAST(:permissions AS jsonb))"
                    ),
                    [
                        {
                            "id": integration_a,
                            "org": organization_id,
                            "name": "integration-a",
                            "permissions": '["contexts:write","decisions:write"]',
                        },
                        {
                            "id": integration_a2,
                            "org": organization_id,
                            "name": "integration-a2",
                            "permissions": '["contexts:write","decisions:write"]',
                        },
                    ],
                )
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.subjects "
                        "(organization_id, id, external_ref_hash, status) "
                        "VALUES (:org, :id, :hash, 'ACTIVE')"
                    ),
                    [
                        {"org": organization_id, "id": subject_a, "hash": hash_a},
                        {"org": organization_id, "id": subject_b, "hash": hash_b},
                    ],
                )
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.decision_contexts ("
                        "id, organization_id, integration_id, subject_id, context_version, "
                        "operation, related_decision_id, subject_binding_ref_hash, product_code, "
                        "profile_version, trusted_metadata, data_hash) VALUES ("
                        ":id, :org, :integration, :subject, 1, 'REGISTER_DECISION', NULL, "
                        ":binding_hash, 'SYNTHETIC', 'legacy-scope-v1', "
                        "CAST('{}' AS jsonb), :data_hash)"
                    ),
                    {
                        "id": context_a,
                        "org": organization_id,
                        "integration": integration_a,
                        "subject": subject_a,
                        "binding_hash": hashlib.sha256(b"legacy-scope-binding").digest(),
                        "data_hash": hashlib.sha256(b"legacy-scope-context").hexdigest(),
                    },
                )
                await connection.execute(
                    text(
                        "INSERT INTO creditshield.decisions ("
                        "id, organization_id, integration_id, subject_id, "
                        "external_decision_ref_hash) "
                        "VALUES (:id, :org, :integration, :subject, :decision_hash)"
                    ),
                    {
                        "id": decision_a,
                        "org": organization_id,
                        "integration": integration_a,
                        "subject": subject_a,
                        "decision_hash": hashlib.sha256(b"legacy-scope-decision").digest(),
                    },
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                for label, integration_id, token in (
                    ("a", integration_a, tokens["a"]),
                    ("a-alt", integration_a, tokens["a_alt"]),
                    ("a2", integration_a2, tokens["a2"]),
                ):
                    await connection.execute(
                        text(
                            "SELECT creditshield.key_admin_issue("
                            ":org, :integration, :prefix, :verification_hash, :token_digest, "
                            "'test', jsonb_build_array('contexts:write','decisions:write'), "
                            "NULL, NULL)"
                        ),
                        {
                            "org": organization_id,
                            "integration": integration_id,
                            "prefix": token.rsplit("_", 1)[0],
                            "verification_hash": hashlib.sha256(
                                f"legacy-scope-verification-{label}".encode()
                            ).digest(),
                            "token_digest": hashlib.sha256(token.encode()).digest(),
                        },
                    )

            # The normal adapter path starts with an unbound integration scope,
            # then narrows it to one subject. Exact replay is safe.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await set_scope(connection, tokens["a"], None)
                assert await current_subject(connection) is None
                assert (
                    await connection.scalar(text("SELECT creditshield.current_organization_id()"))
                    == organization_id
                )
                assert (
                    await connection.scalar(text("SELECT creditshield.current_integration_id()"))
                    == integration_a
                )

                await set_scope(connection, tokens["a"], hash_a)
                assert await current_subject(connection) == subject_a
                await set_scope(connection, tokens["a"], hash_a)
                assert await current_subject(connection) == subject_a

                await expect_denied(connection, tokens["a"], hash_b)
                assert await current_subject(connection) == subject_a
                await expect_denied(
                    connection,
                    tokens["a"],
                    hash_c,
                    create_subject=True,
                )
                async with migration_engine.begin() as audit_connection:
                    await audit_connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    assert (
                        await audit_connection.scalar(
                            text(
                                "SELECT count(*) FROM creditshield.subjects "
                                "WHERE organization_id=:org AND external_ref_hash=:subject_hash"
                            ),
                            {"org": organization_id, "subject_hash": hash_c},
                        )
                        == 0
                    )
                await expect_denied(connection, tokens["a"], None)
                assert await current_subject(connection) == subject_a
                await expect_denied(connection, tokens["a_alt"], hash_a)
                assert await current_subject(connection) == subject_a
                await expect_denied(connection, tokens["a2"], hash_a)
                assert await current_subject(connection) == subject_a
                assert (
                    await connection.scalar(
                        text(
                            "SELECT to_regprocedure('creditshield.set_api_tenant_scope(text,uuid)')"
                        )
                    )
                    is None
                )

                # The DB contract is narrow even if application permission checks
                # are accidentally bypassed by an internal caller.
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_api', "
                            "'creditshield.set_api_tenant_scope(text,bytea,boolean)', 'EXECUTE')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT NOT has_function_privilege('creditshield_worker', "
                            "'creditshield.set_api_tenant_scope(text,bytea,boolean)', 'EXECUTE')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT NOT has_function_privilege('creditshield_key_admin', "
                            "'creditshield.set_api_tenant_scope(text,bytea,boolean)', 'EXECUTE')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT NOT EXISTS (SELECT 1 FROM pg_proc p, "
                            "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl "
                            "WHERE p.oid = "
                            "'creditshield.set_api_tenant_scope(text,bytea,boolean)' "
                            "::regprocedure "
                            "AND acl.grantee=0 AND acl.privilege_type='EXECUTE')"
                        )
                    )
                    is True
                )
                function_owner, is_definer, function_config, function_definition = (
                    await connection.execute(
                        text(
                            "SELECT pg_get_userbyid(proowner), prosecdef, "
                            "array_to_string(proconfig, ','), pg_get_functiondef(oid) "
                            "FROM pg_proc WHERE oid = "
                            "'creditshield.set_api_tenant_scope(text,bytea,boolean)'::regprocedure"
                        )
                    )
                ).one()
                assert function_owner == "creditshield_migrator"
                assert is_definer is True
                assert "search_path=creditshield, creditshield_private, pg_temp" in function_config
                assert "IS DISTINCT FROM 'creditshield_api'" in function_definition
                assert "FOR SHARE OF key_record, organization, integration" in function_definition

            # Context registration still supports one-time subject creation
            # when the transaction begins with an unbound integration scope.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await set_scope(connection, tokens["a"], hash_c, create_subject=True)
                created_subject_id = await current_subject(connection)
                assert created_subject_id is not None
                assert (
                    await connection.scalar(
                        text(
                            "SELECT count(*) FROM creditshield.subjects "
                            "WHERE organization_id=:org AND id=:subject_id "
                            "AND external_ref_hash=:subject_hash AND status='ACTIVE'"
                        ),
                        {
                            "org": organization_id,
                            "subject_id": created_subject_id,
                            "subject_hash": hash_c,
                        },
                    )
                    == 1
                )

            # The legacy entry point cannot undo a scope established by either
            # of the resource-ID binders introduced in earlier revisions.
            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_context(:token,:context_id)"
                    ),
                    {"token": tokens["a"], "context_id": context_a},
                )
                assert await current_subject(connection) == subject_a
                await set_scope(connection, tokens["a"], hash_a)
                await expect_denied(connection, tokens["a"], hash_b)
                assert await current_subject(connection) == subject_a

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await connection.execute(
                    text(
                        "SELECT creditshield.set_api_tenant_scope_from_resource("
                        ":token, 'DECISION', :decision_id)"
                    ),
                    {"token": tokens["a"], "decision_id": decision_a},
                )
                assert await current_subject(connection) == subject_a
                await set_scope(connection, tokens["a"], hash_a)
                await expect_denied(connection, tokens["a"], hash_b)
                assert await current_subject(connection) == subject_a

            # Verify rollback semantics on the actual revision boundary, then
            # restore head even if an assertion fails.
            migration_env = os.environ.copy()
            subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "91c6e4b7a2d0"],
                check=True,
                env=migration_env,
                capture_output=True,
                text=True,
            )
            try:
                async with api_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                    await set_scope(connection, tokens["a"], hash_a)
                    await set_scope(connection, tokens["a"], hash_b)
                    assert await current_subject(connection) == subject_b
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT has_function_privilege('creditshield_api', "
                                "'creditshield.set_api_tenant_scope(text,bytea,boolean)', "
                                "'EXECUTE')"
                            )
                        )
                        is True
                    )
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT NOT has_function_privilege('creditshield_worker', "
                                "'creditshield.set_api_tenant_scope(text,bytea,boolean)', "
                                "'EXECUTE')"
                            )
                        )
                        is True
                    )
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT NOT has_function_privilege('creditshield_key_admin', "
                                "'creditshield.set_api_tenant_scope(text,bytea,boolean)', "
                                "'EXECUTE')"
                            )
                        )
                        is True
                    )
                    assert (
                        await connection.scalar(
                            text(
                                "SELECT NOT EXISTS (SELECT 1 FROM pg_proc p, "
                                "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl "
                                "WHERE p.oid = "
                                "'creditshield.set_api_tenant_scope(text,bytea,boolean)' "
                                "::regprocedure "
                                "AND acl.grantee=0 AND acl.privilege_type='EXECUTE')"
                            )
                        )
                        is True
                    )
                    restored_owner, restored_config = (
                        await connection.execute(
                            text(
                                "SELECT pg_get_userbyid(proowner), array_to_string(proconfig, ',') "
                                "FROM pg_proc WHERE oid = "
                                "'creditshield.set_api_tenant_scope(text,bytea,boolean)'::regprocedure"
                            )
                        )
                    ).one()
                    assert restored_owner == "creditshield_migrator"
                    assert "search_path=creditshield, creditshield_private, pg_temp" in (
                        restored_config
                    )
            finally:
                subprocess.run(
                    [sys.executable, "-m", "alembic", "upgrade", "head"],
                    check=True,
                    env=migration_env,
                    capture_output=True,
                    text=True,
                )

            async with api_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                hardened_definition = await connection.scalar(
                    text(
                        "SELECT pg_get_functiondef('creditshield.set_api_tenant_scope("
                        "text,bytea,boolean)'::regprocedure)"
                    )
                )
                assert "IS DISTINCT FROM 'creditshield_api'" in hardened_definition
        finally:
            await migration_engine.dispose()
            await api_engine.dispose()
            await key_admin_engine.dispose()

    asyncio.run(scenario())
