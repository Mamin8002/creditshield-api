import json
import logging
from math import inf, nan

from creditshield.adapters.logging import JsonFormatter, log_event, safe_log_fields


def test_allowlist_drops_sensitive_or_unknown_fields() -> None:
    safe = safe_log_fields(
        {
            "request_id": "req-123",
            "status_code": 200,
            "features": {"age": 34},
            "message": "borrower question",
            "password": "never-log-me",
        }
    )
    assert safe == {"request_id": "req-123", "status_code": 200}
    assert "never-log-me" not in repr(safe)


def test_non_finite_numbers_do_not_produce_non_standard_json() -> None:
    safe = safe_log_fields({"duration_ms": nan, "status_code": 503, "request_id": "r1"})
    assert safe == {"duration_ms": "[non-finite]", "status_code": 503, "request_id": "r1"}
    assert safe_log_fields({"duration_ms": inf})["duration_ms"] == "[non-finite]"


def test_formatter_emits_json_without_exception_or_message_text() -> None:
    record = logging.LogRecord(
        "creditshield.test", logging.INFO, __file__, 1, "raw borrower text", (), None
    )
    record.event_name = "request_completed"
    record.event_fields = {"route": "/health/live", "message": "private text"}
    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)
    assert payload["event"] == "request_completed"
    assert payload["route"] == "/health/live"
    assert "raw borrower text" not in rendered
    assert "private text" not in rendered


def test_log_event_uses_allowlisted_fields(caplog) -> None:
    logger = logging.getLogger("creditshield.test.safe")
    with caplog.at_level(logging.INFO, logger=logger.name):
        log_event(logger, "test_event", request_id="r1", secret="not allowed")
    assert caplog.records[-1].event_fields == {"request_id": "r1"}
