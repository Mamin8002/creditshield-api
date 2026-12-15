"""Readiness privilege checks run with the actual API login identity."""

import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from creditshield.adapters.database import SQLAlchemyDatabase


@pytest.mark.postgres
def test_readiness_probes_use_api_role_and_accept_the_current_schema_head() -> None:
    database_url = os.environ.get("CREDITSHIELD_API_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("CREDITSHIELD_API_TEST_DATABASE_URL is not configured")

    async def scenario() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        database = SQLAlchemyDatabase(engine, api_key_pepper="test-only-pepper-value-32-bytes-long")
        try:
            # These succeed only after SET LOCAL ROLE creditshield_api because the
            # login role itself is NOINHERIT and receives grants through membership.
            await database.check_audit()
            await database.check_schema()
            await database.check_policy()
        finally:
            await database.close()

    asyncio.run(scenario())
