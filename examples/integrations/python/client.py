"""Small standard-library client for the synthetic CreditShield v1 workflow."""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPResponse, HTTPSConnection
from typing import Any
from urllib.parse import urlsplit

SYNTHETIC_FEATURES: dict[str, int | float] = {
    "RevolvingUtilizationOfUnsecuredLines": 0.94,
    "age": 34,
    "NumberOfTime30-59DaysPastDueNotWorse": 3,
    "DebtRatio": 0.72,
    "MonthlyIncome": 85000,
    "NumberOfOpenCreditLinesAndLoans": 7,
    "NumberOfTimes90DaysLate": 1,
    "NumberRealEstateLoansOrLines": 1,
    "NumberOfTime60-89DaysPastDueNotWorse": 2,
    "NumberOfDependents": 2,
}
SYNTHETIC_DATA_HASH = "b27f2aa44f77421d8152d35493d4f906f7da90704beb1b00cfc0ea737b12b383"


@dataclass(frozen=True, slots=True)
class ApiResult:
    """HTTP outcome; non-2xx responses are returned as typed results too."""

    status: int
    body: Any
    request_id: str | None


class CreditShieldClient:
    def __init__(
        self,
        base_url: str,
        service_token: str,
        *,
        connect_timeout: float = 3.0,
        read_timeout: float = 10.0,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url must be an HTTP(S) origin with an optional path prefix")
        if not service_token or connect_timeout <= 0 or read_timeout <= 0:
            raise ValueError("service_token and positive connect/read timeouts are required")
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = parsed.port
        self._prefix = parsed.path.rstrip("/")
        self._token = service_token
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        context_id: str | None = None,
    ) -> ApiResult:
        if not path.startswith("/") or ".." in path.split("/"):
            raise ValueError("API path must be an absolute path without traversal")
        connection_type = HTTPSConnection if self._scheme == "https" else HTTPConnection
        connection = connection_type(self._host, self._port, timeout=self._connect_timeout)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        payload: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        if context_id is not None:
            headers["Decision-Context-Id"] = context_id
        target = f"{self._prefix}{path}"
        try:
            connection.connect()
            if connection.sock is not None:
                connection.sock.settimeout(self._read_timeout)
            connection.request(method, target, body=payload, headers=headers)
            response: HTTPResponse = connection.getresponse()
            raw = response.read()
            parsed_body: Any = json.loads(raw) if raw else None
            return ApiResult(
                status=response.status,
                body=parsed_body,
                request_id=response.getheader("X-Request-ID"),
            )
        finally:
            connection.close()

    def register_synthetic_declined_context(
        self, *, subject_ref: str, subject_binding_ref: str, idempotency_key: str
    ) -> ApiResult:
        payload = {
            "schema_version": "decision-context.v1",
            "data_hash": SYNTHETIC_DATA_HASH,
            "subject_ref": subject_ref,
            "subject_binding_ref": subject_binding_ref,
            "product_code": "SYNTHETIC_CASH_LOAN",
            "profile_version": "synthetic-demo-v1",
            "target_operation": "REGISTER_DECISION",
            "trusted_metadata": {
                "decision_outcome": "DECLINED",
                "external_decision_id": "synthetic-bank-decision-001",
                "decision_at": "2026-01-15T10:00:00Z",
                "source_system": "synthetic-bank-core",
                "official_reason_refs": [],
                "additional_amounts": [],
            },
        }
        return self.request(
            "POST", "/v1/decision-contexts", body=payload, idempotency_key=idempotency_key
        )

    def create_synthetic_decision(self, *, context_id: str, idempotency_key: str) -> ApiResult:
        return self.request(
            "POST",
            "/v1/decisions",
            body=SYNTHETIC_FEATURES,
            idempotency_key=idempotency_key,
            context_id=context_id,
        )

    def enqueue_explanation(self, *, decision_id: str, idempotency_key: str) -> ApiResult:
        return self.request(
            "POST",
            f"/v1/decisions/{decision_id}/explanations",
            idempotency_key=idempotency_key,
        )


def run_demo() -> int:
    base_url = os.environ.get("CREDITSHIELD_BASE_URL", "http://127.0.0.1:8000")
    token = os.environ.get("CREDITSHIELD_SERVICE_TOKEN", "")
    if not token:
        raise SystemExit("Set CREDITSHIELD_SERVICE_TOKEN to a disposable local test credential.")
    client = CreditShieldClient(base_url, token)
    subject_ref = os.environ.get("CREDITSHIELD_SUBJECT_REF", "synthetic-subject-001")
    binding_ref = os.environ.get(
        "CREDITSHIELD_SUBJECT_BINDING_REF", "synthetic-subject-binding-001"
    )
    context = client.register_synthetic_declined_context(
        subject_ref=subject_ref,
        subject_binding_ref=binding_ref,
        idempotency_key=f"synthetic-context-{uuid.uuid4()}",
    )
    if context.status != 201 or not isinstance(context.body, dict):
        print(f"Context registration returned HTTP {context.status}.", file=sys.stderr)
        return 1
    context_id = context.body.get("id")
    if not isinstance(context_id, str):
        print("Context response did not contain an ID.", file=sys.stderr)
        return 1
    decision = client.create_synthetic_decision(
        context_id=context_id, idempotency_key=f"synthetic-decision-{uuid.uuid4()}"
    )
    if decision.status != 201 or not isinstance(decision.body, dict):
        print(f"Decision registration returned HTTP {decision.status}.", file=sys.stderr)
        return 1
    decision_id = decision.body.get("id")
    if not isinstance(decision_id, str):
        print("Decision response did not contain an ID.", file=sys.stderr)
        return 1
    queued = client.enqueue_explanation(
        decision_id=decision_id, idempotency_key=f"synthetic-explanation-{uuid.uuid4()}"
    )
    print(f"Context HTTP {context.status}; decision HTTP {decision.status}.")
    print(f"Explanation enqueue HTTP {queued.status}: {queued.body}")
    print("HTTP acceptance does not mean a model ran; the local worker is in standby.")
    return 0 if queued.status == 202 else 1


if __name__ == "__main__":
    raise SystemExit(run_demo())
