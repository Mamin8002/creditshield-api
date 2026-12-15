from __future__ import annotations

import asyncio
from uuid import uuid4

from creditshield.adapters.persistence.authorization import (
    bind_client_resource,
    current_disclosure_policy,
)
from creditshield.adapters.persistence.scope import ServiceIdentity


class ResourceSession:
    def __init__(self, identity: ServiceIdentity, subject_id):
        self.info = {"creditshield_service_identity": identity}
        self.subject_id = subject_id
        self.statement = ""
        self.parameters = {}

    async def execute(self, statement, parameters):
        self.statement = str(statement)
        self.parameters = parameters

    async def scalar(self, statement):
        return self.subject_id


class PolicyResult:
    def __init__(self, row):
        self.row = row

    class Mappings:
        def __init__(self, row):
            self.row = row

        def one_or_none(self):
            return self.row

    def mappings(self):
        return self.Mappings(self.row)


class PolicySession:
    def __init__(self, row):
        self.row = row

    async def execute(self, _statement):
        return PolicyResult(self.row)


def test_resource_scope_uses_whitelisted_security_definer_binding() -> None:
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset({"explanations:read"}),
    )
    subject_id = uuid4()
    resource_id = uuid4()
    session = ResourceSession(identity, subject_id)
    scope = asyncio.run(
        bind_client_resource(
            session,
            identity=identity,
            service_token="service-token",
            resource_type="EXPLANATION",
            resource_id=resource_id,
            permission="explanations:read",
        )
    )

    assert scope.organization_id == identity.organization_id
    assert scope.integration_id == identity.integration_id
    assert scope.subject_id == subject_id
    assert "set_api_tenant_scope_from_resource" in session.statement
    assert session.parameters == {
        "service_token": "service-token",
        "resource_type": "EXPLANATION",
        "resource_id": resource_id,
    }


def test_resource_scope_denies_missing_permission_before_binding() -> None:
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset(),
    )
    session = ResourceSession(identity, uuid4())
    try:
        asyncio.run(
            bind_client_resource(
                session,
                identity=identity,
                service_token="service-token",
                resource_type="DECISION",
                resource_id=uuid4(),
                permission="decisions:write",
            )
        )
    except PermissionError:
        pass
    else:
        raise AssertionError("missing permission must fail closed")
    assert session.statement == ""


def test_disclosure_policy_lookup_fails_closed_when_no_current_row_exists() -> None:
    try:
        asyncio.run(current_disclosure_policy(PolicySession(None)))
    except RuntimeError as error:
        assert "no active disclosure policy" in str(error)
    else:
        raise AssertionError("missing active policy must fail closed")


def test_disclosure_policy_lookup_returns_current_row_without_caching() -> None:
    row = {"version": "policy-v2", "policy_json": {"version": "policy-v2"}}
    result = asyncio.run(current_disclosure_policy(PolicySession(row)))
    assert result is row
