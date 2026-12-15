from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest

from creditshield.worker.outbox import OutboxNotification, TransientOutboxFailure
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


async def _start_receiver(
    handler,
) -> tuple[asyncio.AbstractServer, str]:
    server = await asyncio.start_server(handler, host="127.0.0.1", port=0)
    address = server.sockets[0].getsockname()
    return server, f"http://127.0.0.1:{address[1]}/events"


async def _read_request(reader: asyncio.StreamReader) -> tuple[dict[str, str], dict[str, object]]:
    request_line = await reader.readline()
    assert request_line.startswith(b"POST /events HTTP/1.")
    headers: dict[str, str] = {}
    while line := await reader.readline():
        if line == b"\r\n":
            break
        name, value = line.decode("latin-1").split(":", 1)
        headers[name.lower()] = value.strip()
    body = await reader.readexactly(int(headers["content-length"]))
    payload = json.loads(body)
    assert isinstance(payload, dict)
    return headers, payload


async def _respond(
    writer: asyncio.StreamWriter,
    status_code: int,
    payload: dict[str, object],
) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    reason = "Created" if status_code == 201 else "OK" if status_code == 200 else "Error"
    writer.write(
        f"HTTP/1.1 {status_code} {reason}\r\n".encode("ascii")
        + b"Content-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n".encode("ascii")
        + b"Connection: close\r\n\r\n"
        + body
    )
    await writer.drain()
    writer.close()
    await writer.wait_closed()


def test_http_receiver_contract_is_allowlisted_and_idempotent() -> None:
    async def scenario() -> None:
        accepted: dict[str, dict[str, object]] = {}
        received: list[tuple[str, dict[str, object]]] = []

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            headers, payload = await _read_request(reader)
            event_id = str(payload["event_id"])
            idempotency_key = headers["idempotency-key"]
            received.append((idempotency_key, payload))
            previous = accepted.get(idempotency_key)
            if previous is None:
                accepted[idempotency_key] = payload
                status_code, status = 201, "accepted"
            elif previous == payload:
                status_code, status = 200, "duplicate"
            else:
                status_code, status = 409, "conflict"
            await _respond(
                writer,
                status_code,
                {"event_id": event_id, "status": status},
            )

        server, url = await _start_receiver(handle)
        event = _notification()
        expected_fields = {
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
        }
        try:
            async with server:
                sink = HttpOutboxSink(url)
                await sink.send(event)
                await sink.send(event)
        finally:
            server.close()
            await server.wait_closed()

        assert len(received) == 2
        assert len(accepted) == 1
        assert [item[0] for item in received] == [str(event.event_id)] * 2
        assert all(set(payload) == expected_fields for _, payload in received)
        assert received[0][1] == received[1][1]
        serialized = json.dumps(received[0][1]).lower()
        for forbidden in ("feature", "chat", "message", "token", "payload", "projection"):
            assert forbidden not in serialized

    asyncio.run(scenario())


def test_http_receiver_temporary_error_is_not_acknowledged_as_delivery() -> None:
    async def scenario() -> None:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await _read_request(reader)
            await _respond(writer, 503, {"error": "temporarily unavailable"})

        server, url = await _start_receiver(handle)
        try:
            async with server:
                with pytest.raises(TransientOutboxFailure):
                    await HttpOutboxSink(url).send(_notification())
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_http_receiver_must_confirm_the_same_event_id() -> None:
    async def scenario() -> None:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await _read_request(reader)
            await _respond(
                writer,
                201,
                {"event_id": str(uuid4()), "status": "accepted"},
            )

        server, url = await _start_receiver(handle)
        try:
            async with server:
                with pytest.raises(RuntimeError, match="does not match the event"):
                    await HttpOutboxSink(url).send(_notification())
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
