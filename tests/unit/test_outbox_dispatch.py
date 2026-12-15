from __future__ import annotations

import asyncio
from dataclasses import fields, replace
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.outbox import (
    ClaimedOutboxEvent,
    complete_outbox_event,
)
from creditshield.worker import outbox
from creditshield.worker.outbox import (
    DispatchReport,
    OutboxNotification,
    TransientOutboxFailure,
    dispatch_outbox_batch,
    run_outbox_dispatcher,
)


def _event(token: int = 1) -> ClaimedOutboxEvent:
    return ClaimedOutboxEvent(
        event_type="explanation.ready",
        event_id=uuid4(),
        schema_version="creditshield.explanation-ready.v1",
        organization_id=uuid4(),
        decision_id=uuid4(),
        revision_id=uuid4(),
        result_version=3,
        review_id=None,
        event_version=3,
        outcome="READY",
        fencing_token=token,
    )


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class _SessionFactory:
    def __call__(self):
        return self

    async def __aenter__(self):
        return _Session()

    async def __aexit__(self, *_args):
        return None

    def begin(self):
        return _Transaction()


class _Session:
    def begin(self):
        return _Transaction()


class _Database:
    _sessions = _SessionFactory()

    def __init__(self) -> None:
        self.checked = False

    async def check(self) -> None:
        self.checked = True


class _Quarantine:
    def __init__(self, quarantined: bool = False) -> None:
        self.quarantined = quarantined


class _Receiver:
    """Local test receiver: event_id is stable and duplicate content is idempotent."""

    def __init__(self) -> None:
        self.events: dict[object, OutboxNotification] = {}
        self.duplicates = 0

    async def send(self, event: OutboxNotification) -> None:
        previous = self.events.get(event.event_id)
        if previous is not None:
            if previous != event:
                raise ValueError("event_id reused with changed content")
            self.duplicates += 1
            return
        self.events[event.event_id] = event


def test_no_sink_does_not_claim_or_report_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        async def unexpected_claim(*_args, **_kwargs):
            raise AssertionError("must not claim without a configured sink")

        monkeypatch.setattr(outbox, "claim_next_outbox_event", unexpected_claim)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-a",
            quarantine=_Quarantine(),
        )
        assert report == DispatchReport(skipped_no_sink=True)

    asyncio.run(scenario())


def test_restore_quarantine_blocks_claim_and_send(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        async def unexpected_claim(*_args, **_kwargs):
            raise AssertionError("quarantine must block claims")

        monkeypatch.setattr(outbox, "claim_next_outbox_event", unexpected_claim)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-a",
            sink=_Receiver(),
            quarantine=_Quarantine(quarantined=True),
        )
        assert report == DispatchReport(stopped_by_quarantine=True)

    asyncio.run(scenario())


def test_dispatch_sends_only_allowlisted_ids_and_deduplicates_event_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _event()
        receiver = _Receiver()
        claims = 0
        completions: list[tuple[object, bool, str | None]] = []

        async def claim(*_args, **_kwargs):
            nonlocal claims
            claims += 1
            return event if claims == 1 else None

        async def complete(_session, *, event, worker_id, delivered, error_code=None):
            assert worker_id == "worker-a"
            completions.append((event.event_id, delivered, error_code))
            return "DELIVERED"

        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-a",
            sink=receiver,
            quarantine=_Quarantine(),
            batch_size=3,
        )
        assert report.claimed == report.delivered == 1
        assert completions == [(event.event_id, True, None)]
        assert receiver.duplicates == 0
        sent = next(iter(receiver.events.values()))
        assert {field.name for field in fields(sent)} == {
            "event_type",
            "event_id",
            "schema_version",
            "organization_id",
            "decision_id",
            "revision_id",
            "result_version",
            "review_id",
            "event_version",
            "outcome",
            "occurred_at",
        }
        serialized = repr(sent).lower()
        for forbidden in ("feature", "chat", "message", "token", "payload", "projection"):
            assert forbidden not in serialized

        # A receiver sees the same stable event ID on a retry and records one event.
        await receiver.send(sent)
        assert len(receiver.events) == 1
        assert receiver.duplicates == 1

    asyncio.run(scenario())


