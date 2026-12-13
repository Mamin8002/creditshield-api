"""SQLAlchemy/Psycopg adapter. No caller outside adapters needs to know its types."""

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from creditshield.adapters.config import Settings


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot satisfy a readiness check."""


class SQLAlchemyDatabase:
    """Small async PostgreSQL adapter used by API and worker processes."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @classmethod
    def from_settings(cls, settings: Settings) -> "SQLAlchemyDatabase":
        engine = create_async_engine(
            settings.database_url.get_secret_value(),
            pool_pre_ping=True,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
        )
        return cls(engine)

    async def check(self) -> None:
        try:
            async with self._engine.connect() as connection:
                result = await connection.execute(text("SELECT 1"))
                if result.scalar_one() != 1:
                    raise DatabaseUnavailableError(
                        "PostgreSQL readiness query returned an invalid result"
                    )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("PostgreSQL is unavailable") from exc

    async def close(self) -> None:
        await self._engine.dispose()
