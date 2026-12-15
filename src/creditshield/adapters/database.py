"""SQLAlchemy/Psycopg adapter. No caller outside adapters needs to know its types."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from creditshield.adapters.config import Settings
from creditshield.adapters.ops.schema import check_schema_compatibility
from creditshield.adapters.persistence.credentials import verify_api_key
from creditshield.domain.canonical_json import canonical_json_text


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot satisfy a readiness check."""


class SQLAlchemyDatabase:
    """Small async PostgreSQL adapter used by API and worker processes."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        role: Literal["api", "worker"] = "api",
        api_key_pepper: str | None = None,
        expected_environment: Literal["test", "production"] = "test",
    ) -> None:
        if role == "api" and (api_key_pepper is None or len(api_key_pepper) < 32):
            raise ValueError("API database adapter requires a 32-character API-key pepper")
        self._engine = engine
        self._role = role
        self._api_key_pepper = api_key_pepper
        self._expected_environment = expected_environment
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)

    @classmethod
    def from_settings(
        cls, settings: Settings, *, role: Literal["api", "worker"] = "api"
    ) -> "SQLAlchemyDatabase":
        configured_url = (
            settings.worker_database_url
            if role == "worker" and settings.worker_database_url is not None
            else settings.database_url
        )
        engine = create_async_engine(
            configured_url.get_secret_value(),
            pool_pre_ping=True,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
            json_serializer=canonical_json_text,
        )
        environment: Literal["test", "production"] = (
            "production" if settings.environment in {"staging", "production"} else "test"
        )
        return cls(
            engine,
            role=role,
            api_key_pepper=settings.api_key_pepper.get_secret_value() if role == "api" else None,
            expected_environment=environment,
        )

    @asynccontextmanager
    async def tenant_transaction(
        self,
        *,
        service_token: str,
        subject_ref_hash: bytes | None = None,
        create_subject: bool = False,
    ) -> AsyncIterator[AsyncSession]:
        """Verify the API key inside PostgreSQL and bind an unforgeable transaction scope."""

        if self._role != "api":
            raise RuntimeError("tenant_transaction is available only on the API database adapter")
        if subject_ref_hash is not None and len(subject_ref_hash) != 32:
            raise ValueError("subject_ref_hash must be a 32-byte HMAC-SHA256 digest")
        async with self._sessions() as session, session.begin():
            identity = await verify_api_key(
                session,
                token=service_token,
                pepper=self._api_key_pepper or "",
                expected_environment=self._expected_environment,
            )
            session.info["creditshield_service_identity"] = identity
            await session.execute(
                text(
                    "SELECT creditshield.set_api_tenant_scope("
                    ":service_token, :subject_ref_hash, :create_subject)"
                ),
                {
                    "service_token": service_token,
                    "subject_ref_hash": subject_ref_hash,
                    "create_subject": create_subject,
                },
            )
            yield session
            await session.execute(text("SELECT creditshield.clear_tenant_scope()"))
            session.info.pop("creditshield_service_identity", None)

    @asynccontextmanager
    async def worker_transaction(
        self, *, job_id: UUID, worker_id: str
    ) -> AsyncIterator[AsyncSession]:
        """Bind worker access to a currently leased job, never to caller-supplied tenant IDs."""

        if self._role != "worker":
            raise RuntimeError(
                "worker_transaction is available only on the worker database adapter"
            )
        async with self._sessions() as session, session.begin():
            await session.execute(text("SET LOCAL ROLE creditshield_worker"))
            await session.execute(
                text("SELECT creditshield.set_worker_tenant_scope(:job_id, :worker_id)"),
                {"job_id": job_id, "worker_id": worker_id},
            )
            yield session
            await session.execute(text("SELECT creditshield.clear_tenant_scope()"))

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

    async def check_schema(self) -> None:
        """Reject an old, partial, or unexpectedly migrated application schema."""

        if self._role != "api":
            raise RuntimeError(
                "schema readiness probe is available only on the API database adapter"
            )
        try:
            async with self._engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                await check_schema_compatibility(connection)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("PostgreSQL schema is unavailable") from exc

    async def check_audit(self) -> None:
        """Verify the API role can append mandatory audit records."""

        if self._role != "api":
            raise RuntimeError(
                "audit readiness probe is available only on the API database adapter"
            )
        try:
            async with self._engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                allowed = await connection.scalar(
                    text(
                        "SELECT has_table_privilege(current_user, "
                        "'creditshield.audit_events', 'INSERT')"
                    )
                )
                if allowed is not True:
                    raise DatabaseUnavailableError("mandatory audit writer is unavailable")
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("mandatory audit writer is unavailable") from exc

    async def check_policy(self) -> None:
        """Verify policy read/execute grants without requiring a tenant policy row."""

        if self._role != "api":
            raise RuntimeError(
                "policy readiness probe is available only on the API database adapter"
            )
        try:
            async with self._engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_api"))
                allowed = await connection.scalar(
                    text(
                        "SELECT has_function_privilege(current_user, "
                        "'creditshield.current_disclosure_policy()', 'EXECUTE') "
                        "AND has_table_privilege(current_user, "
                        "'creditshield.disclosure_policies', 'SELECT')"
                    )
                )
                if allowed is not True:
                    raise DatabaseUnavailableError("disclosure policy reader is unavailable")
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("disclosure policy reader is unavailable") from exc

    async def close(self) -> None:
        await self._engine.dispose()
