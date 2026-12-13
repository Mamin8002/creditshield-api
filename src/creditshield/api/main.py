"""FastAPI composition root. Domain and core remain independent of this module."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from creditshield.adapters.config import Settings, get_settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.logging import configure_logging
from creditshield.api.errors import register_exception_handlers
from creditshield.api.health import router as health_router
from creditshield.api.middleware import register_request_middleware
from creditshield.application.ports import DatabaseHealthPort


def create_app(
    settings: Settings | None = None,
    database_health: DatabaseHealthPort | None = None,
) -> FastAPI:
    """Build the transport application with optional adapter injection for tests."""

    configured = settings or get_settings()
    configure_logging(configured.log_level)
    logger = logging.getLogger("creditshield.api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned_database: SQLAlchemyDatabase | None = None
        if database_health is None:
            owned_database = SQLAlchemyDatabase.from_settings(configured)
            app.state.database_health = owned_database
        else:
            app.state.database_health = database_health
        app.state.logger = logger
        try:
            yield
        finally:
            if owned_database is not None:
                await owned_database.close()

    app = FastAPI(
        title="CreditShield Core + API",
        version="0.1.0",
        description=(
            "The currently implemented HTTP surface is limited to health checks. "
            "The versioned contract in contracts/openapi.json describes planned v1 operations."
        ),
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    register_request_middleware(
        app, service_name=configured.service_name, environment=configured.environment
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    return app


app = create_app()
