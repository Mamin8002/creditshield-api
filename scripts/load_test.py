"""Run a predeclared, synthetic-only HTTP load profile and write SHA-bound evidence."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import ipaddress
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

MONTHLY_VOLUMES = {100_000, 500_000, 1_000_000, 5_000_000}
CLASSIFICATIONS = {"accepted", "completed", "rejected", "expired", "queued"}
PROFILE_SCHEMA = "creditshield-load-profile-v1"
REPORT_SCHEMA = "creditshield-load-report-v1"
MAX_RESPONSE_BYTES = 1_048_576
PLACEHOLDER = re.compile(r"\{(request_id|correlation_id)\}")


class LoadProfileError(ValueError):
    """The predeclared load profile is incomplete or unsafe."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


class Transport(Protocol):
    def send(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse: ...


class UrllibTransport:
    def send(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        try:
            with opener.open(request, timeout=timeout) as response:
                return HttpResponse(response.status, response.read(MAX_RESPONSE_BYTES))
        except urllib.error.HTTPError as error:
            return HttpResponse(error.code, error.read(MAX_RESPONSE_BYTES))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _required(profile: dict[str, object], key: str, expected: type | tuple[type, ...]) -> object:
    value = profile.get(key)
    numeric = expected in (int, float) or (
        isinstance(expected, tuple) and any(item in (int, float) for item in expected)
    )
    if not isinstance(value, expected) or (numeric and isinstance(value, bool)):
        names = (
            ", ".join(item.__name__ for item in expected)
            if isinstance(expected, tuple)
            else expected.__name__
        )
        raise LoadProfileError(f"profile field {key!r} must be {names}")
    return value


def _contains_non_finite_number(value: object) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_contains_non_finite_number(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_non_finite_number(item) for item in value)
    return False


def validate_profile(profile: object) -> dict[str, object]:
    if not isinstance(profile, dict) or profile.get("schema") != PROFILE_SCHEMA:
        raise LoadProfileError(f"profile schema must be {PROFILE_SCHEMA}")
    volume = cast(int, _required(profile, "monthly_volume", int))
    if volume not in MONTHLY_VOLUMES:
        raise LoadProfileError("monthly_volume must be one of 100000, 500000, 1000000, 5000000")
    peak = cast(float, _required(profile, "peak_rps", (int, float)))
    duration = cast(float, _required(profile, "duration_seconds", (int, float)))
    concurrency = cast(int, _required(profile, "concurrency", int))
    timeout = cast(float, _required(profile, "timeout_seconds", (int, float)))
    _required(profile, "seed", int)
    minimum = cast(int, _required(profile, "minimum_completed_requests", int))
    error_fraction = cast(float, _required(profile, "allowed_error_fraction", (int, float)))
    messages_per_decision = cast(int, _required(profile, "messages_per_decision", int))
    context_tokens = cast(int, _required(profile, "context_length_tokens", int))
    concurrent_dialogues = cast(int, _required(profile, "concurrent_dialogues", int))
    retry_rate = cast(float, _required(profile, "retry_rate", (int, float)))
    if (
        peak <= 0
        or duration <= 0
        or concurrency < 1
        or timeout <= 0
        or minimum < 1
        or messages_per_decision < 1
        or context_tokens < 0
        or concurrent_dialogues < 0
        or concurrency > 1000
    ):
        raise LoadProfileError(
            "positive peak/duration/timeout/minimum required; concurrency limit is 1000"
        )
    if not all(math.isfinite(float(value)) for value in (peak, duration, timeout, error_fraction)):
        raise LoadProfileError("peak, duration, timeout and error budget must be finite numbers")
    if not 0 <= error_fraction <= 1:
        raise LoadProfileError("allowed_error_fraction must be between 0 and 1")
    if not math.isfinite(float(retry_rate)) or not 0 <= retry_rate <= 1:
        raise LoadProfileError("retry_rate must be between 0 and 1")
    if profile.get("workload_kind") not in {"FACTS_ONLY", "QWEN_CHAT", "MIXED"}:
        raise LoadProfileError("workload_kind must be FACTS_ONLY, QWEN_CHAT or MIXED")
    if profile.get("data_classification") != "SYNTHETIC":
        raise LoadProfileError("data_classification must be SYNTHETIC")
    mix = profile.get("request_mix")
    if not isinstance(mix, list) or not mix:
        raise LoadProfileError("request_mix must be a non-empty list")
    mix_names: set[str] = set()
    for item in mix:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", item["name"])
        ):
            raise LoadProfileError("each request_mix item needs a name")
        if item["name"] in mix_names:
            raise LoadProfileError("request_mix names must be unique")
        mix_names.add(item["name"])
        weight = item.get("weight")
        request = item.get("request")
        if (
            not isinstance(weight, (int, float))
            or isinstance(weight, bool)
            or not math.isfinite(float(weight))
            or weight <= 0
        ):
            raise LoadProfileError("each request_mix weight must be positive")
        if not isinstance(request, dict) or not isinstance(request.get("method"), str):
            raise LoadProfileError("each request_mix item needs a request method/path template")
        if not isinstance(request.get("path"), str) or not request["path"].startswith("/"):
            raise LoadProfileError("request path must be an absolute path beginning with '/'")
        if request.get("method", "").upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise LoadProfileError("unsupported HTTP method in request template")
        headers = request.get("headers", {})
        if not isinstance(headers, dict) or any(not isinstance(k, str) for k in headers):
            raise LoadProfileError("request headers must be an object with string names")
        body = request.get("body")
        if body is not None and (not isinstance(body, dict) or body.get("synthetic") is not True):
            raise LoadProfileError(
                "request body must be an object explicitly marked synthetic=true"
            )
        if _contains_non_finite_number(body):
            raise LoadProfileError("request body must not contain NaN or infinity")
    statuses = profile.get("status_classification")
    if not isinstance(statuses, dict) or set(statuses) != CLASSIFICATIONS:
        raise LoadProfileError(
            "status_classification must define exactly accepted/completed/rejected/expired/queued"
        )
    codes: list[int] = []
    for values in statuses.values():
        if not isinstance(values, list) or any(
            type(code) is not int or not 100 <= code <= 599 for code in values
        ):
            raise LoadProfileError(
                "each status classification must be a list of HTTP status integers"
            )
        codes.extend(values)
    if len(codes) != len(set(codes)):
        raise LoadProfileError("an HTTP status code may map to only one classification")
    queue_pointer = profile.get("queue_delay_json_pointer")
    if not isinstance(queue_pointer, str) or (queue_pointer and not queue_pointer.startswith("/")):
        raise LoadProfileError(
            "queue_delay_json_pointer must be explicitly supplied (empty string disables it)"
        )
    if profile.get("queue_delay_unit") not in {"milliseconds", "seconds"}:
        raise LoadProfileError("queue_delay_unit must be milliseconds or seconds")
    fallback_pointer = profile.get("fallback_template_json_pointer")
    if not isinstance(fallback_pointer, str) or (
        fallback_pointer and not fallback_pointer.startswith("/")
    ):
        raise LoadProfileError(
            "fallback_template_json_pointer must be explicitly supplied (empty string disables it)"
        )
    status_pointer = profile.get("status_json_pointer")
    if not isinstance(status_pointer, str) or (
        status_pointer and not status_pointer.startswith("/")
    ):
        raise LoadProfileError(
            "status_json_pointer must be explicitly supplied (empty string disables it)"
        )
    status_values = profile.get("status_values")
    if not isinstance(status_values, dict) or set(status_values) != CLASSIFICATIONS:
        raise LoadProfileError(
            "status_values must explicitly define all five result classifications"
        )
    response_values: list[str] = []
    for values in status_values.values():
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value for value in values
        ):
            raise LoadProfileError("each status_values entry must be a list of non-empty strings")
        response_values.extend(values)
    if len(response_values) != len(set(response_values)):
        raise LoadProfileError("a response status value may map to only one classification")
    return profile


