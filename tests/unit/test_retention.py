from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4

import pytest

from creditshield.adapters.persistence.models import DeletionRequest, RetentionPolicy
from creditshield.adapters.persistence.retention import (
    LegalPrerequisites,
    create_deletion_request,
    evaluate_retention_eligibility,
    execute_deletion_request,
    select_candidate_subject_records,
)
from creditshield.adapters.persistence.scope import TenantScope

ORGANIZATION_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
SUBJECT_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
INTEGRATION_ID = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
SCOPE = TenantScope(ORGANIZATION_ID, SUBJECT_ID, INTEGRATION_ID)


def tenant_session() -> AsyncMock:
    session = AsyncMock()
    session.add = Mock()
    row = {
        "organization_id": ORGANIZATION_ID,
        "subject_id": SUBJECT_ID,
        "integration_id": INTEGRATION_ID,
    }
    result = Mock()
    result.mappings.return_value.one_or_none.return_value = row
    result.scalar_one.return_value = True
    session.execute.return_value = result
    return session


def test_create_deletion_request_and_audit_share_caller_transaction() -> None:
    async def scenario() -> None:
        session = tenant_session()
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ) as audit:
            request = await create_deletion_request(
                session,
                scope=SCOPE,
                category="conversations",
                reason_code="SUBJECT_REQUEST",
                actor_type="ADMIN",
                actor_id="admin-1",
            )

        scope_check_sql = str(session.execute.await_args.args[0])
        assert "creditshield.current_organization_id()" in scope_check_sql
        assert "creditshield.current_subject_id()" in scope_check_sql
        assert "creditshield.current_integration_id()" in scope_check_sql
        assert "current_setting('app." not in scope_check_sql

        assert request.organization_id == ORGANIZATION_ID
        assert request.integration_id == INTEGRATION_ID
        assert request.subject_id == SUBJECT_ID
        assert request.status == "PENDING"
        session.add.assert_called_once_with(request)
        session.flush.assert_awaited_once()
        audit.assert_awaited_once()
        audit_call = audit.await_args
        assert audit_call is not None
        assert audit_call.kwargs["action"] == "DELETION_REQUEST_CREATED"
        assert audit_call.kwargs["resource_id"] == str(request.id)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("policy", "expected_action", "expected_reason"),
    [
        (None, None, "POLICY_MISSING"),
        (
            SimpleNamespace(
                id=uuid4(), enabled=False, legal_hold=False, retention_days=30, action="DELETE"
            ),
            None,
            "POLICY_DISABLED",
        ),
        (
            SimpleNamespace(
                id=uuid4(), enabled=True, legal_hold=True, retention_days=30, action="DELETE"
            ),
            None,
            "LEGAL_HOLD_ACTIVE",
        ),
        (
            SimpleNamespace(
                id=uuid4(), enabled=True, legal_hold=False, retention_days=None, action="DELETE"
            ),
            None,
            "RETENTION_PERIOD_UNDEFINED",
        ),
        (
            SimpleNamespace(
                id=uuid4(), enabled=True, legal_hold=False, retention_days=30, action="RESTRICT"
            ),
            None,
            "POLICY_RESTRICTS",
        ),
        (
            SimpleNamespace(
                id=uuid4(), enabled=True, legal_hold=False, retention_days=30, action="ANONYMIZE"
            ),
            "ANONYMIZE",
            None,
        ),
    ],
)
def test_retention_policy_evaluation_is_fail_closed(
    policy: object | None, expected_action: str | None, expected_reason: str | None
) -> None:
    async def scenario() -> None:
        session = tenant_session()
        session.scalar.side_effect = [ORGANIZATION_ID, policy]
        result = await evaluate_retention_eligibility(
            session, organization_id=ORGANIZATION_ID, category="conversations"
        )
        assert result.action == expected_action
        assert result.reason == expected_reason

    asyncio.run(scenario())


def test_candidate_selection_requires_tenant_scope_and_explicit_subject_predicates() -> None:
    async def scenario() -> None:
        session = tenant_session()
        expected = [object()]
        session.scalars.return_value = expected
        records = await select_candidate_subject_records(
            session, scope=SCOPE, category="conversations"
        )
        assert records == expected
        statement = session.scalars.await_args.args[0]
        compiled = statement.compile()
        assert "conversations.organization_id" in str(compiled)
        assert "conversations.subject_id" in str(compiled)
        assert compiled.params["organization_id_1"] == ORGANIZATION_ID
        assert compiled.params["subject_id_1"] == SUBJECT_ID

    asyncio.run(scenario())


def test_candidate_selection_rejects_unscoped_session() -> None:
    async def scenario() -> None:
        session = tenant_session()
        result = Mock()
        result.mappings.return_value.one_or_none.return_value = None
        session.execute.return_value = result
        with pytest.raises(PermissionError, match="tenant-scoped session"):
            await select_candidate_subject_records(
                session,
                scope=SCOPE,
                category="conversations",
            )
        session.scalars.assert_not_awaited()

    asyncio.run(scenario())


def test_execution_marks_request_blocked_when_policy_is_missing() -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category="conversations",
            status="PENDING",
            reason_code="SUBJECT_REQUEST",
        )
        session.scalar.side_effect = [request, ORGANIZATION_ID, None, True]
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ) as audit:
            result = await execute_deletion_request(session, scope=SCOPE, request_id=request.id)

        assert result.status == "BLOCKED"
        assert result.reason == "POLICY_MISSING"
        assert request.status == "BLOCKED"
        assert request.reason_code == "POLICY_MISSING"
        audit.assert_awaited_once()

    asyncio.run(scenario())


