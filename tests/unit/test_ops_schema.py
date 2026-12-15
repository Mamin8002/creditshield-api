import asyncio
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from creditshield.adapters.ops.schema import (
    EXPECTED_SCHEMA_REVISION,
    REQUIRED_FUNCTIONS,
    REQUIRED_TABLES,
    IncompatibleSchemaError,
    check_schema_compatibility,
)


class Result:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return iter(self.values)

    def scalar_one(self):
        return self.values[0]


class Connection:
    def __init__(
        self,
        revision=EXPECTED_SCHEMA_REVISION,
        tables=REQUIRED_TABLES,
        functions=REQUIRED_FUNCTIONS,
        can_execute=True,
    ):
        self.revision = revision
        self.tables = tables
        self.functions = functions
        self.can_execute = can_execute

    async def execute(self, _statement):
        if self.revision == "query-error":
            raise RuntimeError("database error")
        if "alembic_version" in str(_statement):
            return Result((self.revision,))
        if "has_function_privilege" in str(_statement):
            return Result((self.can_execute,))
        if "pg_proc" in str(_statement):
            return Result(self.functions)
        if "pg_class" in str(_statement):
            assert "pg_namespace" in str(_statement)
            assert "information_schema.tables" not in str(_statement)
            return Result(self.tables)
        return Result(self.tables)


def test_schema_probe_requires_expected_revision_and_tables() -> None:
    async def scenario() -> None:
        await check_schema_compatibility(
            Connection(),
            expected_revision=EXPECTED_SCHEMA_REVISION,
            required_tables=("decisions", "audit_events"),
        )
        with pytest.raises(IncompatibleSchemaError):
            await check_schema_compatibility(
                Connection(revision="old"),
                expected_revision=EXPECTED_SCHEMA_REVISION,
                required_tables=("decisions",),
            )
        with pytest.raises(IncompatibleSchemaError):
            await check_schema_compatibility(
                Connection(tables=("decisions",)),
                expected_revision=EXPECTED_SCHEMA_REVISION,
                required_tables=("audit_events",),
            )
        with pytest.raises(IncompatibleSchemaError):
            await check_schema_compatibility(
                Connection(functions=("authenticate_service_key",)),
            )
        with pytest.raises(IncompatibleSchemaError):
            await check_schema_compatibility(Connection(can_execute=False))
        with pytest.raises(ValueError):
            await check_schema_compatibility(Connection(), required_tables=("audit-events",))

    asyncio.run(scenario())


def test_readiness_revision_tracks_the_single_alembic_head() -> None:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    assert ScriptDirectory.from_config(config).get_current_head() == EXPECTED_SCHEMA_REVISION
