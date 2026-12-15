import asyncio
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.authorization import (
    bind_client_reference,
    subject_binding_reference_hash,
    subject_reference_hash,
)
from creditshield.adapters.persistence.scope import ServiceIdentity


def test_subject_reference_hash_is_stable_and_organization_scoped() -> None:
    organization_a = uuid4()
    organization_b = uuid4()
    pepper = "subject-reference-test-pepper-0000000000"

    first = subject_reference_hash("bank-client-01", pepper, organization_id=organization_a)
    repeated = subject_reference_hash("bank-client-01", pepper, organization_id=organization_a)
    other_organization = subject_reference_hash(
        "bank-client-01", pepper, organization_id=organization_b
    )

    assert first == repeated
    assert first != other_organization
    assert len(first) == 32


def test_binding_hash_uses_separate_domain_and_organization_namespace() -> None:
    organization_id = uuid4()
    pepper = "subject-reference-test-pepper-0000000000"

    binding_hash = subject_binding_reference_hash(
        "binding-01", pepper, organization_id=organization_id
    )
    subject_hash = subject_reference_hash("binding-01", pepper, organization_id=organization_id)
    assert binding_hash != subject_hash
    assert len(binding_hash) == 32


def test_subject_hash_helpers_reject_short_peppers() -> None:
    with pytest.raises(ValueError):
        subject_reference_hash("client", "short", organization_id=uuid4())
    with pytest.raises(ValueError):
        subject_binding_reference_hash("binding", "short", organization_id=uuid4())


def test_subject_binding_checks_permission_before_creating_a_subject() -> None:
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset(),
    )

    class SessionStub:
        info = {"creditshield_service_identity": identity}

        async def execute(self, *_args, **_kwargs):
            raise AssertionError("subject must not be created before permission is checked")

    async def scenario() -> None:
        await bind_client_reference(
            SessionStub(),  # type: ignore[arg-type]
            identity=identity,
            service_token="opaque-token",
            external_reference="bank-client-01",
            pepper="subject-reference-test-pepper-0000000000",
            permission="contexts:write",
            create_subject=True,
        )

    with pytest.raises(PermissionError):
        asyncio.run(scenario())