def test_execution_uses_narrow_definer_function_to_block_request() -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category="conversations",
            status="PENDING",
            reason_code="SUBJECT_REQUEST",
        )
        session.scalar.side_effect = [request, ORGANIZATION_ID, None, True]
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ) as audit:
            result = await execute_deletion_request(session, scope=SCOPE, request_id=request.id)

        assert result.status == "BLOCKED"
        assert result.reason == "POLICY_MISSING"
        assert request.status == "BLOCKED"
        session.flush.assert_not_awaited()
        block_sql = str(session.scalar.await_args_list[3].args[0])
        assert "creditshield.block_deletion_request" in block_sql
        assert "has_column_privilege" not in block_sql
        lock_sql = str(session.execute.await_args_list[1].args[0])
        assert "creditshield.lock_deletion_request" in lock_sql
        request_statement = session.scalar.await_args_list[0].args[0]
        assert request_statement._for_update_arg is None
        assert request_statement.get_execution_options()["populate_existing"] is True
        audit.assert_awaited_once()
        audit_call = audit.await_args
        assert audit_call is not None
        assert audit_call.kwargs["action"] == "DELETION_REQUEST_BLOCKED"

    asyncio.run(scenario())


@pytest.mark.parametrize("category", ["decision_revisions", "projections"])
def test_execution_never_deletes_immutable_snapshots(category: str) -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category=category,
            status="PENDING",
            reason_code="SUBJECT_REQUEST",
        )
        policy = RetentionPolicy(
            organization_id=ORGANIZATION_ID,
            category=category,
            retention_days=90,
            action="DELETE",
            legal_hold=False,
            enabled=True,
        )
        session.scalar.side_effect = [request, ORGANIZATION_ID, policy, True]
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ):
            result = await execute_deletion_request(
                session,
                scope=SCOPE,
                request_id=request.id,
                legal_prerequisites=LegalPrerequisites(
                    legal_basis_reference="basis-ref",
                    approval_reference="approval-ref",
                    subject_authority_verified=True,
                    external_scope_verified=True,
                    recovery_and_journal_ready=True,
                ),
            )

        assert result.status == "BLOCKED"
        assert result.reason == "IMMUTABLE_RECORDS_REQUIRE_SEPARATE_APPROVED_HANDLING"
        assert request.status == "BLOCKED"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status", "persisted_reason"),
    [
        ("IN_PROGRESS", "SUBJECT_REQUEST"),
        ("BLOCKED", "LEGAL_HOLD_ACTIVE"),
        ("COMPLETED", "COMPLETION_RECORDED"),
    ],
)
def test_execution_does_not_reprocess_non_pending_requests(
    status: str, persisted_reason: str
) -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category="conversations",
            status=status,
            reason_code=persisted_reason,
        )
        session.scalar.return_value = request
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ) as audit:
            result = await execute_deletion_request(session, scope=SCOPE, request_id=request.id)

        assert result.status == "UNCHANGED"
        assert result.reason == persisted_reason
        assert result.request_id == request.id
        session.scalar.assert_awaited_once()
        audit.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("legal_hold", "expected_reason"),
    [(True, "LEGAL_HOLD_ACTIVE"), (False, "LEGAL_PREREQUISITES_UNSATISFIED")],
)
def test_execution_blocks_on_hold_or_missing_legal_prerequisites(
    legal_hold: bool, expected_reason: str
) -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category="conversations",
            status="PENDING",
            reason_code="SUBJECT_REQUEST",
        )
        policy = SimpleNamespace(
            id=uuid4(), enabled=True, legal_hold=legal_hold, retention_days=30, action="DELETE"
        )
        session.scalar.side_effect = [request, ORGANIZATION_ID, policy, True]
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ):
            result = await execute_deletion_request(session, scope=SCOPE, request_id=request.id)

        assert result.status == "BLOCKED"
        assert result.reason == expected_reason
        assert request.status == "BLOCKED"
        assert request.reason_code == expected_reason

    asyncio.run(scenario())


def test_execution_blocks_even_when_prerequisites_pass_without_executor() -> None:
    async def scenario() -> None:
        session = tenant_session()
        request = DeletionRequest(
            id=uuid4(),
            organization_id=ORGANIZATION_ID,
            subject_id=SUBJECT_ID,
            category="conversations",
            status="PENDING",
            reason_code="SUBJECT_REQUEST",
        )
        policy = SimpleNamespace(
            id=uuid4(), enabled=True, legal_hold=False, retention_days=30, action="DELETE"
        )
        session.scalar.side_effect = [request, ORGANIZATION_ID, policy, True]
        with patch(
            "creditshield.adapters.persistence.retention.append_audit_event",
            new_callable=AsyncMock,
        ):
            result = await execute_deletion_request(
                session,
                scope=SCOPE,
                request_id=request.id,
                legal_prerequisites=LegalPrerequisites(
                    legal_basis_reference="basis-ref",
                    approval_reference="approval-ref",
                    subject_authority_verified=True,
                    external_scope_verified=True,
                    recovery_and_journal_ready=True,
                ),
            )

        assert result.status == "BLOCKED"
        assert result.reason == "DELETION_EXECUTOR_NOT_CONFIGURED"
        assert result.executed is False
        assert request.status == "BLOCKED"

    asyncio.run(scenario())
