from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest

_CLI_PATH = Path(__file__).resolve().parents[2] / "scripts" / "manage_service_api_key.py"
_CLI_SPEC = spec_from_file_location("manage_service_api_key", _CLI_PATH)
assert _CLI_SPEC is not None and _CLI_SPEC.loader is not None
cli = module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(cli)


def test_issue_arguments_are_typed_and_permissions_are_explicit() -> None:
    organization_id, integration_id = uuid4(), uuid4()
    args = cli.build_parser().parse_args(
        [
            "issue",
            "--organization-id",
            str(organization_id),
            "--integration-id",
            str(integration_id),
            "--environment",
            "test",
            "--permissions",
            "decision:write,explanation:read",
            "--expires-in-days",
            "30",
        ]
    )
    assert args.organization_id == organization_id
    assert args.integration_id == integration_id
    assert args.permissions == "decision:write,explanation:read"
    assert args.expires_in_days == 30


@pytest.mark.parametrize("command", ["rotate", "revoke"])
def test_lifecycle_commands_require_a_credential_id(command: str) -> None:
    credential_id = uuid4()
    args = cli.build_parser().parse_args([command, "--credential-id", str(credential_id)])
    assert args.credential_id == credential_id


def test_check_access_command_requires_no_mutation_arguments() -> None:
    args = cli.build_parser().parse_args(["check-access"])
    assert args.command == "check-access"


def test_revoke_command_runs_without_expiry_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    credential_id = uuid4()

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def begin(self) -> FakeSession:
            return self

        async def execute(self, *_args: object, **_kwargs: object) -> None:
            return None

        async def scalar(self, *_args: object, **_kwargs: object) -> bool:
            return True

    class FakeEngine:
        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(cli, "create_async_engine", lambda *_args, **_kwargs: FakeEngine())
    monkeypatch.setattr(cli, "async_sessionmaker", lambda *_args, **_kwargs: lambda: FakeSession())
    args = cli.build_parser().parse_args(["revoke", "--credential-id", str(credential_id)])

    result = asyncio.run(cli._run_command(args, "postgresql+psycopg://key-admin@db/test", "p" * 40))

    assert result == {"credential_id": str(credential_id), "revoked": True}


def test_rotate_help_explains_staged_activation_and_separate_revocation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.build_parser().parse_args(["rotate", "--help"])
    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "keeping the source token valid" in output
    assert "run revoke" in output


def test_missing_operator_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREDITSHIELD_KEY_ADMIN_DATABASE_URL", raising=False)
    monkeypatch.delenv("CREDITSHIELD_API_KEY_PEPPER", raising=False)
    with pytest.raises(ValueError, match="CREDITSHIELD_KEY_ADMIN_DATABASE_URL"):
        cli._required_environment()


def test_operator_url_must_use_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDITSHIELD_KEY_ADMIN_DATABASE_URL", "sqlite:///local.db")
    monkeypatch.setenv("CREDITSHIELD_API_KEY_PEPPER", "x" * 40)
    with pytest.raises(ValueError, match=r"postgresql\+psycopg"):
        cli._required_environment()


def test_operator_url_must_use_the_dedicated_key_admin_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CREDITSHIELD_KEY_ADMIN_DATABASE_URL",
        "postgresql+psycopg://creditshield_migrator_login:secret@db/creditshield",
    )
    monkeypatch.setenv("CREDITSHIELD_API_KEY_PEPPER", "x" * 40)
    with pytest.raises(ValueError, match="creditshield_key_admin_login"):
        cli._required_environment()


def test_operator_pepper_must_have_minimum_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CREDITSHIELD_KEY_ADMIN_DATABASE_URL",
        "postgresql+psycopg://creditshield_key_admin_login@db/creditshield",
    )
    monkeypatch.setenv("CREDITSHIELD_API_KEY_PEPPER", "too-short")
    with pytest.raises(ValueError, match="at least 32 characters"):
        cli._required_environment()


