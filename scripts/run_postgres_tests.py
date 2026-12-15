"""Create an isolated PostgreSQL database, exercise Alembic upgrades, then run tests."""

from __future__ import annotations

import os
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL, make_url


def _admin_connection(url: URL) -> psycopg.Connection:
    sync_url = url.set(drivername="postgresql")
    return psycopg.connect(sync_url.render_as_string(hide_password=False), autocommit=True)


def _ensure_roles(connection: psycopg.Connection, database_name: str) -> list[str]:
    group_roles = {
        "creditshield_api": (
            "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        ),
        "creditshield_worker": (
            "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        ),
        "creditshield_migrator": (
            "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"
        ),
        "creditshield_key_admin": (
            "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        ),
    }
    passwords = {
        "creditshield_api_login": os.getenv("CREDITSHIELD_API_DB_PASSWORD", "local-api-test-only"),
        "creditshield_worker_login": os.getenv(
            "CREDITSHIELD_WORKER_DB_PASSWORD", "local-worker-test-only"
        ),
        "creditshield_migrator_login": os.getenv(
            "CREDITSHIELD_MIGRATION_DB_PASSWORD", "local-migration-test-only"
        ),
        "creditshield_key_admin_login": os.getenv(
            "CREDITSHIELD_KEY_ADMIN_DB_PASSWORD", "local-key-admin-test-only"
        ),
    }
    membership_by_login = {
        "creditshield_api_login": "creditshield_api",
        "creditshield_worker_login": "creditshield_worker",
        "creditshield_migrator_login": "creditshield_migrator",
        "creditshield_key_admin_login": "creditshield_key_admin",
    }

    # PostgreSQL roles are cluster-wide, not scoped to the disposable test
    # database. Never ALTER a pre-existing role: doing so could change the
    # credentials or privileges of a running local/production service.
    required_roles = [*group_roles, *passwords]
    existing_roles = [
        role_name
        for role_name in required_roles
        if connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role_name,)).fetchone()
    ]
    if existing_roles and os.getenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES") == "1":
        if set(existing_roles) != set(required_roles):
            raise RuntimeError(
                "refusing to reuse a partial PostgreSQL application role set; "
                "provide all eight expected roles or use a fresh disposable cluster"
            )
        role_rows = connection.execute(
            "SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
            "rolinherit, rolbypassrls, rolreplication FROM pg_roles "
            "WHERE rolname = ANY(%s) ORDER BY rolname",
            (required_roles,),
        ).fetchall()
        expected_attributes = {
            "creditshield_api": (False, False, False, False, True, False, False),
            "creditshield_worker": (False, False, False, False, True, False, False),
            "creditshield_migrator": (False, False, False, False, True, True, False),
            "creditshield_key_admin": (False, False, False, False, True, False, False),
            "creditshield_api_login": (True, False, False, False, False, False, False),
            "creditshield_worker_login": (True, False, False, False, False, False, False),
            "creditshield_migrator_login": (True, False, False, False, False, False, False),
            "creditshield_key_admin_login": (True, False, False, False, False, False, False),
        }
        actual_attributes = {row[0]: tuple(row[1:]) for row in role_rows}
        if actual_attributes != expected_attributes:
            raise RuntimeError(
                "refusing to reuse PostgreSQL roles with unexpected security attributes"
            )
        actual_memberships = connection.execute(
            "SELECT member.rolname, granted.rolname, m.admin_option, "
            "m.inherit_option, m.set_option "
            "FROM pg_auth_members m "
            "JOIN pg_roles member ON member.oid=m.member "
            "JOIN pg_roles granted ON granted.oid=m.roleid "
            "WHERE member.rolname = ANY(%s) OR granted.rolname = ANY(%s) "
            "ORDER BY member.rolname, granted.rolname",
            (required_roles, required_roles),
        ).fetchall()
        expected_memberships = [
            ("creditshield_api_login", "creditshield_api", False, False, True),
            ("creditshield_key_admin_login", "creditshield_key_admin", False, False, True),
            ("creditshield_migrator_login", "creditshield_migrator", False, False, True),
            ("creditshield_worker_login", "creditshield_worker", False, False, True),
        ]
        if actual_memberships != expected_memberships:
            raise RuntimeError("refusing to reuse PostgreSQL roles with unexpected memberships")
        if not all(
            os.getenv(name)
            for name in (
                "CREDITSHIELD_API_DB_PASSWORD",
                "CREDITSHIELD_WORKER_DB_PASSWORD",
                "CREDITSHIELD_MIGRATION_DB_PASSWORD",
                "CREDITSHIELD_KEY_ADMIN_DB_PASSWORD",
            )
        ):
            raise RuntimeError(
                "reusing PostgreSQL roles requires all four matching login passwords"
            )
        connection.execute(
            sql.SQL(
                "GRANT CONNECT ON DATABASE {} TO creditshield_api, creditshield_worker, "
                "creditshield_migrator, creditshield_key_admin"
            ).format(sql.Identifier(database_name))
        )
        connection.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO creditshield_migrator").format(
                sql.Identifier(database_name)
            )
        )
        # This explicit mode is intended for the private disposable Compose E2E
        # project, whose PostgreSQL init scripts already created these roles.
        # Never alter or drop any of them; temporary database grants disappear
        # when the database itself is dropped.
        return []
    if existing_roles:
        names = ", ".join(sorted(existing_roles))
        raise RuntimeError(
            "refusing to modify existing PostgreSQL roles on a shared cluster: "
            f"{names}; use a dedicated disposable PostgreSQL instance"
        )
    if os.getenv("CREDITSHIELD_TEST_REUSE_EXISTING_ROLES") == "1":
        raise RuntimeError(
            "role reuse was requested but the expected PostgreSQL application roles do not exist"
        )

    created_roles: list[str] = []
    try:
        for role_name, attributes in group_roles.items():
            connection.execute(
                sql.SQL("CREATE ROLE {} {}").format(sql.Identifier(role_name), sql.SQL(attributes))
            )
            created_roles.append(role_name)

        for login_name, password in passwords.items():
            connection.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                ).format(sql.Identifier(login_name), sql.Literal(password))
            )
            created_roles.append(login_name)
            connection.execute(
                sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                    sql.Identifier(membership_by_login[login_name]), sql.Identifier(login_name)
                )
            )

        connection.execute(
            sql.SQL(
                "GRANT CONNECT ON DATABASE {} TO creditshield_api, creditshield_worker, "
                "creditshield_migrator, creditshield_key_admin"
            ).format(sql.Identifier(database_name))
        )
        connection.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO creditshield_migrator").format(
                sql.Identifier(database_name)
            )
        )
    except Exception:
        _drop_test_roles(connection, created_roles)
        raise
    return created_roles


