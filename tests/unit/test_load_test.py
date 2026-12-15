from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "load_test.py"
sys.path.insert(0, str(MODULE_PATH.parent))
import load_test  # noqa: E402


def profile(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "schema": "creditshield-load-profile-v1",
        "data_classification": "SYNTHETIC",
        "monthly_volume": 100_000,
        "peak_rps": 4,
        "duration_seconds": 1,
        "concurrency": 2,
        "timeout_seconds": 1,
        "seed": 42,
        "workload_kind": "FACTS_ONLY",
        "messages_per_decision": 1,
        "context_length_tokens": 0,
        "retry_rate": 0,
        "concurrent_dialogues": 0,
        "allowed_error_fraction": 0,
        "minimum_completed_requests": 2,
        "request_mix": [
            {
                "name": "complete",
                "weight": 1,
                "request": {
                    "method": "POST",
                    "path": "/v1/jobs/{request_id}",
                    "headers": {"Authorization": {"env": "LOAD_TEST_TOKEN"}},
                    "body": {"correlation_id": "{correlation_id}", "synthetic": True},
                },
            }
        ],
        "status_classification": {
            "accepted": [201],
            "completed": [200],
            "rejected": [400],
            "expired": [410],
            "queued": [202],
        },
        "queue_delay_json_pointer": "/queue_delay_ms",
        "queue_delay_unit": "milliseconds",
        "fallback_template_json_pointer": "/fallback_template",
        "status_json_pointer": "/status",
        "status_values": {
            "accepted": ["ACCEPTED"],
            "completed": ["COMPLETED"],
            "rejected": ["REJECTED"],
            "expired": ["EXPIRED"],
            "queued": ["QUEUED"],
        },
    }
    value.update(overrides)
    return value


