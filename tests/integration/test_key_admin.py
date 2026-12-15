"""PostgreSQL privilege boundary for the service-key administration role."""

from __future__ import annotations

import asyncio
import hashlib
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def _required_url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for key-admin PostgreSQL tests")
    return value


@pytest.mark.postgres
def test_key_admin_has_only_definer_key_lifecycle_access() -> None:
    migration_url = _required_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    key_admin_url = _required_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        organization_id, integration_id = uuid4(), uuid4()
        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text("""INSERT INTO creditshield.organizations
                        (id, slug, display_name, status)
                        VALUES (:id, :slug, 'Key admin test', 'ACTIVE')"""),
                    {"id": organization_id, "slug": f"key-admin-{organization_id.hex}"},
                )
                await session.execute(
                    text("""INSERT INTO creditshield.integrations
                        (id, organization_id, name, environment, permissions, status)
                        VALUES (:id, :organization_id, 'Key admin test', 'test',
                                jsonb_build_array(
                                    'decisions:write', 'explanation:read'
                                ), 'ACTIVE')"""),
                    {"id": integration_id, "organization_id": organization_id},
                )

            # Every denied statement gets its own transaction because PostgreSQL
            # marks a transaction failed after a permission error.
            for statement in (
                "SELECT * FROM creditshield.service_api_keys",
                "INSERT INTO creditshield.service_api_keys DEFAULT VALUES",
                "UPDATE creditshield.organizations SET status='SUSPENDED'",
                "DELETE FROM creditshield.integrations",
            ):
                with pytest.raises(DBAPIError):
                    async with key_admin_engine.begin() as connection:
                        await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                        await connection.execute(text(statement))

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                role_rows = (
                    await connection.execute(
                        text(
                            "SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, "
                            "rolcreaterole, rolreplication, rolbypassrls FROM pg_roles "
                            "WHERE rolname IN ("
                            "'creditshield_api','creditshield_worker','creditshield_migrator',"
                            "'creditshield_key_admin','creditshield_api_login',"
                            "'creditshield_worker_login','creditshield_migrator_login',"
                            "'creditshield_key_admin_login')"
                        )
                    )
                ).all()
                actual_roles = {name: tuple(attributes) for name, *attributes in role_rows}
                assert actual_roles == {
                    "creditshield_api": (False, False, False, False, False, False),
                    "creditshield_worker": (False, False, False, False, False, False),
                    "creditshield_migrator": (False, False, False, False, False, True),
                    "creditshield_key_admin": (False, False, False, False, False, False),
                    "creditshield_api_login": (True, False, False, False, False, False),
                    "creditshield_worker_login": (True, False, False, False, False, False),
                    "creditshield_migrator_login": (True, False, False, False, False, False),
                    "creditshield_key_admin_login": (True, False, False, False, False, False),
                }
                memberships = (
                    await connection.execute(
                        text(
                            "SELECT member.rolname, granted.rolname, membership.admin_option, "
                            "membership.inherit_option, membership.set_option "
                            "FROM pg_auth_members AS membership "
                            "JOIN pg_roles AS member ON member.oid = membership.member "
                            "JOIN pg_roles AS granted ON granted.oid = membership.roleid "
                            "WHERE member.rolname IN ("
                            "'creditshield_api_login','creditshield_worker_login',"
                            "'creditshield_migrator_login','creditshield_key_admin_login') "
                            "OR granted.rolname IN ("
                            "'creditshield_api','creditshield_worker',"
                            "'creditshield_migrator','creditshield_key_admin')"
                        )
                    )
                ).all()
                assert set(memberships) == {
                    ("creditshield_api_login", "creditshield_api", False, False, True),
                    ("creditshield_worker_login", "creditshield_worker", False, False, True),
                    ("creditshield_migrator_login", "creditshield_migrator", False, False, True),
                    (
                        "creditshield_key_admin_login",
                        "creditshield_key_admin",
                        False,
                        False,
                        True,
                    ),
                }
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege(current_user, "
                            "'creditshield.service_api_keys', 'SELECT')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text("SELECT has_schema_privilege(current_user, 'creditshield', 'USAGE')")
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text("SELECT has_schema_privilege(current_user, 'creditshield', 'CREATE')")
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege(current_user, "
                            "'creditshield.service_api_keys', 'INSERT,UPDATE,DELETE')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_key_admin', "
                            "'public.alembic_version', 'SELECT')"
                        )
                    )
                    is False
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_api', "
                            "'public.alembic_version', 'SELECT')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_table_privilege('creditshield_worker', "
                            "'public.alembic_version', 'SELECT')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_key_admin', "
                            "'creditshield.key_admin_issue(uuid,uuid,text,bytea,bytea,text,"
                            "jsonb,timestamptz,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is True
                )
                assert (
                    await connection.scalar(
                        text(
                            "SELECT has_function_privilege('creditshield_api', "
                            "'creditshield.key_admin_issue(uuid,uuid,text,bytea,bytea,text,"
                            "jsonb,timestamptz,uuid)', "
                            "'EXECUTE')"
                        )
                    )
                    is False
                )
                credential_id = await connection.scalar(
                    text("""SELECT creditshield.key_admin_issue(
                        :organization_id, :integration_id, :prefix, :verification_hash,
                        :token_digest, 'test', jsonb_build_array('decisions:write'), NULL, NULL
                    )"""),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_id,
                        "prefix": f"cs_test_{uuid4().hex[:12]}",
                        "verification_hash": hashlib.sha256(b"verification").digest(),
                        "token_digest": hashlib.sha256(b"token").digest(),
                    },
                )
                assert credential_id is not None
                rotated = (
                    await connection.execute(
                        text("""SELECT * FROM creditshield.key_admin_rotate(
                            :credential_id, :prefix, :verification_hash, :token_digest, NULL
                        )"""),
                        {
                            "credential_id": credential_id,
                            "prefix": f"cs_test_{uuid4().hex[:12]}",
                            "verification_hash": hashlib.sha256(b"verification-2").digest(),
                            "token_digest": hashlib.sha256(b"token-2").digest(),
                        },
                    )
                ).one()
                assert rotated.environment == "test"
                assert rotated.permissions == ["decisions:write"]
                assert (
                    await connection.scalar(
                        text("SELECT creditshield.key_admin_revoke(:id)"),
                        {"id": credential_id},
                    )
                    is True
                )

            # Inspect audit rows through the migrator role; key-admin deliberately
            # has no direct table access and RLS helper execution is not granted.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                audit_rows = (
                    await session.execute(
                        text(
                            "SELECT id, action, actor_type, actor_id "
                            "FROM creditshield.audit_events "
                            "WHERE organization_id=:organization_id "
                            "AND action IN ('SERVICE_KEY_ISSUED','SERVICE_KEY_ROTATED',"
                            "'SERVICE_KEY_REVOKED') ORDER BY action"
                        ),
                        {"organization_id": organization_id},
                    )
                ).all()
                assert {action for _event_id, action, _actor_type, _actor_id in audit_rows} == {
                    "SERVICE_KEY_ISSUED",
                    "SERVICE_KEY_ROTATED",
                    "SERVICE_KEY_REVOKED",
                }
                assert all(event_id is not None for event_id, *_ in audit_rows)
                assert all(actor_type == "ADMIN" for _, _, actor_type, _ in audit_rows)
                assert all(
                    actor_id == "creditshield_key_admin_login" for _, _, _, actor_id in audit_rows
                )

        finally:
            # The PostgreSQL runner drops the whole isolated test database after
            # the suite. Preserve append-only audit events until that disposal.
            await key_admin_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
