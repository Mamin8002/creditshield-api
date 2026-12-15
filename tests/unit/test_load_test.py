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
        "schema": "creditshield-load-profile-v2",
        "profile_id": "unit-synthetic-load-v2",
        "target": {
            "base_url": "http://localhost:8000",
            "environment": "LOOPBACK_SYNTHETIC",
            "approval_reference": None,
        },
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


class FakeClock:
    def __init__(self) -> None:
        self.value = 100.0

    def __call__(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


def test_profile_requires_all_acceptance_thresholds_and_mix() -> None:
    invalid = profile()
    del invalid["minimum_completed_requests"]
    with pytest.raises(load_test.LoadProfileError, match="minimum_completed_requests"):
        load_test.validate_profile(invalid)
    invalid = profile(peak_rps=100, duration_seconds=10)
    assert load_test.validate_profile(invalid)["peak_rps"] == 100


def test_profile_rejects_malformed_enum_values_as_profile_errors() -> None:
    for key, value in (
        ("workload_kind", []),
        ("queue_delay_unit", []),
        (
            "target",
            {
                "base_url": "http://localhost:8000",
                "environment": [],
                "approval_reference": None,
            },
        ),
    ):
        invalid = profile(**{key: value})
        with pytest.raises(load_test.LoadProfileError):
            load_test.validate_profile(invalid)


def test_monthly_volume_does_not_infer_peak_or_duration() -> None:
    invalid = profile()
    del invalid["peak_rps"]
    with pytest.raises(load_test.LoadProfileError, match="peak_rps"):
        load_test.validate_profile(invalid)


def test_target_is_loopback_by_default_and_private_requires_explicit_gate() -> None:
    assert load_test.validate_target("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    with pytest.raises(load_test.LoadProfileError, match="private IP"):
        load_test.validate_target("http://10.20.30.40:8000")
    with pytest.raises(load_test.LoadProfileError, match="approval_reference"):
        load_test.validate_target("http://10.20.30.40:8000", True)
    assert load_test.validate_target(
        "http://10.20.30.40:8000",
        True,
        approved_private_test_target=True,
        approval_reference="OPS-LOAD-42",
    )
    with pytest.raises(load_test.LoadProfileError):
        load_test.validate_target("https://example.com")
    with pytest.raises(load_test.LoadProfileError, match="private IP"):
        load_test.validate_target(
            "http://192.0.2.10:8000",
            True,
            approved_private_test_target=True,
            approval_reference="OPS-LOAD-42",
        )
    with pytest.raises(load_test.LoadProfileError, match="plain http"):
        load_test.validate_target("http://127.0.0.1:8000/admin")


def test_profile_freezes_target_and_rejects_unapproved_private_targets() -> None:
    private = profile(
        target={
            "base_url": "http://10.20.30.40:8000",
            "environment": "APPROVED_PRIVATE_SYNTHETIC",
            "approval_reference": "OPS-LOAD-42",
        }
    )
    assert load_test.validate_profile(private)["target"] == private["target"]
    with pytest.raises(load_test.LoadProfileError, match="exactly match"):
        load_test.run_profile(
            private,
            "http://10.20.30.41:8000",
            profile_sha256="7" * 64,
            git_sha="8" * 40,
            transport=FakeTransport(),
            allow_private_test_target=True,
        )
    with pytest.raises(load_test.LoadProfileError, match="private IP"):
        load_test.run_profile(
            private,
            "http://10.20.30.40:8000",
            profile_sha256="7" * 64,
            git_sha="8" * 40,
            transport=FakeTransport(),
        )


def test_profile_rejects_legacy_schema_unknown_fields_and_external_paths() -> None:
    invalid = profile(schema="creditshield-load-profile-v1")
    with pytest.raises(load_test.LoadProfileError, match="schema"):
        load_test.validate_profile(invalid)
    invalid = profile(unreviewed_override=True)
    with pytest.raises(load_test.LoadProfileError, match="unknown"):
        load_test.validate_profile(invalid)
    invalid = profile()
    invalid["request_mix"] = [
        {"name": "external", "weight": 1, "request": {"method": "GET", "path": "//example.org"}}
    ]
    with pytest.raises(load_test.LoadProfileError, match="local"):
        load_test.validate_profile(invalid)
    for path in ("/v1/jobs\\\\external", "/v1/jobs#fragment", "/v1/jobs\r\nHost: elsewhere"):
        invalid = profile()
        invalid["request_mix"][0]["request"]["path"] = path
        with pytest.raises(load_test.LoadProfileError, match="local"):
            load_test.validate_profile(invalid)


def test_load_evidence_requires_a_clean_worktree() -> None:
    with pytest.raises(load_test.LoadProfileError, match="clean Git worktree"):
        load_test.run_profile(
            profile(),
            "http://localhost:8000",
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
    assert report["ingress_status_counts"]["completed"] == 4
    assert report["queue_delay_ms"]["p50"] == 3
    assert report["queue_delay_ms"]["sample_count"] == 4
    assert report["request_latency_ms"]["sample_count"] == 4
    assert report["ingress_to_result_ms"]["sample_count"] == 4
    assert report["fallback_template_count"] == 4
    assert report["qwen_chat_quality_evidence"] is False
    assert report["qwen_chat_quality_status"] == "NOT_APPLICABLE"
    assert report["profile_frozen"] is True
    assert len({call[2]["Idempotency-Key"] for call in fake.calls}) == 4
    assert all(call[2]["Idempotency-Key"] == call[2]["X-Correlation-ID"] for call in fake.calls)
    assert json.loads(fake.calls[0][3])["correlation_id"] == fake.calls[0][2]["Idempotency-Key"]
    assert "never-report-this-token" not in json.dumps(report)
    assert len(report["load_tool_sha256"]) == 64
    assert report["capacity_evidence"] is False
    assert "does not establish target capacity" in report["limitations"]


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
        "http://localhost:8000",
        profile_sha256="b" * 64,
        git_sha="c" * 40,
        transport=fake,
    )
    assert report["request_latency_ms"]["p95"] is not None
    assert report["error_count"] == 1
    assert report["status_counts"]["completed"] == 3
    assert report["result"] == "FAIL"


def test_timeout_is_counted_as_error_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport([TimeoutError("synthetic timeout")])
    report = load_test.run_profile(
        profile(peak_rps=1, minimum_completed_requests=1),
        "http://localhost:8000",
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
        "http://localhost:8000",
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
    invalid = profile()
    invalid["status_classification"]["completed"] = [503]
    with pytest.raises(load_test.LoadProfileError, match="completed must be in 200-299"):
        load_test.validate_profile(invalid)


def test_profile_cannot_override_harness_correlation_or_host_headers() -> None:
    invalid = profile()
    invalid["request_mix"][0]["request"]["headers"] = {"Idempotency-Key": "override"}
    with pytest.raises(load_test.LoadProfileError, match="reserved"):
        load_test.validate_profile(invalid)
    invalid = profile()
    invalid["request_mix"][0]["request"]["headers"] = {
        "Authorization": "literal-profile-credential-value"
    }
    with pytest.raises(load_test.LoadProfileError, match="environment variable reference"):
        load_test.validate_profile(invalid)
    invalid["request_mix"][0]["request"]["headers"] = {"X-Test": "safe\r\nInjected: yes"}
    with pytest.raises(load_test.LoadProfileError, match="control characters"):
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
        "http://localhost:8000",
        profile_sha256="f" * 64,
        git_sha="a" * 40,
        transport=fake,
    )
    assert report["status_counts"]["accepted"] == 1
    assert report["status_counts"]["queued"] == 1
    assert report["ingress_to_result_ms"]["sample_count"] == 0
    assert report["gates"]["minimum_completed_requests"]["status"] == "FAIL"
    assert report["result"] == "FAIL"


def test_all_five_lifecycle_statuses_are_reported_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport(
        [
            load_test.HttpResponse(201, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(400, b"{}"),
            load_test.HttpResponse(410, b"{}"),
            load_test.HttpResponse(202, b"{}"),
        ]
    )
    report = load_test.run_profile(
        profile(peak_rps=5, duration_seconds=1, concurrency=1, minimum_completed_requests=1),
        "http://localhost:8000",
        profile_sha256="9" * 64,
        git_sha="a" * 40,
        transport=fake,
    )
    assert report["status_counts"] == {
        "accepted": 1,
        "completed": 1,
        "expired": 1,
        "queued": 1,
        "rejected": 1,
    }
    assert report["ingress_status_counts"] == report["status_counts"]
    assert report["logical_requests"] == 5
    assert report["ingress_to_result_ms"]["sample_count"] == 1
    assert report["result"] == "PASS"


def test_retry_final_status_and_first_ingress_are_counted_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport(
        [
            load_test.HttpResponse(503, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(200, b"{}"),
            load_test.HttpResponse(200, b"{}"),
        ]
    )
    report = load_test.run_profile(
        profile(
            retry_rate=1,
            concurrency=1,
            minimum_completed_requests=1,
            allowed_error_fraction=0.25,
        ),
        "http://localhost:8000",
        profile_sha256="8" * 64,
        git_sha="b" * 40,
        transport=fake,
    )
    assert report["ingress_error_count"] == 1
    assert report["final_error_count"] == 0
    assert report["status_counts"]["completed"] == 1
    assert report["error_count"] == 1
    assert report["error_fraction"] == 0.25
    assert report["gates"]["error_budget"]["status"] == "PASS"
    assert report["gates"]["minimum_completed_requests"]["status"] == "PASS"
    assert report["result"] == "PASS"


def test_qwen_chat_workload_never_claims_chat_quality_from_load_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    report = load_test.run_profile(
        profile(workload_kind="QWEN_CHAT", peak_rps=1, minimum_completed_requests=1),
        "http://localhost:8000",
        profile_sha256="7" * 64,
        git_sha="c" * 40,
        transport=FakeTransport(),
    )
    assert report["result"] == "PASS"
    assert report["qwen_chat_quality_evidence"] is False
    assert report["qwen_chat_quality_status"] == "NOT_EVALUATED"


def test_v2_report_schema_and_status_gates_are_validated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    report = load_test.run_profile(
        profile(peak_rps=1, minimum_completed_requests=1),
        "http://localhost:8000",
        profile_sha256="6" * 64,
        git_sha="d" * 40,
        transport=FakeTransport(),
    )
    assert set(report) == load_test.REPORT_FIELDS
    assert report["schema"] == "creditshield-load-report-v2"
    assert load_test.validate_report(report) is report
    malformed = dict(report)
    malformed.pop("gates")
    with pytest.raises(load_test.LoadProfileError, match="v2 report schema"):
        load_test.validate_report(malformed)
    inconsistent = dict(report)
    inconsistent["result"] = "FAIL"
    with pytest.raises(load_test.LoadProfileError, match="overall result"):
        load_test.validate_report(inconsistent)


def test_result_poll_measures_ingress_until_completed_and_counts_poll_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    clock = FakeClock()
    fake = FakeTransport(
        [
            load_test.HttpResponse(
                202,
                b'{"status":"ACCEPTED","id":"job-123","queue_delay_ms":2}',
            ),
            load_test.HttpResponse(202, b'{"status":"QUEUED","queue_delay_ms":4}'),
            load_test.HttpResponse(200, b'{"status":"COMPLETED","fallback_template":true}'),
        ]
    )
    document = profile(peak_rps=1, minimum_completed_requests=1)
    document["request_mix"][0]["result_poll"] = {
        "method": "GET",
        "path": "/v1/jobs/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 0.01,
        "timeout_seconds": 1,
        "headers": {},
    }
    report = load_test.run_profile(
        document,
        "http://localhost:8000",
        profile_sha256="e" * 64,
        git_sha="f" * 40,
        transport=fake,
        clock=clock,
        sleep=clock.sleep,
    )
    assert len(fake.calls) == 3
    assert fake.calls[1][0] == "GET"
    assert fake.calls[1][1] == "http://localhost:8000/v1/jobs/job-123"
    assert report["status_counts"]["completed"] == 1
    assert report["ingress_status_counts"]["accepted"] == 1
    assert report["attempted_http_requests"] == 3
    assert report["poll_request_count"] == 2
    assert report["result_poll_timeout_count"] == 0
    assert report["request_latency_ms"]["sample_count"] == 3
    assert report["ingress_to_result_ms"]["sample_count"] == 1
    assert report["ingress_to_result_ms"]["p50"] == 20.0
    assert report["queue_delay_ms"]["p50"] == 4
    assert report["fallback_template_count"] == 1
    assert report["result"] == "PASS"


def test_result_poll_timeout_keeps_request_queued_and_fails_completion_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    clock = FakeClock()
    fake = FakeTransport([load_test.HttpResponse(202, b'{"status":"QUEUED","id":"job-456"}')])
    fake.default_response = load_test.HttpResponse(202, b'{"status":"QUEUED"}')
    document = profile(peak_rps=1, minimum_completed_requests=1)
    document["request_mix"][0]["result_poll"] = {
        "method": "GET",
        "path": "/v1/jobs/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 0.001,
        "timeout_seconds": 0.003,
        "headers": {},
    }
    report = load_test.run_profile(
        document,
        "http://localhost:8000",
        profile_sha256="d" * 64,
        git_sha="e" * 40,
        transport=fake,
        clock=clock,
        sleep=clock.sleep,
    )
    assert report["status_counts"]["queued"] == 1
    assert report["result_poll_timeout_count"] == 1
    assert report["poll_request_count"] == 2
    assert report["ingress_to_result_ms"]["sample_count"] == 0
    assert report["gates"]["minimum_completed_requests"]["status"] == "FAIL"
    assert report["result"] == "FAIL"


def test_result_poll_http_failure_counts_toward_error_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    clock = FakeClock()
    fake = FakeTransport(
        [
            load_test.HttpResponse(202, b'{"status":"ACCEPTED","id":"job-789"}'),
            load_test.HttpResponse(503, b"{}"),
        ]
    )
    document = profile(
        peak_rps=1,
        minimum_completed_requests=1,
        allowed_error_fraction=0,
    )
    document["request_mix"][0]["result_poll"] = {
        "method": "GET",
        "path": "/v1/jobs/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 0.001,
        "timeout_seconds": 1,
        "headers": {},
    }
    report = load_test.run_profile(
        document,
        "http://localhost:8000",
        profile_sha256="c" * 64,
        git_sha="d" * 40,
        transport=fake,
        clock=clock,
        sleep=clock.sleep,
    )
    assert report["poll_request_count"] == 1
    assert report["attempted_http_requests"] == 2
    assert report["error_count"] == 1
    assert report["final_error_count"] == 1
    assert report["gates"]["error_budget"]["status"] == "FAIL"
    assert report["result"] == "FAIL"


def test_result_poll_requires_local_get_path_and_bounded_timeout() -> None:
    invalid = profile()
    invalid["request_mix"][0]["result_poll"] = {
        "method": "POST",
        "path": "//outside/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 0.1,
        "timeout_seconds": 4000,
        "headers": {},
    }
    with pytest.raises(load_test.LoadProfileError, match="requires GET"):
        load_test.validate_profile(invalid)


def test_result_poll_worst_case_cannot_exceed_global_http_request_limit() -> None:
    document = profile(peak_rps=100, duration_seconds=1000)
    document["request_mix"][0]["result_poll"] = {
        "method": "GET",
        "path": "/v1/jobs/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 0.001,
        "timeout_seconds": 3600,
        "headers": {},
    }
    with pytest.raises(load_test.LoadProfileError, match="worst-case result polling"):
        load_test.run_profile(
            document,
            "http://localhost:8000",
            profile_sha256="b" * 64,
            git_sha="c" * 40,
            transport=FakeTransport(),
        )
    document = profile(peak_rps=1, duration_seconds=1)
    document["request_mix"][0]["result_poll"] = {
        "method": "GET",
        "path": "/v1/jobs/{resource_id}",
        "resource_id_json_pointer": "/id",
        "interval_seconds": 1e-320,
        "timeout_seconds": 3600,
        "headers": {},
    }
    with pytest.raises(load_test.LoadProfileError, match="worst-case result polling"):
        load_test.run_profile(
            document,
            "http://localhost:8000",
            profile_sha256="a" * 64,
            git_sha="b" * 40,
            transport=FakeTransport(),
        )


def test_retries_reuse_the_original_deterministic_idempotency_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport()
    report = load_test.run_profile(
        profile(retry_rate=1, minimum_completed_requests=1),
        "http://localhost:8000",
        profile_sha256="5" * 64,
        git_sha="6" * 40,
        transport=fake,
    )
    keys = [call[2]["Idempotency-Key"] for call in fake.calls]
    assert len(set(keys)) == 1
    assert report["retry_count"] == 3
    assert report["observed_retry_rate"] == 0.75
    assert report["logical_requests"] == 1
    assert report["attempted_http_requests"] == 4
    assert report["status_counts"]["completed"] == 1


def test_http_error_cannot_be_overridden_by_success_body_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOAD_TEST_TOKEN", "synthetic-test-token")
    fake = FakeTransport([load_test.HttpResponse(503, b'{"status":"COMPLETED"}')])
    report = load_test.run_profile(
        profile(peak_rps=1, minimum_completed_requests=1),
        "http://localhost:8000",
        profile_sha256="3" * 64,
        git_sha="4" * 40,
        transport=fake,
    )
    assert report["error_count"] == 1
    assert report["status_counts"]["completed"] == 0