def test_review_created_notification_contains_only_state_and_ids() -> None:
    event = ClaimedOutboxEvent(
        event_type="review.created",
        event_id=uuid4(),
        schema_version="creditshield.review-created.v1",
        organization_id=uuid4(),
        decision_id=uuid4(),
        revision_id=uuid4(),
        result_version=None,
        review_id=uuid4(),
        event_version=1,
        outcome="CREATED",
        fencing_token=4,
    )
    notification = outbox._notification(event)
    assert notification.event_type == "review.created"
    assert notification.event_version == 1
    assert notification.result_version is None
    assert notification.review_id == event.review_id
    serialized = repr(notification).lower()
    for forbidden in ("feature", "chat", "message", "token", "payload", "disputed_fields"):
        assert forbidden not in serialized


def test_transient_sink_failure_is_retried_without_logging_exception_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _event()
        claims = 0
        completed: list[tuple[bool, str | None]] = []

        class FailingSink:
            async def send(self, _event: OutboxNotification) -> None:
                raise TransientOutboxFailure("contains message/token and must not be logged")

        async def claim(*_args, **_kwargs):
            nonlocal claims
            claims += 1
            return event if claims == 1 else None

        async def complete(_session, *, event, worker_id, delivered, error_code=None):
            completed.append((delivered, error_code))
            return "PENDING"

        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-a",
            sink=FailingSink(),
            quarantine=_Quarantine(),
        )
        assert report.retried == 1
        assert completed == [(False, "SINK_TRANSIENT_FAILURE")]

    asyncio.run(scenario())


def test_quarantine_closing_during_send_leaves_lease_unacknowledged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _event()
        quarantine = _Quarantine()
        completed: list[object] = []

        class ClosingReceiver(_Receiver):
            async def send(self, notification: OutboxNotification) -> None:
                await super().send(notification)
                quarantine.quarantined = True

        async def claim(*_args, **_kwargs):
            return event

        async def complete(*_args, **_kwargs):
            completed.append(event.event_id)
            return "DELIVERED"

        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-a",
            sink=ClosingReceiver(),
            quarantine=quarantine,
        )
        assert report.stopped_by_quarantine
        assert completed == []

    asyncio.run(scenario())


def test_receiver_rejects_changed_content_for_same_event_id() -> None:
    async def scenario() -> None:
        receiver = _Receiver()
        event = _event()
        notification = outbox._notification(event)
        await receiver.send(notification)
        changed = replace(notification, result_version=notification.result_version + 1)
        with pytest.raises(ValueError, match="changed content"):
            await receiver.send(changed)

    asyncio.run(scenario())


def test_dispatch_stops_before_claim_when_shutdown_is_already_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async def unexpected_claim(*_args, **_kwargs):
            raise AssertionError("shutdown must prevent a new claim")

        monkeypatch.setattr(outbox, "claim_next_outbox_event", unexpected_claim)
        stop = asyncio.Event()
        stop.set()
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-stop",
            sink=_Receiver(),
            quarantine=_Quarantine(),
            stop_event=stop,
        )
        assert report.stopped_by_shutdown
        assert report.claimed == report.delivered == 0

    asyncio.run(scenario())


def test_shutdown_during_send_acknowledges_current_event_and_does_not_claim_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        events = [_event(1), _event(2)]
        stop = asyncio.Event()
        claims = 0
        acknowledgements: list[tuple[object, bool]] = []

        class StoppingReceiver(_Receiver):
            async def send(self, notification: OutboxNotification) -> None:
                await super().send(notification)
                stop.set()

        async def claim(*_args, **_kwargs):
            nonlocal claims
            event = events[claims] if claims < len(events) else None
            claims += 1
            return event

        async def complete(_session, *, event, delivered, **_kwargs):
            acknowledgements.append((event.event_id, delivered))
            return "DELIVERED"

        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        stopping_receiver = StoppingReceiver()
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-stop-after-send",
            sink=stopping_receiver,
            quarantine=_Quarantine(),
            batch_size=10,
            stop_event=stop,
        )
        assert claims == 1
        assert len(stopping_receiver.events) == 1
        assert acknowledgements == [(events[0].event_id, True)]
        assert report.claimed == report.delivered == 1
        assert report.stopped_by_shutdown

    asyncio.run(scenario())


