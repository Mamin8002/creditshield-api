from __future__ import annotations

import asyncio
from uuid import uuid4

from creditshield.adapters.persistence.authorization import bind_client_context
from creditshield.adapters.persistence.scope import ServiceIdentity


class SessionStub:
    def __init__(self, identity: ServiceIdentity, subject_id):
        self.info = {"creditshield_service_identity": identity}
        self.subject_id = subject_id
        self.statements: list[str] = []

    async def execute(self, statement, params):
        self.statements.append(str(statement))
        assert params["service_token"] == "secret-token"
        assert params["context_id"] == context_id

    async def scalar(self, statement):
        self.statements.append(str(statement))
        return self.subject_id


context_id = uuid4()


def test_bind_client_context_calls_security_definer_and_binds_subject() -> None:
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset({"decisions:write"}),
    )
    subject_id = uuid4()
    session = SessionStub(identity, subject_id)

    scope = asyncio.run(
        bind_client_context(
            session,
            identity=identity,
            service_token="secret-token",
            context_id=context_id,
            permission="decisions:write",
        )
    )

    assert scope.organization_id == identity.organization_id
    assert scope.integration_id == identity.integration_id
    assert scope.subject_id == subject_id
    assert "set_api_tenant_scope_from_context" in session.statements[0]


def test_bind_client_context_checks_permission_before_database_call() -> None:
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset(),
    )
    session = SessionStub(identity, uuid4())

    async def scenario() -> None:
        try:
            await bind_client_context(
                session,
                identity=identity,
                service_token="secret-token",
                context_id=context_id,
                permission="decisions:write",
            )
        except PermissionError:
            return
        raise AssertionError("permission check must fail before binding")

    asyncio.run(scenario())
    assert session.statements == []