def _drop_test_roles(connection: psycopg.Connection, role_names: list[str]) -> None:
    """Remove only roles created by this invocation, in login-before-group order."""

    for role_name in reversed(role_names):
        connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role_name)))


def _run(command: list[str], env: dict[str, str]) -> None:
    completed = subprocess.run(command, check=False, env=env, capture_output=True, text=True)
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr)
    if completed.returncode:
        raise subprocess.CalledProcessError(completed.returncode, command)


def _uv_command(*arguments: str) -> list[str]:
    """Use the same uv executable selected by Makefile for nested Alembic runs."""

    return [os.getenv("UV", "uv"), "run", "--frozen", *arguments]


def main() -> int:
    configured_admin_url = os.getenv("CREDITSHIELD_TEST_DATABASE_URL")
    if not configured_admin_url:
        print("CREDITSHIELD_TEST_DATABASE_URL is required", file=sys.stderr)
        return 2

    base_url = make_url(configured_admin_url)
    if base_url.drivername not in {"postgresql", "postgresql+psycopg"}:
        print("CREDITSHIELD_TEST_DATABASE_URL must use PostgreSQL/psycopg", file=sys.stderr)
        return 2

    database_name = f"creditshield_p5_{uuid4().hex[:12]}"
    admin_connection = _admin_connection(base_url)
    created = False
    created_roles: list[str] = []
    try:
        admin_connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
        )
        created = True
        created_roles = _ensure_roles(admin_connection, database_name)

        database_admin_url = base_url.set(database=database_name)
        database_admin_connection = _admin_connection(database_admin_url)
        try:
            database_admin_connection.execute(
                "GRANT USAGE, CREATE ON SCHEMA public TO creditshield_migrator"
            )
        finally:
            database_admin_connection.close()

        passwords = {
            "creditshield_api_login": os.getenv(
                "CREDITSHIELD_API_DB_PASSWORD", "local-api-test-only"
            ),
            "creditshield_worker_login": os.getenv(
                "CREDITSHIELD_WORKER_DB_PASSWORD", "local-worker-test-only"
            ),
            "creditshield_migrator_login": os.getenv(
                "CREDITSHIELD_MIGRATION_DB_PASSWORD", "local-migration-test-only"
            ),
            "creditshield_key_admin_login": os.getenv(
                "CREDITSHIELD_KEY_ADMIN_DB_PASSWORD", "local-key-admin-test-only"
            ),
        }
        env = os.environ.copy()
        env["CREDITSHIELD_TEST_DATABASE_URL"] = database_admin_url.set(
            drivername="postgresql+psycopg"
        ).render_as_string(hide_password=False)
        env["CREDITSHIELD_API_TEST_DATABASE_URL"] = database_admin_url.set(
            drivername="postgresql+psycopg",
            username="creditshield_api_login",
            password=passwords["creditshield_api_login"],
        ).render_as_string(hide_password=False)
        env["CREDITSHIELD_WORKER_TEST_DATABASE_URL"] = database_admin_url.set(
            drivername="postgresql+psycopg",
            username="creditshield_worker_login",
            password=passwords["creditshield_worker_login"],
        ).render_as_string(hide_password=False)
        env["CREDITSHIELD_MIGRATION_DATABASE_URL"] = database_admin_url.set(
            drivername="postgresql+psycopg",
            username="creditshield_migrator_login",
            password=passwords["creditshield_migrator_login"],
        ).render_as_string(hide_password=False)
        env["CREDITSHIELD_KEY_ADMIN_DATABASE_URL"] = database_admin_url.set(
            drivername="postgresql+psycopg",
            username="creditshield_key_admin_login",
            password=passwords["creditshield_key_admin_login"],
        ).render_as_string(hide_password=False)
        os.environ.update(
            {key: value for key, value in env.items() if key.startswith("CREDITSHIELD_")}
        )

        # Fresh install, previous-version upgrade, downgrade and re-upgrade.
        _run(_uv_command("alembic", "upgrade", "6f56dc2248f3"), env)
        _run(_uv_command("alembic", "upgrade", "head"), env)
        _run(_uv_command("alembic", "check"), env)
        _run(_uv_command("alembic", "downgrade", "6f56dc2248f3"), env)
        _run(_uv_command("alembic", "upgrade", "head"), env)

        import pytest

        return int(pytest.main(["-q", "-m", "postgres", "tests/integration"]))
    finally:
        if created and os.getenv("CREDITSHIELD_KEEP_TEST_DATABASE") != "1":
            admin_connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )
            _drop_test_roles(admin_connection, created_roles)
        elif created:
            print(f"Preserved PostgreSQL test database: {database_name}")
        admin_connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