def test_production_key_lifecycle_rejects_local_pepper() -> None:
    with pytest.raises(ValueError, match="production service keys"):
        cli._validate_pepper_for_environment("production", "local-" + "p" * 40)
    cli._validate_pepper_for_environment("test", "local-" + "p" * 40)


def test_new_raw_token_is_printed_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    token = "cs_test_0123456789ab_" + "x" * 43
    monkeypatch.setenv(
        "CREDITSHIELD_KEY_ADMIN_DATABASE_URL",
        "postgresql+psycopg://creditshield_key_admin_login:secret@db/creditshield",
    )
    monkeypatch.setenv("CREDITSHIELD_API_KEY_PEPPER", "p" * 40)

    async def fake_run_command(_args: object, _database_url: str, _pepper: str) -> dict[str, str]:
        return {"credential_id": str(uuid4()), "token": token}

    monkeypatch.setattr(cli, "_run_command", fake_run_command)
    result = cli.main(
        [
            "issue",
            "--organization-id",
            str(uuid4()),
            "--integration-id",
            str(uuid4()),
            "--environment",
            "test",
            "--permissions",
            "decision:write",
        ]
    )
    output = capsys.readouterr()
    assert result == 0
    assert json.loads(output.out)["token"] == token
    assert output.out.count(token) == 1
    assert output.err == ""


def test_authentication_intersects_key_and_live_integration_permissions() -> None:
    from creditshield.adapters.persistence.credentials import verify_api_key

    token = "cs_test_0123456789ab_" + "a" * 43
    pepper = "p" * 40
    row = {
        "verification_hash": hmac.new(pepper.encode(), token.encode(), hashlib.sha256).digest(),
        "revoked_at": None,
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
        "environment": "test",
        "integration_status": "ACTIVE",
        "integration_environment": "test",
        "permissions": ["decisions:write", "explanation:read"],
        "integration_permissions": ["decisions:write"],
        "organization_id": uuid4(),
        "integration_id": uuid4(),
        "credential_id": uuid4(),
    }

    class Result:
        def mappings(self) -> Result:
            return self

        def one_or_none(self) -> dict[str, object]:
            return row

    class Session:
        touched = False

        async def execute(self, statement: object, _params: object = None) -> Result:
            if "authenticate_service_key" in str(statement):
                return Result()
            if "touch_service_key" in str(statement):
                self.touched = True
            return Result()

    session = Session()
    identity = asyncio.run(
        verify_api_key(
            session,  # type: ignore[arg-type]
            token=token,
            pepper=pepper,
            expected_environment="test",
        )
    )
    assert identity.permissions == frozenset({"decisions:write"})
    assert session.touched


def test_authentication_rejects_key_when_integration_revokes_all_grants() -> None:
    from creditshield.adapters.persistence.credentials import (
        InvalidServiceCredential,
        verify_api_key,
    )

    token = "cs_test_0123456789ab_" + "b" * 43
    pepper = "p" * 40
    row = {
        "verification_hash": hmac.new(pepper.encode(), token.encode(), hashlib.sha256).digest(),
        "revoked_at": None,
        "expires_at": None,
        "environment": "test",
        "integration_status": "ACTIVE",
        "integration_environment": "test",
        "permissions": ["decisions:write"],
        "integration_permissions": [],
        "organization_id": uuid4(),
        "integration_id": uuid4(),
        "credential_id": uuid4(),
    }

    class Result:
        def mappings(self) -> Result:
            return self

        def one_or_none(self) -> dict[str, object]:
            return row

    class Session:
        touched = False

        async def execute(self, statement: object, _params: object = None) -> Result:
            if "authenticate_service_key" in str(statement):
                return Result()
            if "touch_service_key" in str(statement):
                self.touched = True
            return Result()

    session = Session()

    async def verify() -> None:
        with pytest.raises(InvalidServiceCredential):
            await verify_api_key(
                session,  # type: ignore[arg-type]
                token=token,
                pepper=pepper,
                expected_environment="test",
            )

    asyncio.run(verify())
    assert not session.touched
