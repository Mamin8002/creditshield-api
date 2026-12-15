import asyncio
from collections.abc import Mapping

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from creditshield.adapters.config import Settings
from creditshield.api.main import create_app


class HealthyDatabase:
    async def check(self) -> None:
        return None

    async def check_schema(self) -> None:
        return None

    async def check_audit(self) -> None:
        return None


class UnhealthyDatabase:
    async def check(self) -> None:
        raise RuntimeError("internal connection detail must not leave the service")

    async def check_schema(self) -> None:
        return None

    async def check_audit(self) -> None:
        return None


class HealthyPolicy:
    async def check(self) -> None:
        return None


def build_test_app(database: object, *, include_policy: bool = True) -> FastAPI:
    options = {"disclosure_policy_health": HealthyPolicy()} if include_policy else {}
    app = create_app(
        Settings(_env_file=None, environment="test"),
        database_health=database,  # type: ignore[arg-type]
        **options,
    )
    app.state.recovery_quarantine = type("OpenQuarantine", (), {"quarantined": False})()
    return app


def request(app: FastAPI, path: str, headers: Mapping[str, str] | None = None) -> httpx.Response:
    async def scenario() -> httpx.Response:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.get(path, headers=headers)

    return asyncio.run(scenario())


def test_live_endpoint_does_not_depend_on_database() -> None:
    response = request(build_test_app(UnhealthyDatabase()), "/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "live"}
    assert response.headers["x-request-id"]


def test_ready_requires_database() -> None:
    response = request(build_test_app(HealthyDatabase()), "/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_ready_returns_safe_503_when_database_fails() -> None:
    response = request(
        build_test_app(UnhealthyDatabase()),
        "/health/ready",
        headers={"X-Request-ID": "test-request-42"},
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    body = response.json()
    assert body["code"] == "DEPENDENCY_UNAVAILABLE"
    assert body["trace_id"] == response.headers["x-request-id"]
    assert "internal connection detail" not in response.text


def test_ready_fails_closed_when_schema_probe_is_missing() -> None:
    class ReachableDatabase:
        async def check(self) -> None:
            return None

    response = request(build_test_app(ReachableDatabase()), "/health/ready")
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_ready_fails_closed_when_recovery_provider_is_missing() -> None:
    app = build_test_app(HealthyDatabase())
    del app.state.recovery_quarantine
    response = request(app, "/health/ready")
    assert response.status_code == 503


def test_ready_fails_closed_when_audit_probe_is_missing() -> None:
    class DatabaseWithoutAudit:
        async def check(self) -> None:
            return None

        async def check_schema(self) -> None:
            return None

    response = request(build_test_app(DatabaseWithoutAudit()), "/health/ready")
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_ready_fails_closed_when_disclosure_policy_provider_is_missing() -> None:
    app = build_test_app(HealthyDatabase(), include_policy=False)
    response = request(app, "/health/ready")
    assert response.status_code == 503


def test_prometheus_endpoint_exposes_only_operational_metrics() -> None:
    response = request(build_test_app(HealthyDatabase()), "/metrics")
    assert response.status_code == 200
    assert "creditshield_dependency_checks_total" in response.text
    assert "borrower" not in response.text


def test_client_request_id_is_not_trusted() -> None:
    response = request(
        build_test_app(HealthyDatabase()),
        "/health/live",
        headers={"X-Request-ID": "bad id\r\n"},
    )
    assert response.status_code == 200
    assert response.headers["x-request-id"] != "bad id\r\n"
    assert len(response.headers["x-request-id"]) == 32


def test_swagger_and_openapi_are_enabled_only_for_local_and_test() -> None:
    local = create_app(Settings(_env_file=None, environment="local"))
    test = create_app(Settings(_env_file=None, environment="test"))
    secure_settings = {
        "database_url": SecretStr("postgresql+psycopg://api:secure-password@db/creditshield"),
        "worker_database_url": SecretStr(
            "postgresql+psycopg://worker:secure-password@db/creditshield"
        ),
        "api_key_pepper": SecretStr("production-api-pepper-value-that-is-long-enough"),
        "subject_reference_pepper": SecretStr(
            "production-subject-pepper-value-that-is-long-enough"
        ),
        "idempotency_key_pepper": SecretStr(
            "production-idempotency-pepper-value-that-is-long-enough"
        ),
        "dialog_ttl_seconds": 3600,
        "dialog_max_messages": 20,
    }
    production = create_app(Settings(_env_file=None, environment="production", **secure_settings))
    staging = create_app(Settings(_env_file=None, environment="staging", **secure_settings))

    assert local.docs_url == "/docs" and local.openapi_url == "/openapi.json"
    assert test.docs_url == "/docs" and test.openapi_url == "/openapi.json"
    assert production.docs_url is None and production.openapi_url is None
    assert staging.docs_url is None and staging.openapi_url is None
