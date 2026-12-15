"""Full E2E-01 acceptance: context-registration retry after an uncertain response.

The scenario reuses the real PostgreSQL + ASGI decision-flow integration setup,
then adds database cardinality and permission-before-idempotency assertions.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION_TEST = ROOT / "tests" / "integration" / "test_api_decision_flow.py"
REQUIRED_DATABASE_ENV = (
    "CREDITSHIELD_MIGRATION_DATABASE_URL",
    "CREDITSHIELD_API_TEST_DATABASE_URL",
    "CREDITSHIELD_KEY_ADMIN_DATABASE_URL",
    "CREDITSHIELD_WORKER_TEST_DATABASE_URL",
)
IDEMPOTENCY_KEY = "context-register-001"
_FULL_CRITERION_PASSED = False


def _load_integration_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "creditshield_e2e01_api_decision_flow", INTEGRATION_TEST
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _query_context_and_idempotency(
    database_url: str, context_id: str
) -> tuple[int, int, str]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
            context_count = await connection.scalar(
                text("SELECT count(*) FROM creditshield.decision_contexts WHERE id=:id"),
                {"id": UUID(context_id)},
            )
            idem = (
                (
                    await connection.execute(
                        text(
                            """SELECT count(*) AS row_count,
                                  count(DISTINCT resource_id) AS resource_count,
                                  min(resource_id::text) AS resource_id
                           FROM creditshield.idempotency_records
                           WHERE operation_id='registerDecisionContext'
                             AND resource_type='decision_context'
                             AND resource_id=:id"""
                        ),
                        {"id": UUID(context_id)},
                    )
                )
                .mappings()
                .one()
            )
            return int(context_count or 0), int(idem["row_count"]), str(idem["resource_id"])
    finally:
        await engine.dispose()


async def _integration_permissions(database_url: str, integration_id: UUID) -> list[str]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
            permissions = await connection.scalar(
                text("SELECT permissions FROM creditshield.integrations WHERE id=:id"),
                {"id": integration_id},
            )
            assert isinstance(permissions, list)
            return permissions
    finally:
        await engine.dispose()


async def _set_integration_permissions(
    database_url: str, integration_id: UUID, permissions: list[str]
) -> None:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
            await connection.execute(
                text(
                    "UPDATE creditshield.integrations SET permissions=CAST(:permissions AS jsonb) "
                    "WHERE id=:id"
                ),
                {"id": integration_id, "permissions": json.dumps(permissions)},
            )
    finally:
        await engine.dispose()


async def _context_integration_id(database_url: str, context_id: str) -> UUID:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
            integration_id = await connection.scalar(
                text("SELECT integration_id FROM creditshield.decision_contexts WHERE id=:id"),
                {"id": UUID(context_id)},
            )
            assert isinstance(integration_id, UUID)
            return integration_id
    finally:
        await engine.dispose()


@pytest.mark.postgres
def test_context_registration_retry_after_lost_response_is_one_stable_resource(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exercise the existing real-ASGI flow plus explicit persistence/auth checks."""

    missing = [name for name in REQUIRED_DATABASE_ENV if not os.environ.get(name)]
    if missing:
        pytest.skip(
            "real PostgreSQL + ASGI E2E-01 requires environment variables: " + ", ".join(missing)
        )

    migration_url = os.environ["CREDITSHIELD_MIGRATION_DATABASE_URL"]
    integration_module = _load_integration_module()
    original_post = httpx.AsyncClient.post
    observed_context_ids: list[str] = []
    replay_probe_count = 0
    permission_probe_count = 0

    async def observed_post(
        client: httpx.AsyncClient, url: str, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        nonlocal replay_probe_count, permission_probe_count
        response = await original_post(client, url, *args, **kwargs)
        headers = kwargs.get("headers") or {}
        if (
            str(url).endswith("/v1/decision-contexts")
            and headers.get("Idempotency-Key") == IDEMPOTENCY_KEY
            and response.status_code == 201
        ):
            observed_context_ids.append(str(response.json()["id"]))
            if len(observed_context_ids) == 2:
                replay_probe_count += 1
                context_id = observed_context_ids[0]
                assert observed_context_ids[1] == context_id

                context_count, idem_count, idem_resource_id = await _query_context_and_idempotency(
                    migration_url, context_id
                )
                assert context_count == 1, "exact retry must leave one stored decision context"
                assert idem_count == 1, "exact retry must leave one idempotency reservation"
                assert idem_resource_id == context_id, (
                    "idempotency must point to the stable context"
                )

                # Remove the integration-level grant and replay the same HTTP
                # request. Authentication still succeeds, but current permission
                # must be checked before the idempotency record can be replayed.
                integration_id = await _context_integration_id(migration_url, context_id)
                original_permissions = await _integration_permissions(migration_url, integration_id)
                assert "contexts:write" in original_permissions
                reduced_permissions = [
                    item for item in original_permissions if item != "contexts:write"
                ]
                await _set_integration_permissions(
                    migration_url, integration_id, reduced_permissions
                )
                try:
                    denied = await original_post(client, url, *args, **kwargs)
                    assert denied.status_code == 403, (
                        "revoked contexts:write must deny exact replay before idempotency; "
                        f"received {denied.status_code}: {denied.text}"
                    )
                    assert denied.json().get("code") == "PERMISSION_DENIED"
                    permission_probe_count += 1
                finally:
                    await _set_integration_permissions(
                        migration_url, integration_id, original_permissions
                    )

                context_count, idem_count, idem_resource_id = await _query_context_and_idempotency(
                    migration_url, context_id
                )
                assert context_count == 1
                assert idem_count == 1
                assert idem_resource_id == context_id
        return response

    monkeypatch.setattr(httpx.AsyncClient, "post", observed_post)
    integration_module.test_real_postgres_asgi_context_decision_revision_flow(tmp_path)

    assert len(observed_context_ids) == 2, "base ASGI flow must issue the exact context retry"
    assert observed_context_ids[0] == observed_context_ids[1]
    assert replay_probe_count == 1
    assert permission_probe_count == 1
    global _FULL_CRITERION_PASSED
    _FULL_CRITERION_PASSED = True


def test_emit_full_criterion_manifest_only_when_repository_tree_is_clean() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    manifest_path = ROOT / "artifacts" / "evidence" / "full-criterion" / "E2E-01-LOCAL_OPS.json"
    if status.strip():
        assert not manifest_path.exists()
        return
    if not _FULL_CRITERION_PASSED:
        assert not manifest_path.exists()
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    registry_sha256 = hashlib.sha256(
        (ROOT / "docs" / "production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "E2E-01",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": "make acceptance ID=E2E-01 PROFILE=LOCAL_OPS",
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "real PostgreSQL 17 schema and tenant-scoped API credentials are used",
            "context registration is exercised through the real ASGI route",
            "the exact same request body and Idempotency-Key are retried",
            "the retry returns the exact same stable decision-context ID",
            "PostgreSQL contains exactly one decision-context row for the returned ID",
            (
                "PostgreSQL contains exactly one registerDecisionContext idempotency row "
                "for that resource"
            ),
            "the idempotency reservation resource_id equals the stable decision-context ID",
            (
                "revoked contexts:write permission denies the same HTTP replay with 403 "
                "before idempotency replay"
            ),
            "permission restoration leaves the original context and idempotency resource unchanged",
        ],
        "verified_by": "tests/acceptance/test_E2E-01.py",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
