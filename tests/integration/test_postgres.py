import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.postgres
def test_real_postgresql_connectivity() -> None:
    database_url = os.environ.get("CREDITSHIELD_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("CREDITSHIELD_TEST_DATABASE_URL is not configured")

    async def scenario() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        try:
            async with engine.connect() as connection:
                result = await connection.execute(text("SELECT current_database(), 1"))
                database_name, probe = result.one()
                assert database_name
                assert probe == 1
        finally:
            await engine.dispose()

    import asyncio

    asyncio.run(scenario())