def validate_target(base_url: str, allow_private_test_target: bool = False) -> str:
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise LoadProfileError("base URL must be an http(s) URL without embedded credentials")
    try:
        _port = parsed.port
    except ValueError as exc:
        raise LoadProfileError("base URL contains an invalid port") from exc
    host = parsed.hostname.lower()
    if host == "localhost":
        return base_url.rstrip("/")
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise LoadProfileError(
            "base URL must target loopback; private IP requires explicit test gate"
        ) from exc
    if address.is_loopback:
        return base_url.rstrip("/")
    if allow_private_test_target and address.is_private and not address.is_link_local:
        return base_url.rstrip("/")
    raise LoadProfileError(
        "base URL is outside loopback; private IP requires --allow-private-test-target"
    )


def _pointer(document: object, pointer: str) -> object:
    if not pointer:
        return None
    if not pointer.startswith("/"):
        raise LoadProfileError("JSON pointer must be empty or begin with '/'")
    current = document
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, list) and key.isdigit() and int(key) < len(current):
            current = current[int(key)]
        else:
            return None
    return current


def _expand(value: object, request_id: str) -> object:
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda match: request_id, value)
    if isinstance(value, list):
        return [_expand(item, request_id) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, request_id) for key, item in value.items()}
    return value


def _header_value(value: object) -> str:
    if isinstance(value, dict) and set(value) == {"env"} and isinstance(value["env"], str):
        env_name = value["env"]
        if env_name not in os.environ:
            raise LoadProfileError(f"required header environment variable {env_name!r} is missing")
        return os.environ[env_name]
    if not isinstance(value, str):
        raise LoadProfileError('header values must be strings or {"env": "NAME"} references')
    return value


