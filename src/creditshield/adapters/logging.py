"""Safe structured JSON logging with an explicit field allowlist."""

import json
import logging
from datetime import UTC, datetime
from math import isfinite
from typing import Any

SAFE_LOG_FIELDS = frozenset(
    {
        "request_id",
        "method",
        "route",
        "status_code",
        "duration_ms",
        "service_name",
        "environment",
        "dependency",
        "error_code",
        "worker_mode",
        "work_consumption_enabled",
        "signal",
    }
)


def _safe_value(value: Any) -> str | int | float | bool | None:
    if isinstance(value, float) and not isfinite(value):
        return "[non-finite]"
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, str):
            return value[:160]
        return value
    return "[omitted]"


def safe_log_fields(fields: dict[str, Any]) -> dict[str, str | int | float | bool | None]:
    """Drop all fields that are not explicitly approved for ordinary telemetry."""

    return {key: _safe_value(value) for key, value in fields.items() if key in SAFE_LOG_FIELDS}


class JsonFormatter(logging.Formatter):
    """Format events as JSON without serializing arbitrary log messages or exceptions."""

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "event_name", "application_event")
        fields = getattr(record, "event_fields", {})
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": str(event)[:80],
        }
        if isinstance(fields, dict):
            payload.update(safe_log_fields(fields))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(level: str) -> None:
    """Configure stdout JSON logs for the current process."""

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Emit one allowlisted structured event; unknown fields are discarded."""

    logger.info(event, extra={"event_name": event, "event_fields": safe_log_fields(fields)})
