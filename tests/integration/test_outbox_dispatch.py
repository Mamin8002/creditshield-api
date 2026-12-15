"""PostgreSQL acceptance tests for fenced, privacy-minimized outbox dispatch."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    Integration,
    Organization,
    OutboxEvent,
    Projection,
    Review,
    ReviewEvent,
    Subject,
)
from creditshield.adapters.persistence.outbox import (
    ClaimedOutboxEvent,
    claim_next_outbox_event,
    complete_outbox_event,
)
from creditshield.domain.canonical_json import canonical_sha256
from creditshield.worker.outbox import (
    OutboxNotification,
    TransientOutboxFailure,
    dispatch_outbox_batch,
    run_outbox_dispatcher,
)


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for PostgreSQL outbox tests")
    return value


@pytest.mark.postgres
def test_outbox_claim_retry_fencing_stale_and_least_privilege() -> None:
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    admin_url = _url("CREDITSHIELD_TEST_DATABASE_URL")

    async def scenario() -> None:
        worker_engine = create_async_engine(worker_url, pool_size=5, max_overflow=0)
        migration_engine = create_async_engine(migration_url)
        admin_engine = create_async_engine(admin_url)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        admin_sessions = async_sessionmaker(admin_engine, expire_on_commit=False)
        ids: dict[str, UUID] = {}

        async def seed() -> None:
            organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
            context_id = uuid4()
            decision_ids = {
                name: uuid4() for name in ("current", "stale", "crash", "retry", "sink")
            }
            revision_ids = {
                name: uuid4()
                for name in (
                    "current",
                    "stale_old",
                    "stale_current",
                    "crash",
                    "retry",
                    "sink",
                )
            }
            explanation_ids = {
                name: uuid4() for name in ("current", "stale", "crash", "retry", "sink")
            }
            event_ids = {
                name: uuid4()
                for name in (
                    "current",
                    "stale",
                    "version_stale",
                    "review",
                    "crash",
                    "retry",
                    "sink",
                )
            }
            digest = "c" * 64
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"outbox-{organization_id.hex}",
                        display_name="Outbox integration test",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="outbox-test-integration",
                        environment="test",
                        permissions=["contexts:write", "decisions:write"],
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=b"o" * 32,
                    )
                )
                await session.flush()
                session.add(
                    DecisionContext(
                        id=context_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        context_version=1,
                        operation="REGISTER_DECISION",
                        subject_binding_ref_hash=b"p" * 32,
                        product_code="TEST_PRODUCT",
                        profile_version="profile-1",
                        trusted_metadata={"test": "outbox"},
                        data_hash=digest,
                    )
                )
                session.add_all(
                    Decision(
                        id=decision_ids[name],
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=bytes([10 + index]) * 32,
                    )
                    for index, name in enumerate(decision_ids)
                )
                await session.flush()
                revisions = [
                    DecisionRevision(
                        id=revision_ids[name],
                        organization_id=organization_id,
                        decision_id=decision_ids[name],
                        integration_id=integration_id,
                        subject_id=subject_id,
                        context_id=context_id,
                        revision_version=1,
                        schema_version="creditshield.features.v1",
                        feature_snapshot={"synthetic": True},
                        trusted_snapshot={"profile_version": "profile-1"},
                        data_hash=digest,
                    )
                    for name in ("current", "crash", "retry", "sink")
                ]
                revisions.extend(
                    [
                        DecisionRevision(
                            id=revision_ids["stale_old"],
                            organization_id=organization_id,
                            decision_id=decision_ids["stale"],
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=1,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"synthetic": True},
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        ),
                        DecisionRevision(
                            id=revision_ids["stale_current"],
                            organization_id=organization_id,
                            decision_id=decision_ids["stale"],
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=2,
                            previous_revision_id=revision_ids["stale_old"],
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"synthetic": True},
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        ),
                    ]
                )
                session.add_all(revisions)
                await session.flush()
                for name in decision_ids:
                    await session.execute(
                        text(
                            "UPDATE creditshield.decisions SET current_revision_id=:revision_id, "
                            "current_version=:version WHERE organization_id=:organization_id "
                            "AND id=:decision_id"
                        ),
                        {
                            "revision_id": (
                                revision_ids["stale_current"]
                                if name == "stale"
                                else revision_ids[name]
                            ),
                            "version": 2 if name == "stale" else 1,
                            "organization_id": organization_id,
                            "decision_id": decision_ids[name],
                        },
                    )
                session.add_all(
                    [
                        Explanation(
                            id=explanation_ids["stale"],
                            organization_id=organization_id,
                            decision_id=decision_ids["stale"],
                            revision_id=revision_ids["stale_old"],
                            subject_id=subject_id,
                            status="SUPERSEDED",
                            result_version=1,
                            current=False,
                        ),
                        *[
                            Explanation(
                                id=explanation_ids[name],
                                organization_id=organization_id,
                                decision_id=decision_ids[name],
                                revision_id=revision_ids[name],
                                subject_id=subject_id,
                                status="COMPLETED",
                                result_version=3,
                                current=True,
                            )
                            for name in ("current", "crash", "retry", "sink")
                        ],
                    ]
                )
                await session.flush()
                review_id = uuid4()
                session.add(
                    Review(
                        id=review_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_ids["current"],
                        state="CREATED",
                        state_version=1,
                        frozen=False,
                    )
                )
                session.add(
                    ReviewEvent(
                        id=uuid4(),
                        organization_id=organization_id,
                        subject_id=subject_id,
                        review_id=review_id,
                        event_id=f"review-created:{review_id}",
                        payload_hash=canonical_sha256(
                            {"state": "CREATED", "review_id": str(review_id)}
                        ),
                        expected_version=1,
                        resulting_state="CREATED",
                    )
                )
                await session.flush()
                session.add_all(
                    Projection(
                        id=uuid4(),
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_ids[name],
                        result_version=3,
                        rule_version="policy-test-v1",
                        mode="FACTS_ONLY",
                        projection={
                            "facts": [
                                {
                                    "field": "MonthlyIncome",
                                    "value": "synthetic",
                                    "title": "Income",
                                    "explanation": "Synthetic fact",
                                }
                            ],
                            "official_reasons": [],
                            "risk_factors": [],
                        },
                        projection_hash="f" * 64,
                    )
                    for name in ("current", "crash", "retry", "sink")
                )
                await session.flush()

                def event(
                    name: str,
                    revision_name: str,
                    result_version: int,
                    decision_name: str | None = None,
                ) -> OutboxEvent:
                    return OutboxEvent(
                        event_id=event_ids[name],
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        event_type="explanation.ready",
                        schema_version="creditshield.explanation-ready.v1",
                        payload={
                            "decision_id": str(decision_ids[decision_name or name]),
                            "revision_id": str(revision_ids[revision_name]),
                            "result_version": result_version,
                            "features": {"must_never_leave_database": True},
                            "chat_message": "must never leave database",
                            "delivery_token": "never-send-this-token",
                        },
                        status="PENDING",
                        attempts=0,
                        available_at=datetime.now(UTC) - timedelta(seconds=1),
                    )

                session.add_all(
                    [
                        event("current", "current", 3),
                        event("stale", "stale_old", 1),
                        event("version_stale", "current", 2, decision_name="current"),
                        OutboxEvent(
                            event_id=event_ids["review"],
                            organization_id=organization_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            event_type="review.created",
                            schema_version="creditshield.review-created.v1",
                            payload={
                                "review_id": str(review_id),
                                "decision_id": str(decision_ids["current"]),
                                "revision_id": str(revision_ids["current"]),
                                "state": "CREATED",
                                "message": "must not leave the database",
                                "chat": "must not leave the database",
                                "token": "never-send-this-token",
                            },
                            status="PENDING",
                            attempts=0,
                            available_at=datetime.now(UTC) - timedelta(seconds=1),
                        ),
                        event("crash", "crash", 3),
                        event("retry", "retry", 3),
                        event("sink", "sink", 3),
                    ]
                )
                await session.flush()
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET max_attempts=1 "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": event_ids["crash"]},
                )
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET max_attempts=2 "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": event_ids["retry"]},
                )
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events "
                        "SET available_at=now()+interval '1 hour' "
                        "WHERE event_id IN (:crash_id,:retry_id,:sink_id)"
                    ),
                    {
                        "crash_id": event_ids["crash"],
                        "retry_id": event_ids["retry"],
                        "sink_id": event_ids["sink"],
                    },
                )
            ids.update(
                organization=organization_id,
                integration=integration_id,
                subject=subject_id,
                decision=decision_ids["current"],
                old_revision=revision_ids["stale_old"],
                current_revision=revision_ids["current"],
                current_explanation=explanation_ids["current"],
                current_event=event_ids["current"],
                stale_event=event_ids["stale"],
                version_stale_event=event_ids["version_stale"],
                review_event=event_ids["review"],
                review_id=review_id,
                crash_event=event_ids["crash"],
                retry_event=event_ids["retry"],
                sink_event=event_ids["sink"],
            )

        async def claim(worker_id: str) -> ClaimedOutboxEvent | None:
            async with worker_sessions() as session, session.begin():
                return await claim_next_outbox_event(session, worker_id=worker_id, lease_seconds=30)

        async def complete(
            event: ClaimedOutboxEvent, worker_id: str, *, delivered: bool, error_code=None
        ):
            async with worker_sessions() as session, session.begin():
                return await complete_outbox_event(
                    session,
                    event=event,
                    worker_id=worker_id,
                    delivered=delivered,
                    error_code=error_code,
                )

        async def status(event_id: UUID) -> tuple[str, int, int, str | None]:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                row = (
                    await session.execute(
                        text(
                            "SELECT status, attempts, fencing_token, last_error_code "
                            "FROM creditshield.outbox_events WHERE event_id=:event_id"
                        ),
                        {"event_id": event_id},
                    )
                ).one()
                return row[0], row[1], row[2], row[3]

        try:
            await seed()

            # With no explicitly configured sink, dispatch is inert: it neither
            # claims due events nor advances attempts/fencing tokens.
            database = type("WorkerDatabase", (), {"_sessions": worker_sessions})()
            no_sink = await dispatch_outbox_batch(
                database,
                worker_id="outbox-no-sink",
                sink=None,
                quarantine=type("OpenQuarantine", (), {"quarantined": False})(),
            )
            assert no_sink.skipped_no_sink and no_sink.claimed == 0
            for event_name in ("current", "stale", "version_stale", "review"):
                assert await status(ids[f"{event_name}_event"]) == ("PENDING", 0, 0, None)

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                review_candidate_count = await session.scalar(
                    text(
                        "SELECT count(*) FROM creditshield.outbox_events AS event "
                        "JOIN creditshield.organizations AS organization "
                        "ON organization.id = event.organization_id "
                        "AND organization.status = 'ACTIVE' "
                        "JOIN creditshield.integrations AS integration "
                        "ON integration.organization_id = event.organization_id "
                        "AND integration.id = event.integration_id "
                        "AND integration.status = 'ACTIVE' "
                        "JOIN creditshield.reviews AS review "
                        "ON review.organization_id = event.organization_id "
                        "AND review.id = (event.payload->>'review_id')::uuid "
                        "AND review.subject_id = event.subject_id "
                        "AND review.state = 'CREATED' AND review.state_version = 1 "
                        "JOIN creditshield.explanations AS explanation "
                        "ON explanation.organization_id = review.organization_id "
                        "AND explanation.id = review.explanation_id "
                        "AND explanation.subject_id = review.subject_id "
                        "AND explanation.decision_id = (event.payload->>'decision_id')::uuid "
                        "AND explanation.revision_id = (event.payload->>'revision_id')::uuid "
                        "JOIN creditshield.decisions AS decision "
                        "ON decision.organization_id = explanation.organization_id "
                        "AND decision.id = explanation.decision_id "
                        "AND decision.subject_id = explanation.subject_id "
                        "AND decision.integration_id = event.integration_id "
                        "AND decision.status = 'ACTIVE' "
                        "JOIN creditshield.review_events AS review_event "
                        "ON review_event.organization_id = review.organization_id "
                        "AND review_event.review_id = review.id "
                        "AND review_event.subject_id = review.subject_id "
                        "AND review_event.event_id = 'review-created:' || review.id::text "
                        "AND review_event.expected_version = 1 "
                        "AND review_event.resulting_state = 'CREATED' "
                        "WHERE event.event_id = :event_id AND event.event_type = 'review.created' "
                        "AND event.status IN ('PENDING','RUNNING') "
                        "AND event.attempts < event.max_attempts "
                        "AND event.available_at <= now() "
                        "AND (event.status = 'PENDING' OR event.locked_until <= now()) "
                        "AND event.payload->>'state' = 'CREATED'"
                    ),
                    {"event_id": ids["review_event"]},
                )
                assert review_candidate_count == 1, (
                    "review.created candidate does not satisfy claim joins",
                    review_candidate_count,
                )

            # Concurrent claimers cannot claim the same event; stale revision is suppressed.
            claimed_a, claimed_b = await asyncio.gather(claim("outbox-a"), claim("outbox-b"))
            claims = [event for event in (claimed_a, claimed_b) if event is not None]
            if len(claims) == 1:
                another = await claim("outbox-second-claim")
                if another is not None:
                    claims.append(another)
            assert len(claims) == 2
            assert len({event.event_id for event in claims}) == 2
            assert {event.event_type for event in claims} == {
                "explanation.ready",
                "review.created",
            }, [(event.event_type, event.event_id) for event in claims]
            current_claim = next(
                event for event in claims if event.event_id == ids["current_event"]
            )
            review_claim = next(event for event in claims if event.event_id == ids["review_event"])
            assert current_claim.decision_id == ids["decision"]
            assert current_claim.revision_id == ids["current_revision"]
            assert current_claim.result_version == 3
            assert current_claim.outcome == "READY"
            assert review_claim.event_type == "review.created"
            assert review_claim.review_id == ids["review_id"]
            assert review_claim.event_version == 1
            assert review_claim.result_version is None
            assert review_claim.outcome == "CREATED"
            review_worker_id = (
                "outbox-a"
                if claimed_a is not None and claimed_a.event_id == review_claim.event_id
                else "outbox-b"
                if claimed_b is not None and claimed_b.event_id == review_claim.event_id
                else "outbox-second-claim"
            )
            assert await complete(review_claim, review_worker_id, delivered=True) == "DELIVERED"
            assert (await status(ids["review_event"]))[0] == "DELIVERED"
            assert await status(ids["stale_event"]) == (
                "SUPERSEDED",
                0,
                0,
                "STALE_READY_EVENT",
            )
            assert await status(ids["version_stale_event"]) == (
                "SUPERSEDED",
                0,
                0,
                "STALE_READY_EVENT",
            )

            # Expired lease is reclaimed with a higher fencing token; old worker cannot ack.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events "
                        "SET locked_until=now()-interval '1 second' "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": current_claim.event_id},
                )
            replacement = await claim("outbox-c")
            assert replacement is not None and replacement.event_id == current_claim.event_id
            assert replacement.fencing_token > current_claim.fencing_token
            with pytest.raises(DBAPIError):
                await complete(current_claim, "outbox-a", delivered=True)
            assert await complete(replacement, "outbox-c", delivered=True) == "DELIVERED"

            # Crash on final lease: next reclaim atomically dead-letters the row.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET available_at=now() "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": ids["crash_event"]},
                )
            crash_claim = await claim("outbox-crash")
            assert crash_claim is not None and crash_claim.event_id == ids["crash_event"]
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events "
                        "SET locked_until=now()-interval '1 second' "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": crash_claim.event_id},
                )
            await claim("outbox-after-crash")
            assert await status(ids["crash_event"]) == (
                "DEAD",
                1,
                crash_claim.fencing_token,
                "MAX_ATTEMPTS_EXCEEDED",
            )

            # Transient failure schedules bounded exponential backoff; final retry is DEAD.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET available_at=now() "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": ids["retry_event"]},
                )
            retry_claim = await claim("outbox-retry")
            assert retry_claim is not None and retry_claim.event_id == ids["retry_event"]
            assert (
                await complete(
                    retry_claim,
                    "outbox-retry",
                    delivered=False,
                    error_code="SINK_TRANSIENT_FAILURE",
                )
                == "PENDING"
            )
            retry_state = await status(ids["retry_event"])
            assert retry_state[0] == "PENDING" and retry_state[1] == 1
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET available_at=now() "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": ids["retry_event"]},
                )
            final_retry = await claim("outbox-retry-final")
            assert final_retry is not None and final_retry.event_id == ids["retry_event"]
            assert (
                await complete(
                    final_retry,
                    "outbox-retry-final",
                    delivered=False,
                    error_code="SINK_TRANSIENT_FAILURE",
                )
                == "DEAD"
            )
            assert (await status(ids["retry_event"]))[3] == "MAX_ATTEMPTS_EXCEEDED"

            # End-to-end local receiver deduplicates a redelivery after a lost ack.
            class LocalReceiver:
                def __init__(self) -> None:
                    self.events: dict[UUID, OutboxNotification] = {}
                    self.duplicates = 0
                    self.first_delivery = True

                async def send(self, notification: OutboxNotification) -> None:
                    previous = self.events.get(notification.event_id)
                    if previous is not None:
                        assert previous == notification
                        self.duplicates += 1
                        return
                    self.events[notification.event_id] = notification
                    if self.first_delivery:
                        self.first_delivery = False
                        raise TransientOutboxFailure("receiver accepted; acknowledgement lost")

            class OpenQuarantine:
                @property
                def quarantined(self) -> bool:
                    return False

            receiver = LocalReceiver()
            database = type("WorkerDatabase", (), {"_sessions": worker_sessions})()
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET available_at=now() "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": ids["sink_event"]},
                )
            first_delivery = await dispatch_outbox_batch(
                database,
                worker_id="outbox-e2e",
                sink=receiver,
                quarantine=OpenQuarantine(),
                batch_size=1,
            )
            assert first_delivery.retried == 1
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events SET available_at=now() "
                        "WHERE event_id=:event_id"
                    ),
                    {"event_id": ids["sink_event"]},
                )
            second_delivery = await dispatch_outbox_batch(
                database,
                worker_id="outbox-e2e-retry",
                sink=receiver,
                quarantine=OpenQuarantine(),
                batch_size=1,
            )
            assert second_delivery.delivered == 1
            assert len(receiver.events) == 1
            assert receiver.duplicates == 1
            received = next(iter(receiver.events.values()))
            assert received.event_id == ids["sink_event"]
            assert not any(
                forbidden in repr(received).lower()
                for forbidden in ("feature", "chat", "message", "token", "payload")
            )
            assert (await status(ids["sink_event"]))[0] == "DELIVERED"

            # Graceful dispatcher shutdown finishes the in-flight delivery, then
            # leaves the next claimed work untouched for another worker.
            shutdown_event_ids = [uuid4(), uuid4()]
            shutdown_review_ids = [uuid4(), uuid4()]
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for review_id in shutdown_review_ids:
                    session.add(
                        Review(
                            id=review_id,
                            organization_id=ids["organization"],
                            subject_id=ids["subject"],
                            explanation_id=ids["current_explanation"],
                            state="CREATED",
                            state_version=1,
                            frozen=False,
                        )
                    )
                await session.flush()
                for event_id, review_id in zip(
                    shutdown_event_ids, shutdown_review_ids, strict=True
                ):
                    session.add(
                        ReviewEvent(
                            id=uuid4(),
                            organization_id=ids["organization"],
                            subject_id=ids["subject"],
                            review_id=review_id,
                            event_id=f"review-created:{review_id}",
                            payload_hash=canonical_sha256(
                                {"state": "CREATED", "review_id": str(review_id)}
                            ),
                            expected_version=1,
                            resulting_state="CREATED",
                        )
                    )
                    session.add(
                        OutboxEvent(
                            event_id=event_id,
                            organization_id=ids["organization"],
                            integration_id=ids["integration"],
                            subject_id=ids["subject"],
                            event_type="review.created",
                            schema_version="creditshield.review-created.v1",
                            payload={
                                "review_id": str(review_id),
                                "decision_id": str(ids["decision"]),
                                "revision_id": str(ids["current_revision"]),
                                "state": "CREATED",
                            },
                            status="PENDING",
                            attempts=0,
                            available_at=datetime.now(UTC) - timedelta(seconds=1),
                        )
                    )
                await session.flush()

            class ShutdownDatabase:
                _sessions = worker_sessions

                async def check(self) -> None:
                    return None

            class ShutdownSink:
                def __init__(self) -> None:
                    self.events: list[OutboxNotification] = []
                    self.closed = False

                async def send(self, notification: OutboxNotification) -> None:
                    self.events.append(notification)
                    stop_dispatch.set()

                async def aclose(self) -> None:
                    self.closed = True

            stop_dispatch = asyncio.Event()
            shutdown_sink = ShutdownSink()
            await run_outbox_dispatcher(
                ShutdownDatabase(),
                stop_dispatch,
                worker_id="outbox-graceful-shutdown",
                quarantine=OpenQuarantine(),
                sink=shutdown_sink,
                batch_size=10,
                poll_interval_seconds=0.05,
            )
            assert shutdown_sink.closed
            assert len(shutdown_sink.events) == 1
            delivered_shutdown_ids = {event.event_id for event in shutdown_sink.events}
            assert len(delivered_shutdown_ids) == 1
            shutdown_states = [await status(event_id) for event_id in shutdown_event_ids]
            assert sum(state[0] == "DELIVERED" for state in shutdown_states) == 1
            assert (
                sum(
                    state[0] == "PENDING" and state[1:] == (0, 0, None) for state in shutdown_states
                )
                == 1
            )

            # Worker has only function EXECUTE; API can append but cannot read outbox rows.
            async with admin_sessions() as session, session.begin():
                privileges = (
                    await session.execute(
                        text(
                            "SELECT has_table_privilege('creditshield_worker', "
                            "'creditshield.outbox_events','SELECT'), "
                            "has_table_privilege('creditshield_worker', "
                            "'creditshield.outbox_events','UPDATE'), "
                            "has_table_privilege('creditshield_api', "
                            "'creditshield.outbox_events','SELECT'), "
                            "has_table_privilege('creditshield_api', "
                            "'creditshield.outbox_events','INSERT'), "
                            "has_column_privilege('creditshield_api', "
                            "'creditshield.outbox_events','id','SELECT'), "
                            "has_column_privilege('creditshield_api', "
                            "'creditshield.outbox_events','payload','SELECT'), "
                            "has_function_privilege('creditshield_worker', "
                            "'creditshield.claim_next_outbox_event(text,integer)','EXECUTE'), "
                            "has_function_privilege('creditshield_api', "
                            "'creditshield.claim_next_outbox_event(text,integer)','EXECUTE')"
                        )
                    )
                ).one()
                assert tuple(privileges) == (
                    False,
                    False,
                    False,
                    True,
                    True,
                    False,
                    True,
                    False,
                )
        finally:
            await worker_engine.dispose()
            await migration_engine.dispose()
            await admin_engine.dispose()

    asyncio.run(scenario())
