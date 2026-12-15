from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from creditshield.worker.outbox import OutboxNotification
from creditshield.worker.outbox_sink import _notification_payload

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize(
    (
        "event_type",
        "schema_version",
        "result_version",
        "review_id",
        "event_version",
        "outcome",
        "schema_file",
    ),
    [
        (
            "explanation.ready",
            "creditshield.explanation-ready.v1",
            4,
            None,
            4,
            "READY",
            "explanation-ready.v1.schema.json",
        ),
        (
            "review.created",
            "creditshield.review-created.v1",
            None,
            uuid4(),
            1,
            "CREATED",
            "review-created.v1.schema.json",
        ),
    ],
)
def test_outbox_notification_matches_its_published_event_schema(
    event_type: str,
    schema_version: str,
    result_version: int | None,
    review_id,
    event_version: int,
    outcome: str,
    schema_file: str,
) -> None:
    event = OutboxNotification(
        event_type=event_type,
        event_id=uuid4(),
        schema_version=schema_version,
        organization_id=uuid4(),
        decision_id=uuid4(),
        revision_id=uuid4(),
        result_version=result_version,
        review_id=review_id,
        event_version=event_version,
        outcome=outcome,
        occurred_at=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
    )
    schema = json.loads((ROOT / "contracts/events" / schema_file).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(
        _notification_payload(event)
    )


def test_outbox_notification_rejects_mismatched_event_metadata() -> None:
    event = OutboxNotification(
        event_type="explanation.ready",
        event_id=uuid4(),
        schema_version="creditshield.explanation-ready.v1",
        organization_id=uuid4(),
        decision_id=uuid4(),
        revision_id=uuid4(),
        result_version=None,
        review_id=None,
        event_version=1,
        outcome="READY",
    )
    with pytest.raises(ValueError, match="inconsistent"):
        _notification_payload(event)
