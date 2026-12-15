from __future__ import annotations

import asyncio

import pytest

from creditshield.adapters.config import Settings
from creditshield.adapters.ops.recovery import RestoreQuarantine
from creditshield.worker import main
from creditshield.worker.outbox_sink import HttpOutboxSink


@pytest.mark.parametrize("receiver_url", [None, "http://127.0.0.1:8123/events"])
def test_worker_entrypoint_wires_outbox_dispatcher_to_shared_shutdown_and_quarantine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    receiver_url: str | None,
) -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        recovery_marker_path=tmp_path / "recovery" / "quarantine.json",
        recovery_journal_path=tmp_path / "recovery" / "journal.jsonl",
        outbox_receiver_url=receiver_url,
    )

    class Database:
        closed = False

        async def close(self) -> None:
            self.closed = True

    database = Database()
    calls: dict[str, object] = {}

    async def run_worker(_database, stop_event, **kwargs) -> None:
        calls["worker_stop_event"] = stop_event
        calls["worker_kwargs"] = kwargs

    async def run_maintenance(_database, stop_event) -> None:
        calls["maintenance_stop_event"] = stop_event

    async def run_dispatcher(_database, stop_event, **kwargs) -> None:
        calls["dispatcher_stop_event"] = stop_event
        calls["dispatcher_kwargs"] = kwargs

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "configure_logging", lambda _level: None)
    monkeypatch.setattr(
        main.SQLAlchemyDatabase,
        "from_settings",
        lambda *_args, **_kwargs: database,
    )
    monkeypatch.setattr(main, "CoreJobExecutor", lambda: object())
    monkeypatch.setattr(main, "run_worker", run_worker)
    monkeypatch.setattr(main, "run_worker_maintenance", run_maintenance)
    monkeypatch.setattr(main, "run_outbox_dispatcher", run_dispatcher)

    asyncio.run(main._run(check_only=False))

    stop_event = calls["worker_stop_event"]
    assert calls["maintenance_stop_event"] is stop_event
    assert calls["dispatcher_stop_event"] is stop_event
    dispatcher_kwargs = calls["dispatcher_kwargs"]
    assert isinstance(dispatcher_kwargs, dict)
    assert dispatcher_kwargs["worker_id"] == "creditshield-outbox-worker"
    assert isinstance(dispatcher_kwargs["quarantine"], RestoreQuarantine)
    quarantine = dispatcher_kwargs["quarantine"]
    assert quarantine.marker_path == settings.recovery_marker_path
    assert quarantine.journal.path == settings.recovery_journal_path
    if receiver_url is None:
        assert dispatcher_kwargs["sink"] is None
    else:
        sink = dispatcher_kwargs["sink"]
        assert isinstance(sink, HttpOutboxSink)
    assert database.closed