def _validate_header_environment(profile: dict[str, Any]) -> None:
    for item in profile["request_mix"]:
        for value in item["request"].get("headers", {}).values():
            _header_value(value)


def _git_sha() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    sha = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise LoadProfileError("could not resolve exact Git SHA")
    return sha


def _git_worktree_clean() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    return not result.stdout.strip()


def run_profile(
    profile: dict[str, object],
    base_url: str,
    *,
    profile_sha256: str,
    git_sha: str,
    transport: Transport,
    allow_private_test_target: bool = False,
    git_worktree_clean: bool = True,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, object]:
    cfg = cast(dict[str, Any], validate_profile(profile))
    if not re.fullmatch(r"[0-9a-f]{40,64}", git_sha):
        raise LoadProfileError("tested Git SHA must be a full hexadecimal commit SHA")
    if not re.fullmatch(r"[0-9a-f]{64}", profile_sha256):
        raise LoadProfileError("profile SHA-256 must contain 64 lowercase hexadecimal characters")
    if not git_worktree_clean:
        raise LoadProfileError("load evidence requires a clean Git worktree")
    _validate_header_environment(cfg)
    target = validate_target(base_url, allow_private_test_target)
    mix = cfg["request_mix"]
    assert isinstance(mix, list)
    rng = random.Random(cfg["seed"])
    weights = [float(item["weight"]) for item in mix]
    planned_requests = float(cfg["peak_rps"]) * float(cfg["duration_seconds"])
    if not math.isfinite(planned_requests) or planned_requests > 2_000_000:
        raise LoadProfileError(
            "profile schedules more than 2,000,000 requests; split the approved run"
        )
    total_requests = math.ceil(planned_requests)
    start = clock()
    counts: Counter[str] = Counter()
    mix_counts: Counter[str] = Counter()
    errors = 0
    timeouts = 0
    fallback_templates = 0
    retry_count = 0
    latencies: list[float] = []
    queue_delays: list[float] = []
    schedule_lags: list[float] = []
    status_map = {
        int(code): name for name, codes in cfg["status_classification"].items() for code in codes
    }
    response_value_map = {
        value: name for name, values in cfg["status_values"].items() for value in values
    }

    def issue(
        item: dict[str, Any], scheduled_at: float, request_id: str
    ) -> tuple[str, float, float | None, bool, bool, float]:
        request = item["request"]
        headers = {
            str(key): _header_value(value) for key, value in request.get("headers", {}).items()
        }
        headers["Idempotency-Key"] = request_id
        headers["X-Correlation-ID"] = request_id
        body_value = _expand(request.get("body"), request_id)
        body = (
            None if body_value is None else json.dumps(body_value, separators=(",", ":")).encode()
        )
        path = _expand(request["path"], request_id)
        url = target + str(path)
        issued_at = clock()
        schedule_lag_ms = max(0.0, (issued_at - scheduled_at) * 1000)
        try:
            response = transport.send(
                request["method"].upper(), url, headers, body, float(cfg["timeout_seconds"])
            )
            elapsed = max(0.0, (clock() - issued_at) * 1000)
            try:
                payload = json.loads(response.body) if response.body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {}
            category = status_map.get(response.status, "error")
            response_status = _pointer(payload, cfg["status_json_pointer"])
            if response_status is not None and 200 <= response.status < 400:
                category = (
                    response_value_map.get(response_status, "error")
                    if isinstance(response_status, str)
                    else "error"
                )
            queue = _pointer(payload, cfg["queue_delay_json_pointer"])
            fallback = _pointer(payload, cfg["fallback_template_json_pointer"])
            queue_ms = (
                float(queue) * (1000 if cfg["queue_delay_unit"] == "seconds" else 1)
                if isinstance(queue, (int, float))
                and not isinstance(queue, bool)
                and math.isfinite(float(queue))
                and queue >= 0
                else None
            )
            return category, elapsed, queue_ms, False, bool(fallback), schedule_lag_ms
        except (TimeoutError, urllib.error.URLError) as exc:
            return (
                "error",
                max(0.0, (clock() - issued_at) * 1000),
                None,
                isinstance(exc, TimeoutError)
                or isinstance(getattr(exc, "reason", None), TimeoutError),
                False,
                schedule_lag_ms,
            )
        except Exception:
            return (
                "error",
                max(0.0, (clock() - issued_at) * 1000),
                None,
                False,
                False,
                schedule_lag_ms,
            )

    def collect(
        future: concurrent.futures.Future[tuple[str, float, float | None, bool, bool, float]],
    ) -> None:
        nonlocal errors, timeouts, fallback_templates
        category, elapsed, queue_ms, timed_out, used_fallback, schedule_lag_ms = future.result()
        counts[category] += 1
        errors += category == "error"
        timeouts += timed_out
        fallback_templates += used_fallback
        latencies.append(elapsed)
        schedule_lags.append(schedule_lag_ms)
        if queue_ms is not None:
            queue_delays.append(queue_ms)

    with concurrent.futures.ThreadPoolExecutor(max_workers=int(cfg["concurrency"])) as pool:
        pending: set[
            concurrent.futures.Future[tuple[str, float, float | None, bool, bool, float]]
        ] = set()
        last_logical_request: tuple[str, dict[str, Any]] | None = None
        for index in range(total_requests):
            if last_logical_request is not None and rng.random() < float(cfg["retry_rate"]):
                request_id, item = last_logical_request
                retry_count += 1
            else:
                item = rng.choices(mix, weights=weights, k=1)[0]
                request_id = str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"creditshield-load:{cfg['seed']}:{index}")
                )
                last_logical_request = (request_id, item)
            mix_counts[item["name"]] += 1
            due = start + index / float(cfg["peak_rps"])
            delay = due - clock()
            if delay > 0:
                time.sleep(delay)
            pending.add(pool.submit(issue, item, due, request_id))
            if len(pending) >= int(cfg["concurrency"]):
                done, pending = concurrent.futures.wait(
                    pending, return_when=concurrent.futures.FIRST_COMPLETED
                )
                for future in done:
                    collect(future)
        for future in concurrent.futures.as_completed(pending):
            collect(future)

    def percentiles(values: list[float]) -> dict[str, float | None]:
        ordered = sorted(values)
        if not ordered:
            return {"p50": None, "p95": None, "p99": None}

        def at(q: float) -> float:
            return round(ordered[max(0, math.ceil(q * len(ordered)) - 1)], 3)

        return {"p50": at(0.50), "p95": at(0.95), "p99": at(0.99)}

    completed = counts["completed"]
    error_fraction = errors / total_requests if total_requests else 1.0
    elapsed_seconds = max(clock() - start, 0.001)
    passed = completed >= int(cfg["minimum_completed_requests"]) and error_fraction <= float(
        cfg["allowed_error_fraction"]
    )
    return {
        "schema": REPORT_SCHEMA,
        "tested_git_sha": git_sha,
        "git_worktree_clean": git_worktree_clean,
        "profile_sha256": profile_sha256,
        "load_tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "profile": {
            "monthly_volume": cfg["monthly_volume"],
            "peak_rps": cfg["peak_rps"],
            "duration_seconds": cfg["duration_seconds"],
            "concurrency": cfg["concurrency"],
            "workload_kind": cfg["workload_kind"],
            "messages_per_decision": cfg["messages_per_decision"],
            "context_length_tokens": cfg["context_length_tokens"],
            "retry_rate": cfg["retry_rate"],
            "concurrent_dialogues": cfg["concurrent_dialogues"],
            "queue_delay_unit": cfg["queue_delay_unit"],
            "seed": cfg["seed"],
            "request_mix": [
                {
                    "name": item["name"],
                    "weight": item["weight"],
                    "scheduled": mix_counts[item["name"]],
                }
                for item in mix
            ],
        },
        "target": {
            "scheme": urlsplit(target).scheme,
            "host": urlsplit(target).hostname,
            "port": urlsplit(target).port,
        },
        "scheduled_requests": total_requests,
        "actual_elapsed_seconds": round(elapsed_seconds, 3),
        "status_counts": {name: counts[name] for name in sorted(CLASSIFICATIONS)},
        "error_count": errors,
        "timeout_count": timeouts,
        "retry_count": retry_count,
        "observed_retry_rate": round(retry_count / total_requests, 8),
        "fallback_template_count": fallback_templates,
        "qwen_chat_quality_evidence": False,
        "error_fraction": round(error_fraction, 8),
        "completed_minimum": int(cfg["minimum_completed_requests"]),
        "allowed_error_fraction": float(cfg["allowed_error_fraction"]),
        "latency_ms": percentiles(latencies),
        "queue_delay_ms": percentiles(queue_delays),
        "generator_schedule_lag_ms": percentiles(schedule_lags),
        "throughput_requests_per_second": round(total_requests / elapsed_seconds, 3),
        "result": "PASS" if passed else "FAIL",
        "capacity_evidence": False,
        "limitations": (
            "Not target capacity evidence until this predeclared approved profile "
            "is run on an approved target."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--allow-private-test-target",
        action="store_true",
        help="allow an explicitly approved private IP test target",
    )
    args = parser.parse_args(argv)
    try:
        raw = args.profile.read_bytes()
        profile = validate_profile(json.loads(raw))
        report = cast(
            dict[str, Any],
            run_profile(
                profile,
                args.base_url,
                profile_sha256=hashlib.sha256(raw).hexdigest(),
                git_sha=_git_sha(),
                transport=UrllibTransport(),
                allow_private_test_target=args.allow_private_test_target,
                git_worktree_clean=_git_worktree_clean(),
            ),
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "result": report["result"],
                    "report": str(args.output),
                    "completed": report["status_counts"]["completed"],
                    "errors": report["error_count"],
                },
                sort_keys=True,
            )
        )
        return 0 if report["result"] == "PASS" else 1
    except (OSError, json.JSONDecodeError, LoadProfileError, subprocess.CalledProcessError) as exc:
        print(f"load test failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
