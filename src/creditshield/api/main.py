"""FastAPI composition root. Domain and core remain independent of this module."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from creditshield.adapters.config import Settings, get_settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.logging import configure_logging
from creditshield.adapters.ops.recovery import FileRecoveryJournal, RestoreQuarantine
from creditshield.adapters.ops.telemetry import metrics
from creditshield.adapters.persistence.context_workflows import (
    SQLAlchemyAuthenticatedContextGateway,
)
from creditshield.adapters.persistence.decision_write_workflows import (
    SQLAlchemyDecisionWriteGateway,
)
from creditshield.adapters.persistence.delivery_workflows import SQLAlchemyDeliveryWorkflowGateway
from creditshield.adapters.persistence.explanation_workflows import SQLAlchemyExplanationGateway
from creditshield.adapters.persistence.questions_workflows import SQLAlchemyQuestionWorkflowGateway
from creditshield.adapters.persistence.resource_workflows import SQLAlchemyClientResourceGateway
from creditshield.adapters.persistence.review_workflows import SQLAlchemyReviewWorkflowGateway
from creditshield.api.decisions import router as decisions_router
from creditshield.api.delivery import router as delivery_router
from creditshield.api.dialogs import router as dialogs_router
from creditshield.api.errors import register_exception_handlers
from creditshield.api.health import router as health_router
from creditshield.api.middleware import register_request_middleware
from creditshield.api.questions import router as questions_router
from creditshield.api.reviews import router as reviews_router
from creditshield.application.ports import DatabaseHealthPort


class _DatabaseDisclosurePolicyHealth:
    """Delegate policy-reader readiness to the active database adapter."""

    def __init__(self, database: object) -> None:
        self._database = database

    async def check(self) -> None:
        checker = getattr(self._database, "check_policy", None)
        if checker is None:
            raise RuntimeError("disclosure policy database probe is unavailable")
        await checker()


def create_app(
    settings: Settings | None = None,
    database_health: DatabaseHealthPort | None = None,
    database: object | None = None,
    recovery_quarantine: object | None = None,
    disclosure_policy_health: object | None = None,
) -> FastAPI:
    """Build the transport application with optional adapter injection for tests."""

    configured = settings or get_settings()
    configure_logging(configured.log_level)
    logger = logging.getLogger("creditshield.api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned_database: SQLAlchemyDatabase | None = None
        if database is None and database_health is None:
            owned_database = SQLAlchemyDatabase.from_settings(configured)
            app.state.database_health = owned_database
            app.state.database = owned_database
        elif database is not None:
            app.state.database = database
            app.state.database_health = database_health or database
        else:
            app.state.database_health = database_health
            app.state.database = None
        app.state.settings = configured
        app.state.metrics = metrics
        active_database = getattr(app.state, "database", None)
        app.state.resource_gateway = (
            SQLAlchemyClientResourceGateway(
                active_database,
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        app.state.context_registration_gateway = (
            SQLAlchemyAuthenticatedContextGateway(
                active_database,
                subject_reference_pepper=configured.subject_reference_pepper.get_secret_value(),
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        app.state.decision_write_gateway = (
            SQLAlchemyDecisionWriteGateway(
                active_database,
                decision_reference_pepper=configured.subject_reference_pepper.get_secret_value(),
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        app.state.explanation_gateway = (
            SQLAlchemyExplanationGateway(
                active_database,
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        app.state.delivery_workflow_gateway = (
            SQLAlchemyDeliveryWorkflowGateway(
                active_database,
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        app.state.question_workflow_gateway = (
            SQLAlchemyQuestionWorkflowGateway(
                active_database,
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
                dialog_ttl_seconds=configured.dialog_ttl_seconds,
                dialog_max_messages=configured.dialog_max_messages,
            )
            if active_database is not None
            else None
        )
        app.state.review_workflow_gateway = (
            SQLAlchemyReviewWorkflowGateway(
                active_database,
                idempotency_pepper=configured.idempotency_key_pepper.get_secret_value(),
            )
            if active_database is not None
            else None
        )
        if disclosure_policy_health is not None:
            app.state.disclosure_policy_health = disclosure_policy_health
        elif not hasattr(app.state, "disclosure_policy_health"):
            app.state.disclosure_policy_health = _DatabaseDisclosurePolicyHealth(
                app.state.database_health
            )
        if recovery_quarantine is not None:
            app.state.recovery_quarantine = recovery_quarantine
        elif not hasattr(app.state, "recovery_quarantine"):
            app.state.recovery_quarantine = RestoreQuarantine(
                configured.recovery_marker_path,
                FileRecoveryJournal(configured.recovery_journal_path),
            )
        app.state.logger = logger
        try:
            yield
        finally:
            if owned_database is not None:
                await owned_database.close()

    app = FastAPI(
        title="CreditShield Core + API",
        version="0.1.0",
        description="CreditShield versioned API for bank-integrated decision explanations.",
        docs_url="/docs" if configured.environment in {"local", "test"} else None,
        redoc_url="/redoc" if configured.environment in {"local", "test"} else None,
        openapi_url="/openapi.json" if configured.environment in {"local", "test"} else None,
        lifespan=lifespan,
    )
    register_request_middleware(
        app,
        service_name=configured.service_name,
        environment=configured.environment,
        metrics=metrics,
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(decisions_router)
    app.include_router(dialogs_router)
    app.include_router(delivery_router)
    app.include_router(questions_router)
    app.include_router(reviews_router)
    return app


app = create_app()