def test_shutdown_after_claim_before_send_leaves_committed_lease_for_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _event()
        stop = asyncio.Event()
        sent: list[OutboxNotification] = []
        acknowledged: list[object] = []

        async def claim(*_args, **_kwargs):
            stop.set()
            return event

        async def complete(*_args, **_kwargs):
            acknowledged.append(event.event_id)
            return "DELIVERED"

        class Receiver:
            async def send(self, notification: OutboxNotification) -> None:
                sent.append(notification)

        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        report = await dispatch_outbox_batch(
            _Database(),
            worker_id="worker-stop-after-claim",
            sink=Receiver(),
            quarantine=_Quarantine(),
            stop_event=stop,
        )
        assert report.claimed == 1
        assert report.stopped_by_shutdown
        assert sent == []
        assert acknowledged == []

    asyncio.run(scenario())


def test_dispatcher_without_sink_checks_database_then_waits_without_claiming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async def unexpected_claim(*_args, **_kwargs):
            raise AssertionError("standby dispatcher must never claim")

        monkeypatch.setattr(outbox, "claim_next_outbox_event", unexpected_claim)
        database = _Database()
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_outbox_dispatcher(
                database,
                stop,
                worker_id="worker-no-sink",
                quarantine=_Quarantine(),
                sink=None,
                poll_interval_seconds=0.05,
            )
        )
        await asyncio.sleep(0)
        assert database.checked
        assert not task.done()
        stop.set()
        await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())


def test_dispatcher_drains_inflight_send_then_closes_sink_on_graceful_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _event()
        stop = asyncio.Event()
        claims = 0
        completed: list[object] = []

        async def claim(*_args, **_kwargs):
            nonlocal claims
            claims += 1
            return event if claims == 1 else None

        async def complete(_session, *, event, delivered, **_kwargs):
            assert delivered is True
            completed.append(event.event_id)
            return "DELIVERED"

        class StoppingSink(_Receiver):
            closed = False

            async def send(self, notification: OutboxNotification) -> None:
                await super().send(notification)
                stop.set()

            async def aclose(self) -> None:
                self.closed = True

        sink = StoppingSink()
        database = _Database()
        monkeypatch.setattr(outbox, "claim_next_outbox_event", claim)
        monkeypatch.setattr(outbox, "complete_outbox_event", complete)
        await run_outbox_dispatcher(
            database,
            stop,
            worker_id="worker-lifecycle",
            quarantine=_Quarantine(),
            sink=sink,
            batch_size=10,
            poll_interval_seconds=0.05,
        )
        assert database.checked
        assert claims == 1
        assert completed == [event.event_id]
        assert sink.closed

    asyncio.run(scenario())


def test_dispatcher_bounds_async_sink_cleanup_during_shutdown() -> None:
    async def scenario() -> None:
        stop = asyncio.Event()
        stop.set()

        class SlowClosingSink:
            close_started = False

            async def send(self, _notification: OutboxNotification) -> None:
                raise AssertionError("shutdown must not send another event")

            async def aclose(self) -> None:
                self.close_started = True
                await asyncio.Event().wait()

        sink = SlowClosingSink()
        await asyncio.wait_for(
            run_outbox_dispatcher(
                _Database(),
                stop,
                worker_id="worker-sink-close-timeout",
                quarantine=_Quarantine(),
                sink=sink,
                sink_close_timeout_seconds=0.05,
            ),
            timeout=1,
        )
        assert sink.close_started

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("delivered", "error_code", "fencing_token"),
    [
        (False, None, 1),
        (False, "UNSAFE_ERROR_TEXT", 1),
        (True, "SINK_FAILURE", 1),
        (False, "SINK_FAILURE", 0),
    ],
)
def test_outbox_adapter_rejects_invalid_acknowledgement_before_database_call(
    delivered: bool,
    error_code: str | None,
    fencing_token: int,
) -> None:
    async def scenario() -> None:
        class Session:
            calls = 0

            async def execute(self, *_args, **_kwargs):
                self.calls += 1

            async def scalar(self, *_args, **_kwargs):
                self.calls += 1
                return "DELIVERED"

        session = Session()
        event = replace(_event(), fencing_token=fencing_token)
        with pytest.raises(ValueError):
            await complete_outbox_event(
                session,  # type: ignore[arg-type]
                event=event,
                worker_id="worker-adapter",
                delivered=delivered,
                error_code=error_code,  # type: ignore[arg-type]
            )
        assert session.calls == 0

    asyncio.run(scenario())
