"""Schema compatibility probe used by the API readiness adapter."""

from __future__ import annotations

import re
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

EXPECTED_SCHEMA_REVISION = "9b7d4e2a6f31"
REQUIRED_TABLES = (
    "audit_events",
    "conversation_messages",
    "conversations",
    "decision_contexts",
    "decisions",
    "decision_revisions",
    "disclosure_policies",
    "deletion_requests",
    "delivery_receipts",
    "delivery_tokens",
    "evidence_records",
    "explanation_jobs",
    "explanations",
    "idempotency_records",
    "integrations",
    "organizations",
    "outbox_events",
    "projections",
    "resource_versions",
    "retention_policies",
    "review_events",
    "reviews",
    "scenarios",
    "service_api_keys",
    "subjects",
    "usage_operations",
)
REQUIRED_FUNCTIONS = (
    "authenticate_service_key",
    "claim_next_explanation_job",
    "claim_next_outbox_event",
    "clear_tenant_scope",
    "complete_explanation_job",
    "complete_outbox_event",
    "get_claimed_outbox_event_created_at",
    "current_disclosure_policy",
    "key_admin_issue",
    "key_admin_credential_environment",
    "key_admin_revoke",
    "key_admin_rotate",
    "resolve_client_subject",
    "register_client_subject",
    "set_api_tenant_scope",
    "set_api_tenant_scope_from_context",
    "set_api_tenant_scope_from_resource",
    "set_worker_tenant_scope",
)


class IncompatibleSchemaError(RuntimeError):
    """Database schema is reachable but cannot safely serve this application build."""


async def check_schema_compatibility(
    connection: AsyncConnection,
    *,
    expected_revision: str = EXPECTED_SCHEMA_REVISION,
    required_tables: Iterable[str] = REQUIRED_TABLES,
) -> None:
    """Require the exact migration head and required tables in the app schema."""

    result = await connection.execute(text("SELECT version_num FROM public.alembic_version"))
    revisions = tuple(result.scalars())
    if revisions != (expected_revision,):
        raise IncompatibleSchemaError("database migration revision is not compatible")
    names = tuple(sorted(set(required_tables)))
    if not names or any(
        not isinstance(name, str)
        or re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name, flags=re.ASCII) is None
        for name in names
    ):
        raise ValueError("required table names must be non-empty SQL identifiers")
    table_result = await connection.execute(
        text(
            # pg_catalog exposes relation metadata to ordinary roles without
            # granting SELECT on application tables. information_schema.tables
            # filters this inventory by table privileges and causes false
            # missing-table readiness failures for the NOINHERIT API login.
            "SELECT c.relname FROM pg_catalog.pg_class AS c "
            "JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'creditshield' AND c.relkind IN ('r', 'p')"
        )
    )
    present = set(table_result.scalars())
    missing = set(names) - present
    if missing:
        raise IncompatibleSchemaError("database schema is missing required tables")
    function_result = await connection.execute(
        text(
            "SELECT p.proname FROM pg_catalog.pg_proc AS p "
            "JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'creditshield' AND p.prokind = 'f'"
        )
    )
    present_functions = set(function_result.scalars())
    missing_functions = set(REQUIRED_FUNCTIONS) - present_functions
    if missing_functions:
        raise IncompatibleSchemaError("database schema is missing required security functions")
    access_result = await connection.execute(
        text(
            "SELECT coalesce(bool_and("
            "has_function_privilege(current_user, p.oid, 'EXECUTE')), false) "
            "FROM pg_catalog.pg_proc AS p "
            "JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'creditshield' "
            "AND p.proname IN ('authenticate_service_key', 'set_api_tenant_scope', "
            "'clear_tenant_scope', 'set_api_tenant_scope_from_context', "
            "'set_api_tenant_scope_from_resource', 'current_disclosure_policy')"
        )
    )
    if access_result.scalar_one() is not True:
        raise IncompatibleSchemaError("API role cannot execute required access-check functions")
