"""Safety checks for the disposable PostgreSQL test runner."""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest

_RUNNER_PATH = Path(__file__).resolve().parents[2] / "scripts" / "run_postgres_tests.py"
_RUNNER_SPEC = spec_from_file_location("run_postgres_tests", _RUNNER_PATH)
assert _RUNNER_SPEC is not None and _RUNNER_SPEC.loader is not None
runner = module_from_spec(_RUNNER_SPEC)
_RUNNER_SPEC.loader.exec_module(runner)


class _QueryResult:
    def __init__(
        self,
        row: tuple[int] | None = None,
        rows: list[tuple[object, ...]] | None = None,
    ) -> None:
        self._row = row
        self._rows = rows or []

    def fetchone(self) -> tuple[int] | None:
        return self._row

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


class _RecordingConnection:
    def __init__(
        self,
        existing_roles: set[str] | None = None,
        role_rows: list[tuple[object, ...]] | None = None,
        memberships: list[tuple[object, ...]] | None = None,
    ) -> None:
        self.existing_roles = existing_roles or set()
        self.role_rows = role_rows or []
        self.memberships = memberships or []
        self.statements: list[Any] = []

    def execute(self, statement: Any, params: tuple[Any, ...] | None = None) -> _QueryResult:
        self.statements.append(statement)
        if isinstance(statement, str) and "SELECT 1 FROM pg_roles" in statement:
            assert params is not None
            return _QueryResult((1,) if params[0] in self.existing_roles else None)
        if isinstance(statement, str) and "SELECT rolname, rolcanlogin" in statement:
            return _QueryResult(rows=self.role_rows)
        if isinstance(statement, str) and "FROM pg_auth_members" in statement:
            return _QueryResult(rows=self.memberships)
        return _QueryResult(None)


def test_role_bootstrap_refuses_to_mutate_existing_cluster_roles() -> None:
    connection = _RecordingConnection({"creditshield_api_login"})

    with pytest.raises(RuntimeError, match="refusing to modify existing PostgreSQL roles"):
        runner._ensure_roles(connection, "disposable_test")

    assert connection.statements
    assert all(
        isinstance(statement, str) and "SELECT 1 FROM pg_roles" in statement
        for statement in connection.statements
    )


def test_role_cleanup_only_drops_roles_created_by_this_runner() -> None:
    connection = _RecordingConnection()
    created_roles = ["creditshield_api", "creditshield_api_login"]

    runner._drop_test_roles(connection, created_roles)

    assert len(connection.statements) == 2
    assert "creditshield_api_login" in str(connection.statements[0])
    assert "creditshield_api" in str(connection.statements[1])


