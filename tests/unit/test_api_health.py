import asyncio
from collections.abc import Mapping

import httpx
from fastapi import FastAPI

from creditshield.adapters.config import Settings
from creditshield.api.main import create_app


class HealthyDatabase:
    async def check(self) -> None:
        return None


class UnhealthyDatabase:
    async def check(self) -> None:
        raise RuntimeError("internal connection detail must not leave the service")


def build_test_app(database: object) -> FastAPI:
    return create_app(
        Settings(_env_file=None, environment="test"),
        database_health=database,  # type: ignore[arg-type]
    )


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


def test_client_request_id_is_not_trusted() -> None:
    response = request(
        build_test_app(HealthyDatabase()),
        "/health/live",
        headers={"X-Request-ID": "bad id\r\n"},
    )
    assert response.status_code == 200
    assert response.headers["x-request-id"] != "bad id\r\n"
    assert len(response.headers["x-request-id"]) == 32
