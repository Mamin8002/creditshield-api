"""Bounded HTTP receiver for explicitly configured local outbox testing.

Only loopback receivers are accepted. HTTPS uses the platform trust store with
certificate and hostname verification. The client does not use proxies or follow
redirects, so metadata cannot be forwarded to an unintended endpoint.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import ssl
from contextlib import suppress
from ipaddress import ip_address
from urllib.parse import quote, urlsplit
from uuid import UUID

from creditshield.worker.outbox import OutboxNotification, TransientOutboxFailure

_MAX_REQUEST_BYTES = 4096
_MAX_RESPONSE_BYTES = 1024
_MAX_RESPONSE_HEADERS_BYTES = 8192
_TRANSIENT_HTTP_STATUS = frozenset({408, 425, 429})


def _is_safe_loopback_url(url: str) -> bool:
    if not url or url != url.strip() or len(url) > 2048:
        return False
    if any(ord(character) < 0x21 or ord(character) == 0x7F for character in url):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme not in {"http", "https"}
        or host is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        return False
    try:
        return host.lower() == "localhost" or ip_address(host).is_loopback
    except ValueError:
        return False


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("receiver acknowledgement contains duplicate keys")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value {value} is forbidden")


def _notification_payload(event: OutboxNotification) -> dict[str, object]:
    """Serialize precisely the public allowlist; never forward stored outbox payloads."""

    if not isinstance(event, OutboxNotification):
        raise TypeError("outbox notification type is invalid")
    if event.event_type not in {"explanation.ready", "review.created"}:
        raise ValueError("outbox notification type is unsupported")
    if not isinstance(event.event_id, UUID):
        raise ValueError("outbox event ID is invalid")
    if event.occurred_at.tzinfo is None:
        raise ValueError("outbox event timestamp must include a timezone")
    organization_ref = hashlib.sha256(
        b"creditshield.organization-ref.v1\x00" + event.organization_id.bytes
    ).hexdigest()
    if event.event_type == "explanation.ready":
        if (
            event.schema_version != "creditshield.explanation-ready.v1"
            or event.outcome != "READY"
            or event.result_version is None
            or type(event.result_version) is not int
            or event.result_version < 1
            or event.review_id is not None
        ):
            raise ValueError("explanation-ready notification is inconsistent")
        return {
            "schema_version": event.schema_version,
            "event_id": str(event.event_id),
            "event_type": event.event_type,
            "organization_ref": organization_ref,
            "decision_id": str(event.decision_id),
            "revision_id": str(event.revision_id),
            "result_version": event.result_version,
            "occurred_at": event.occurred_at.isoformat(),
        }
    if (
        event.schema_version != "creditshield.review-created.v1"
        or event.outcome != "CREATED"
        or event.review_id is None
        or event.event_version != 1
        or event.result_version is not None
    ):
        raise ValueError("review-created notification is inconsistent")
    return {
        "schema_version": event.schema_version,
        "event_id": str(event.event_id),
        "event_type": event.event_type,
        "organization_ref": organization_ref,
        "decision_id": str(event.decision_id),
        "revision_id": str(event.revision_id),
        "review_id": str(event.review_id),
        "state": "CREATED",
        "occurred_at": event.occurred_at.isoformat(),
    }


class HttpOutboxSink:
    """Send allowlisted event metadata to an explicit local/test HTTP receiver.

    The receiver must respond with HTTP 200 or 201 and a JSON object containing
    exactly ``event_id`` and ``status``. The status is ``accepted`` for a first
    receipt or ``duplicate`` for an idempotent replay of the same event.
    """

    def __init__(self, url: str, *, timeout_seconds: float = 5.0) -> None:
        if not _is_safe_loopback_url(url):
            raise ValueError("outbox receiver must be an explicit loopback HTTP(S) URL")
        if not 0.1 <= timeout_seconds <= 10.0:
            raise ValueError("outbox receiver timeout must be between 0.1 and 10 seconds")
        parsed = urlsplit(url)
        host = parsed.hostname
        if host is None:  # Kept as a local invariant after URL validation.
            raise ValueError("outbox receiver host is missing")
        self._scheme = parsed.scheme
        self._host = host
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._target = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
        self._timeout_seconds = timeout_seconds

    async def send(self, event: OutboxNotification) -> None:
        payload = _notification_payload(event)
        body = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        if len(body) > _MAX_REQUEST_BYTES:
            raise ValueError("outbox notification exceeds the receiver request limit")
        try:
            async with asyncio.timeout(self._timeout_seconds):
                await self._post(body, str(event.event_id))
        except TimeoutError:
            raise TimeoutError("outbox receiver timed out") from None

    async def _post(self, body: bytes, event_id: str) -> None:
        tls_context = ssl.create_default_context() if self._scheme == "https" else None
        try:
            reader, writer = await asyncio.open_connection(
                self._host,
                self._port,
                ssl=tls_context,
                server_hostname=self._host if tls_context is not None else None,
                limit=_MAX_RESPONSE_HEADERS_BYTES,
            )
        except (OSError, ssl.SSLError):
            raise TransientOutboxFailure("outbox receiver is unavailable") from None

        try:
            host_header = f"[{self._host}]" if ":" in self._host else self._host
            default_port = 443 if self._scheme == "https" else 80
            if self._port != default_port:
                host_header = f"{host_header}:{self._port}"
            request = (
                f"POST {self._target} HTTP/1.1\r\n"
                f"Host: {host_header}\r\n"
                "Accept: application/json\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Idempotency-Key: {event_id}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(request + body)
            await writer.drain()
            status_code, headers = await self._read_response_headers(reader)
            if status_code in _TRANSIENT_HTTP_STATUS or status_code >= 500:
                raise TransientOutboxFailure("outbox receiver returned a temporary error")
            if status_code not in {200, 201}:
                raise RuntimeError("outbox receiver did not confirm the notification")
            if (
                headers.get("content-type", "").split(";", 1)[0].strip().lower()
                != "application/json"
            ):
                raise RuntimeError("outbox receiver acknowledgement content type is invalid")
            if (
                "transfer-encoding" in headers
                or headers.get("content-encoding", "identity") != "identity"
            ):
                raise RuntimeError("outbox receiver acknowledgement encoding is unsupported")
            content_length = headers.get("content-length")
            if (
                content_length is None
                or not content_length.isascii()
                or not content_length.isdigit()
            ):
                raise RuntimeError("outbox receiver acknowledgement length is invalid")
            response_length = int(content_length)
            if response_length > _MAX_RESPONSE_BYTES:
                raise RuntimeError("outbox receiver acknowledgement is too large")
            response_body = await reader.readexactly(response_length)
            self._validate_acknowledgement(response_body, event_id)
        except asyncio.IncompleteReadError:
            raise RuntimeError("outbox receiver acknowledgement is incomplete") from None
        except (ConnectionError, OSError, ssl.SSLError):
            raise TransientOutboxFailure("outbox receiver connection failed") from None
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    @staticmethod
    async def _read_response_headers(
        reader: asyncio.StreamReader,
    ) -> tuple[int, dict[str, str]]:
        status_line = await reader.readline()
        if len(status_line) > 1024 or not status_line.endswith(b"\r\n"):
            raise RuntimeError("outbox receiver status line is invalid")
        status_parts = status_line[:-2].split(b" ", 2)
        if (
            len(status_parts) < 2
            or status_parts[0] not in {b"HTTP/1.0", b"HTTP/1.1"}
            or len(status_parts[1]) != 3
            or not status_parts[1].isdigit()
        ):
            raise RuntimeError("outbox receiver status line is invalid")
        status_code = int(status_parts[1])
        headers: dict[str, str] = {}
        total_bytes = len(status_line)
        while True:
            line = await reader.readline()
            total_bytes += len(line)
            if total_bytes > _MAX_RESPONSE_HEADERS_BYTES or not line.endswith(b"\r\n"):
                raise RuntimeError("outbox receiver headers are invalid or too large")
            if line == b"\r\n":
                break
            name, separator, value = line[:-2].partition(b":")
            if not separator or not name:
                raise RuntimeError("outbox receiver header is malformed")
            try:
                header_name = name.decode("ascii").lower()
                header_value = value.decode("latin-1").strip()
            except UnicodeDecodeError:
                raise RuntimeError("outbox receiver header is malformed") from None
            if header_name in headers:
                raise RuntimeError("outbox receiver returned duplicate headers")
            headers[header_name] = header_value
        return status_code, headers

    @staticmethod
    def _validate_acknowledgement(response_body: bytes, event_id: str) -> None:
        try:
            acknowledgement = json.loads(
                response_body.decode("utf-8"),
                object_pairs_hook=_reject_duplicate_json_keys,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, ValueError):
            raise RuntimeError("outbox receiver acknowledgement is invalid") from None
        if (
            not isinstance(acknowledgement, dict)
            or set(acknowledgement) != {"event_id", "status"}
            or acknowledgement.get("event_id") != event_id
            or acknowledgement.get("status") not in {"accepted", "duplicate"}
        ):
            raise RuntimeError("outbox receiver acknowledgement does not match the event")