class FakeTransport:
    def __init__(self, responses: list[object] | None = None) -> None:
        self.default_response = load_test.HttpResponse(
            200, b'{"queue_delay_ms": 3, "fallback_template": true}'
        )
        self.responses = list(responses or [])
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def send(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> load_test.HttpResponse:
        self.calls.append((method, url, headers, body))
        response = self.responses.pop(0) if self.responses else self.default_response
        if isinstance(response, Exception):
            raise response
        return response


def test_profile_requires_all_acceptance_thresholds_and_mix() -> None:
    invalid = profile()
    del invalid["minimum_completed_requests"]
    with pytest.raises(load_test.LoadProfileError, match="minimum_completed_requests"):
        load_test.validate_profile(invalid)
    invalid = profile(peak_rps=100, duration_seconds=10)
    assert load_test.validate_profile(invalid)["peak_rps"] == 100


def test_monthly_volume_does_not_infer_peak_or_duration() -> None:
    invalid = profile()
    del invalid["peak_rps"]
    with pytest.raises(load_test.LoadProfileError, match="peak_rps"):
        load_test.validate_profile(invalid)


def test_target_is_loopback_by_default_and_private_requires_explicit_gate() -> None:
    assert load_test.validate_target("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    with pytest.raises(load_test.LoadProfileError, match="private IP"):
        load_test.validate_target("http://10.20.30.40:8000")
    assert load_test.validate_target("http://10.20.30.40:8000", True)
    with pytest.raises(load_test.LoadProfileError):
        load_test.validate_target("https://example.com")


def test_load_evidence_requires_a_clean_worktree() -> None:
    with pytest.raises(load_test.LoadProfileError, match="clean Git worktree"):
        load_test.run_profile(
            profile(),
            "http://localhost",
            profile_sha256="7" * 64,
            git_sha="8" * 40,
            transport=FakeTransport(),
            git_worktree_clean=False,
        )


def test_http_transport_disables_redirects_and_profile_rejects_unmarked_payloads() -> None:
    handler = load_test._NoRedirectHandler()
    request = urllib.request.Request("http://127.0.0.1")
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://example.com") is None
    invalid = profile()
    invalid["request_mix"] = [
        {
            "name": "unmarked",
            "weight": 1,
            "request": {"method": "POST", "path": "/v1", "body": {"name": "someone"}},
        }
    ]
    with pytest.raises(load_test.LoadProfileError, match="synthetic=true"):
        load_test.validate_profile(invalid)
    invalid = profile()
    invalid["request_mix"] = [
        {
            "name": "nan",
            "weight": 1,
            "request": {
                "method": "POST",
                "path": "/v1",
                "body": {"synthetic": True, "value": float("nan")},
            },
        }
    ]
    with pytest.raises(load_test.LoadProfileError, match="NaN or infinity"):
        load_test.validate_profile(invalid)


def test_run_uses_deterministic_correlation_ids_and_does_not_report_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "never-report-this-token")
    fake = FakeTransport()
    document = profile()
    raw = json.dumps(document, sort_keys=True).encode()
    report = load_test.run_profile(
        document,
        "http://localhost:8000",
        profile_sha256=hashlib.sha256(raw).hexdigest(),
        git_sha="a" * 40,
        transport=fake,
    )
    assert report["result"] == "PASS"
    assert report["status_counts"]["completed"] == 4
    assert report["queue_delay_ms"]["p50"] == 3
    assert report["fallback_template_count"] == 4
    assert report["qwen_chat_quality_evidence"] is False
    assert len({call[2]["Idempotency-Key"] for call in fake.calls}) == 4
    assert all(call[2]["Idempotency-Key"] == call[2]["X-Correlation-ID"] for call in fake.calls)
    assert json.loads(fake.calls[0][3])["correlation_id"] == fake.calls[0][2]["Idempotency-Key"]
    assert "never-report-this-token" not in json.dumps(report)
    assert len(report["load_tool_sha256"]) == 64
    assert report["capacity_evidence"] is False
    assert "Not target capacity evidence" in report["limitations"]


def test_error_and_completion_budgets_fail_independently_of_latency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    document = profile(minimum_completed_requests=5, allowed_error_fraction=0.25)
    fake = FakeTransport(
        [
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(503, b"{}"),
            load_test.HttpResponse(200, b"{}"),
        ]
    )
    report = load_test.run_profile(
        document,
        "http://127.0.0.1:8000",
        profile_sha256="b" * 64,
        git_sha="c" * 40,
        transport=fake,
    )
    assert report["latency_ms"]["p95"] is not None
    assert report["error_count"] == 1
    assert report["status_counts"]["completed"] == 3
    assert report["result"] == "FAIL"


def test_timeout_is_counted_as_error_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport([TimeoutError("synthetic timeout")])
    report = load_test.run_profile(
        profile(peak_rps=1, minimum_completed_requests=1),
        "http://localhost",
        profile_sha256="d" * 64,
        git_sha="e" * 40,
        transport=fake,
    )
    assert report["error_count"] == 1
    assert report["timeout_count"] == 1
    assert report["result"] == "FAIL"


def test_error_budget_fails_even_when_completion_minimum_is_met(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport(
        [
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(503, b"{}"),
        ]
    )
    report = load_test.run_profile(
        profile(minimum_completed_requests=3, allowed_error_fraction=0.2),
        "http://localhost",
        profile_sha256="1" * 64,
        git_sha="2" * 40,
        transport=fake,
    )
    assert report["status_counts"]["completed"] == 3
    assert report["error_fraction"] == 0.25
    assert report["result"] == "FAIL"


def test_status_codes_must_have_one_explicit_classification() -> None:
    invalid = profile()
    invalid["status_classification"] = {
        "accepted": [202],
        "completed": [202],
        "rejected": [],
        "expired": [],
        "queued": [],
    }
    with pytest.raises(load_test.LoadProfileError, match="only one classification"):
        load_test.validate_profile(invalid)


def test_response_status_distinguishes_accepted_and_queued_for_same_http_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport(
        [
            load_test.HttpResponse(202, b'{"status":"ACCEPTED"}'),
            load_test.HttpResponse(202, b'{"status":"QUEUED"}'),
        ]
    )
    report = load_test.run_profile(
        profile(peak_rps=2, duration_seconds=1, minimum_completed_requests=1),
        "http://localhost",
        profile_sha256="f" * 64,
        git_sha="a" * 40,
        transport=fake,
    )
    assert report["status_counts"]["accepted"] == 1
    assert report["status_counts"]["queued"] == 1


def test_retries_reuse_the_original_deterministic_idempotency_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport()
    report = load_test.run_profile(
        profile(retry_rate=1, minimum_completed_requests=4),
        "http://localhost",
        profile_sha256="5" * 64,
        git_sha="6" * 40,
        transport=fake,
    )
    keys = [call[2]["Idempotency-Key"] for call in fake.calls]
    assert len(set(keys)) == 1
    assert report["retry_count"] == 3
    assert report["observed_retry_rate"] == 0.75


def test_http_error_cannot_be_overridden_by_success_body_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport([load_test.HttpResponse(503, b'{"status":"COMPLETED"}')])
    report = load_test.run_profile(
        profile(peak_rps=1, minimum_completed_requests=1),
        "http://localhost",
        profile_sha256="3" * 64,
        git_sha="4" * 40,
        transport=fake,
    )
    assert report["error_count"] == 1
    assert report["status_counts"]["completed"] == 0