def test_fresh_role_setup_creates_explicit_noninheriting_memberships(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES", raising=False)
    connection = _RecordingConnection()

    created_roles = runner._ensure_roles(connection, "disposable_test")

    assert len(created_roles) == 8
    role_creates = [
        str(statement) for statement in connection.statements if "CREATE ROLE" in str(statement)
    ]
    assert len(role_creates) == 8
    assert all("NOREPLICATION" in statement for statement in role_creates)
    memberships = [
        str(statement)
        for statement in connection.statements
        if "WITH INHERIT FALSE, SET TRUE" in str(statement)
    ]
    assert len(memberships) == 4


def test_nested_alembic_commands_use_the_configured_uv_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV", "/opt/tools/uv")

    assert runner._uv_command("alembic", "check") == [
        "/opt/tools/uv",
        "run",
        "--frozen",
        "alembic",
        "check",
    ]


def test_explicit_reuse_validates_roles_and_never_mutates_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    role_names = {
        "creditshield_api",
        "creditshield_worker",
        "creditshield_migrator",
        "creditshield_key_admin",
        "creditshield_api_login",
        "creditshield_worker_login",
        "creditshield_migrator_login",
        "creditshield_key_admin_login",
    }
    role_rows = [
        ("creditshield_api", False, False, False, False, True, False, False),
        ("creditshield_worker", False, False, False, False, True, False, False),
        ("creditshield_migrator", False, False, False, False, True, True, False),
        ("creditshield_key_admin", False, False, False, False, True, False, False),
        ("creditshield_api_login", True, False, False, False, False, False, False),
        ("creditshield_worker_login", True, False, False, False, False, False, False),
        ("creditshield_migrator_login", True, False, False, False, False, False, False),
        ("creditshield_key_admin_login", True, False, False, False, False, False, False),
    ]
    memberships = [
        ("creditshield_api_login", "creditshield_api", False, False, True),
        ("creditshield_key_admin_login", "creditshield_key_admin", False, False, True),
        ("creditshield_migrator_login", "creditshield_migrator", False, False, True),
        ("creditshield_worker_login", "creditshield_worker", False, False, True),
    ]
    connection = _RecordingConnection(role_names, role_rows, memberships)
    monkeypatch.setenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES", "1")
    monkeypatch.setenv("CREDITSHIELD_API_DB_PASSWORD", "api-password")
    monkeypatch.setenv("CREDITSHIELD_WORKER_DB_PASSWORD", "worker-password")
    monkeypatch.setenv("CREDITSHIELD_MIGRATION_DB_PASSWORD", "migration-password")
    monkeypatch.setenv("CREDITSHIELD_KEY_ADMIN_DB_PASSWORD", "key-admin-password")

    created_roles = runner._ensure_roles(connection, "disposable_test")

    assert created_roles == []
    assert all(
        not any(
            verb in str(statement).upper() for verb in ("CREATE ROLE", "ALTER ROLE", "DROP ROLE")
        )
        for statement in connection.statements
    )


@pytest.mark.parametrize(
    "unexpected_membership",
    [
        ("untrusted_role", "creditshield_worker", False, False, True),
        ("creditshield_api", "untrusted_group", False, False, True),
        ("creditshield_api_login", "creditshield_api", True, False, True),
        ("creditshield_worker_login", "creditshield_worker", False, True, True),
        ("creditshield_api_login", "creditshield_api", False, False, False),
    ],
)
def test_explicit_reuse_rejects_external_memberships_in_both_directions(
    monkeypatch: pytest.MonkeyPatch,
    unexpected_membership: tuple[str, str, bool, bool, bool],
) -> None:
    role_names = {
        "creditshield_api",
        "creditshield_worker",
        "creditshield_migrator",
        "creditshield_key_admin",
        "creditshield_api_login",
        "creditshield_worker_login",
        "creditshield_migrator_login",
        "creditshield_key_admin_login",
    }
    role_rows = [
        ("creditshield_api", False, False, False, False, True, False, False),
        ("creditshield_worker", False, False, False, False, True, False, False),
        ("creditshield_migrator", False, False, False, False, True, True, False),
        ("creditshield_key_admin", False, False, False, False, True, False, False),
        ("creditshield_api_login", True, False, False, False, False, False, False),
        ("creditshield_worker_login", True, False, False, False, False, False, False),
        ("creditshield_migrator_login", True, False, False, False, False, False, False),
        ("creditshield_key_admin_login", True, False, False, False, False, False, False),
    ]
    expected_memberships = [
        ("creditshield_api_login", "creditshield_api", False, False, True),
        ("creditshield_key_admin_login", "creditshield_key_admin", False, False, True),
        ("creditshield_migrator_login", "creditshield_migrator", False, False, True),
        ("creditshield_worker_login", "creditshield_worker", False, False, True),
    ]
    connection = _RecordingConnection(
        role_names, role_rows, [*expected_memberships, unexpected_membership]
    )
    monkeypatch.setenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES", "1")
    monkeypatch.setenv("CREDITSHIELD_API_DB_PASSWORD", "api-password")
    monkeypatch.setenv("CREDITSHIELD_WORKER_DB_PASSWORD", "worker-password")
    monkeypatch.setenv("CREDITSHIELD_MIGRATION_DB_PASSWORD", "migration-password")
    monkeypatch.setenv("CREDITSHIELD_KEY_ADMIN_DB_PASSWORD", "key-admin-password")

    with pytest.raises(RuntimeError, match="unexpected memberships"):
        runner._ensure_roles(connection, "disposable_test")

    membership_query = next(
        statement
        for statement in connection.statements
        if isinstance(statement, str) and "FROM pg_auth_members" in statement
    )
    assert "member.rolname = ANY(%s) OR granted.rolname = ANY(%s)" in membership_query


def test_explicit_reuse_rejects_unexpected_role_attributes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    role_names = {
        "creditshield_api",
        "creditshield_worker",
        "creditshield_migrator",
        "creditshield_key_admin",
        "creditshield_api_login",
        "creditshield_worker_login",
        "creditshield_migrator_login",
        "creditshield_key_admin_login",
    }
    bad_rows = [(role, True, True, True, True, True, True, True) for role in sorted(role_names)]
    connection = _RecordingConnection(role_names, bad_rows, [])
    monkeypatch.setenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES", "1")

    with pytest.raises(RuntimeError, match="unexpected security attributes"):
        runner._ensure_roles(connection, "disposable_test")
