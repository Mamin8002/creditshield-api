from __future__ import annotations

import asyncio
import json
import ssl
from uuid import uuid4

import pytest

from creditshield.worker.outbox import OutboxNotification
from creditshield.worker.outbox_sink import HttpOutboxSink


def _notification() -> OutboxNotification:
    return OutboxNotification(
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
    )


class _Reader:
    def __init__(self, event_id: str) -> None:
        self._lines = [
            b"HTTP/1.1 201 Created\r\n",
            b"Content-Type: application/json\r\n",
            b"Content-Length: "
            + str(len(json.dumps({"event_id": event_id, "status": "accepted"}))).encode()
            + b"\r\n",
            b"\r\n",
        ]
        self._body = json.dumps({"event_id": event_id, "status": "accepted"}).encode()

    async def readline(self) -> bytes:
        return self._lines.pop(0)

    async def readexactly(self, size: int) -> bytes:
        assert size == len(self._body)
        return self._body


class _Writer:
    def __init__(self) -> None:
        self.request = b""
        self.closed = False

    def write(self, data: bytes) -> None:
        self.request += data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


def test_https_sink_enables_certificate_and_hostname_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        event = _notification()
        writer = _Writer()
        connection: dict[str, object] = {}

        async def open_connection(host, port, **kwargs):
            connection.update(host=host, port=port, **kwargs)
            return _Reader(str(event.event_id)), writer

        monkeypatch.setattr(asyncio, "open_connection", open_connection)
        sink = HttpOutboxSink("https://localhost:9443/events", timeout_seconds=1)
        await sink.send(event)

        tls_context = connection["ssl"]
        assert isinstance(tls_context, ssl.SSLContext)
        assert tls_context.verify_mode == ssl.CERT_REQUIRED
        assert tls_context.check_hostname
        assert connection["server_hostname"] == "localhost"
        assert connection["host"] == "localhost"
        assert connection["port"] == 9443
        assert f"Idempotency-Key: {event.event_id}".encode() in writer.request
        assert writer.closed

    asyncio.run(scenario())


def test_sink_timeout_closes_the_inflight_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        writer = _Writer()

        class SlowReader:
            async def readline(self) -> bytes:
                await asyncio.Event().wait()
                return b""

        async def open_connection(*_args, **_kwargs):
            return SlowReader(), writer

        monkeypatch.setattr(asyncio, "open_connection", open_connection)
        with pytest.raises(TimeoutError, match="outbox receiver timed out"):
            await HttpOutboxSink("http://127.0.0.1:8089/events", timeout_seconds=0.1).send(
                _notification()
            )
        assert writer.closed

    asyncio.run(scenario())
