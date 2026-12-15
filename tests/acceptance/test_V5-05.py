"""Normative PostgreSQL acceptance coverage for transactional ready outbox events."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
PRODUCER_TEST = ROOT / "tests" / "integration" / "test_outbox_producer.py"
DISPATCH_TEST = ROOT / "tests" / "integration" / "test_outbox_dispatch.py"
MANIFEST = ROOT / "artifacts" / "evidence" / "full-criterion" / "V5-05-LOCAL_OPS.json"
COMMAND = "make acceptance ID=V5-05 PROFILE=LOCAL_OPS"


def _load_test_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_00_real_postgres_dispatch_redelivery_and_receiver_deduplication() -> None:
    """Run dispatcher before producer so unrelated pending rows cannot interfere."""
    module = _load_test_module("v5_05_outbox_dispatch", DISPATCH_TEST)
    module.test_outbox_claim_retry_fencing_stale_and_least_privilege()


def test_10_real_postgres_producer_transactionality_and_projection_gates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the real DB scenario: atomic rollback, typed/current/success gates."""
    module = _load_test_module("v5_05_outbox_producer", PRODUCER_TEST)
    original_complete = module.complete_explanation_job
    observed_job_ids: list[object] = []

    async def record_completion(*args: object, **kwargs: object) -> object:
        job = kwargs["job"]
        observed_job_ids.append(job.job_id)  # type: ignore[attr-defined]
        return await original_complete(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(module, "complete_explanation_job", record_completion)
    module.test_job_completion_publishes_only_current_verified_projection_atomically()

    # Duplicate success is rejected by worker tenant-scope fencing before the
    # completion wrapper is entered. The wrapper sees success, failure, stale,
    # rollback, and summary-only only.
    assert len(observed_job_ids) == 5
    assert len(set(observed_job_ids)) == 5
    migration_url = os.environ["CREDITSHIELD_MIGRATION_DATABASE_URL"]

    async def assert_rollback_state() -> None:
        engine = create_async_engine(migration_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                row = (
                    await session.execute(
                        text(
                            "SELECT job.status, explanation.status "
                            "FROM creditshield.explanation_jobs AS job "
                            "JOIN creditshield.explanations AS explanation "
                            "ON explanation.organization_id=job.organization_id "
                            "AND explanation.id=job.explanation_id "
                            "WHERE job.id=:job_id"
                        ),
                        {"job_id": observed_job_ids[4]},
                    )
                ).one()
                assert tuple(row) == ("RUNNING", "RUNNING")
        finally:
            await engine.dispose()

    asyncio.run(assert_rollback_state())


def test_underlying_database_evidence_keeps_v5_05_assertions_explicit() -> None:
    """Guard the imported PG evidence against losing its normative assertions."""
    producer = ast.parse(PRODUCER_TEST.read_text(encoding="utf-8"))
    dispatch = ast.parse(DISPATCH_TEST.read_text(encoding="utf-8"))
    producer_source = PRODUCER_TEST.read_text(encoding="utf-8")
    dispatch_source = DISPATCH_TEST.read_text(encoding="utf-8")

    assert '"decision_id"' in producer_source
    assert '"revision_id"' in producer_source
    assert '"result_version"' in producer_source
    assert 'assert set(success_rows[0]["payload"]) == {' in producer_source
    assert 'assert await outbox_rows(cases["rollback"]) == []' in producer_source
    assert 'assert await outbox_rows(cases["failure"]) == []' in producer_source
    assert 'assert await outbox_rows(cases["stale"]) == []' in producer_source
    assert 'assert await outbox_rows(cases["summary_only"]) == []' in producer_source
    assert (
        "with pytest.raises(DBAPIError):\n"
        '                await finish_case("success", final_status="DONE")' in producer_source
    )

    assert "class LocalReceiver" in dispatch_source
    assert "previous = self.events.get(notification.event_id)" in dispatch_source
    assert "assert previous == notification" in dispatch_source
    assert "assert receiver.duplicates == 1" in dispatch_source
    assert 'assert received.event_id == ids["sink_event"]' in dispatch_source

    # Keep these checks scoped to the concrete integration test functions.
    producer_functions = {
        node.name
        for node in producer.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    dispatch_functions = {
        node.name
        for node in dispatch.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert (
        "test_job_completion_publishes_only_current_verified_projection_atomically"
        in producer_functions
    )
    assert "test_outbox_claim_retry_fencing_stale_and_least_privilege" in dispatch_functions


def test_full_criterion_manifest_is_emitted_only_for_a_clean_tree() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    if status.strip():
        assert not MANIFEST.exists(), "dirty-tree run must not emit PASS evidence"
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
        "criterion_id": "V5-05",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": COMMAND,
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            (
                "real PostgreSQL completion rollback leaves job and explanation RUNNING "
                "and publishes no event"
            ),
            (
                "only current revision with a typed successful projection atomically "
                "publishes explanation.ready"
            ),
            "stale revision, summary-only projection and failed completion publish no ready event",
            (
                "ready event payload is exactly decision_id, revision_id and result_version; "
                "projection, token, features and chat content are excluded"
            ),
            (
                "outbox retry/redelivery preserves event_id and the receiver deduplicates "
                "the repeated delivery"
            ),
            (
                "PostgreSQL claim retry fencing and stale-event suppression are exercised "
                "without database mocks"
            ),
        ],
        "verified_by": "tests/acceptance/test_V5-05.py",
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
