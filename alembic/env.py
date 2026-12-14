"""Alembic environment. Migrations execute under the dedicated owner role."""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from creditshield.adapters.persistence import models as _models  # noqa: F401
from creditshield.adapters.persistence.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.environ.get("CREDITSHIELD_MIGRATION_DATABASE_URL")
if not database_url:
    raise RuntimeError("CREDITSHIELD_MIGRATION_DATABASE_URL is required for migrations")
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        version_table_schema="public",
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    connection.execute(text("SET ROLE creditshield_migrator"))
    connection.execute(
        text("CREATE SCHEMA IF NOT EXISTS creditshield AUTHORIZATION creditshield_migrator")
    )
    connection.execute(text("SET search_path TO creditshield, public"))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        compare_type=True,
        compare_server_default=True,
        version_table_schema="public",
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object | None
) -> bool:
    """Keep Alembic's own version table out of schema autogeneration diffs."""

    return not (type_ == "table" and name == "alembic_version")


def include_name(name: str | None, type_: str, parent_names: dict[str, str]) -> bool:
    """Autogenerate only the application schema; Alembic's version table lives in public."""

    if type_ == "schema":
        return name == "creditshield"
    return True


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
