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
from urllib.parse import unquote, urlsplit

MONTHLY_VOLUMES = {100_000, 500_000, 1_000_000, 5_000_000}
CLASSIFICATIONS = {"accepted", "completed", "rejected", "expired", "queued"}
PRIVATE_TEST_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)
PROFILE_SCHEMA = "creditshield-load-profile-v2"
REPORT_SCHEMA = "creditshield-load-report-v3"
MAX_RESPONSE_BYTES = 1_048_576
MAX_REQUEST_BODY_BYTES = 65_536
MAX_HEADER_VALUE_BYTES = 8_192
MAX_REQUEST_HEADER_BYTES = 16_384
MAX_HTTP_REQUESTS = 2_000_000
PLACEHOLDER = re.compile(r"\{(request_id|correlation_id|resource_id)\}")
PROFILE_FIELDS = {
    "schema",
    "profile_id",
    "target",
    "monthly_volume",
    "peak_rps",
    "duration_seconds",
    "concurrency",
    "timeout_seconds",
    "seed",
    "workload_kind",
    "data_classification",
    "messages_per_decision",
    "context_length_tokens",
    "retry_rate",
    "concurrent_dialogues",
    "allowed_error_fraction",
    "minimum_completed_requests",
    "request_mix",
    "status_classification",
    "queue_delay_json_pointer",
    "queue_delay_unit",
    "fallback_template_json_pointer",
    "status_json_pointer",
    "status_values",
}
REPORT_FIELDS = {
    "schema",
    "tested_git_sha",
    "git_worktree_clean",
    "profile_sha256",
    "profile_config_sha256",
    "profile_frozen",
    "load_tool_sha256",
    "profile",
    "target",
    "scheduled_attempt_slots",
    "unsent_attempt_slots",
    "logical_requests",
    "attempted_http_requests",
    "actual_elapsed_seconds",
    "status_counts",
    "ingress_status_counts",
    "ingress_error_count",
    "final_error_count",
    "error_count",
    "timeout_count",
    "retry_count",
    "poll_request_count",
    "result_poll_timeout_count",
    "observed_retry_rate",
    "fallback_template_count",
    "fallback_template_fraction",
    "qwen_chat_quality_evidence",
    "qwen_chat_quality_status",
    "error_fraction",
    "completed_minimum",
    "allowed_error_fraction",
    "request_latency_ms",
    "ingress_to_result_ms",
    "queue_delay_ms",
    "generator_schedule_lag_ms",
    "throughput_attempts_per_second",
    "throughput_logical_requests_per_second",
    "gates",
    "result",
    "capacity_evidence",
    "limitations",
}


class LoadProfileError(ValueError):
    """The predeclared load profile is incomplete or unsafe."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


@dataclass(frozen=True)
class AttemptResult:
    request_id: str
    attempt_index: int
    ingress_category: str
    category: str
    request_latencies_ms: tuple[float, ...]
    queue_delay_ms: float | None
    used_fallback: bool
    schedule_lag_ms: float
    started_at: float
    finished_at: float
    http_request_count: int
    error_count: int
    timeout_count: int
    poll_request_count: int
    result_poll_timed_out: bool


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


def _contains_resource_id_placeholder(value: object) -> bool:
    if isinstance(value, str):
        return "{resource_id}" in value
    if isinstance(value, dict):
        return any(_contains_resource_id_placeholder(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_resource_id_placeholder(item) for item in value)
    return False


def _is_local_request_path(value: object) -> bool:
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or value.startswith("//")
        or "?" in value
        or "#" in value
        or "\\" in value
        or "://" in value
        or any(ord(character) <= 32 or ord(character) == 127 for character in value)
    ):
        return False
    if re.search(r"%(?![0-9A-Fa-f]{2})", value):
        return False
    if re.search(
        r"%(?:2f|5c|2e|0[0-9a-f]|1[0-9a-f]|7f|8[0-9a-f]|9[0-9a-f]|25|3f|23)",
        value,
        re.IGNORECASE,
    ):
        return False
    return all(segment not in {".", ".."} for segment in value.split("/"))


def _validate_headers(headers: object) -> None:
    if not isinstance(headers, dict):
        raise LoadProfileError("request headers must be an object")
    reserved = {
        "host",
        "connection",
        "content-length",
        "transfer-encoding",
        "forwarded",
        "x-forwarded-host",
        "x-forwarded-for",
        "idempotency-key",
        "x-correlation-id",
        "proxy-authorization",
        "proxy-connection",
    }
    sensitive = {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
    }
    for key, value in headers.items():
        if not isinstance(key, str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key):
            raise LoadProfileError("request header names must be valid HTTP token strings")
        if key.lower() in reserved:
            raise LoadProfileError(f"request header {key!r} is reserved by the load harness")
        if key.lower() in sensitive and not (isinstance(value, dict) and set(value) == {"env"}):
            raise LoadProfileError(
                f"sensitive header {key!r} must use an environment variable reference"
            )
        if isinstance(value, dict):
            if (
                set(value) != {"env"}
                or not isinstance(value.get("env"), str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", value["env"])
            ):
                raise LoadProfileError('header environment references must use {"env": "NAME"}')
        elif not isinstance(value, str):
            raise LoadProfileError("header values must be strings or environment references")
        elif any(
            ord(character) < 32 and character != "\t" or ord(character) == 127
            for character in value
        ):
            raise LoadProfileError("header values must not contain control characters")


def validate_profile(profile: object) -> dict[str, object]:
    if not isinstance(profile, dict) or profile.get("schema") != PROFILE_SCHEMA:
        raise LoadProfileError(f"profile schema must be {PROFILE_SCHEMA}")
    if set(profile) != PROFILE_FIELDS:
        missing = sorted(PROFILE_FIELDS - set(profile))
        unknown = sorted(set(profile) - PROFILE_FIELDS)
        raise LoadProfileError(
            f"profile fields must match the frozen schema; missing={missing}, unknown={unknown}"
        )
    profile_id = profile.get("profile_id")
    if not isinstance(profile_id, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", profile_id
    ):
        raise LoadProfileError("profile_id must be a stable 1-64 character identifier")
    declared_target = profile.get("target")
    target_fields = {"base_url", "environment", "approval_reference"}
    if not isinstance(declared_target, dict) or set(declared_target) != target_fields:
        raise LoadProfileError(
            "target must declare exactly base_url, environment and approval_reference"
        )
    target_environment = declared_target.get("environment")
    approval_reference = declared_target.get("approval_reference")
    if not isinstance(target_environment, str) or target_environment not in {
        "LOOPBACK_SYNTHETIC",
        "APPROVED_PRIVATE_SYNTHETIC",
    }:
        raise LoadProfileError(
            "target environment must be LOOPBACK_SYNTHETIC or APPROVED_PRIVATE_SYNTHETIC"
        )
    if target_environment == "APPROVED_PRIVATE_SYNTHETIC":
        if not isinstance(approval_reference, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", approval_reference
        ):
            raise LoadProfileError(
                "private synthetic targets require a non-empty approval_reference"
            )
    elif approval_reference is not None:
        raise LoadProfileError("loopback targets must set approval_reference to null")
    declared_base_url = declared_target.get("base_url")
    if not isinstance(declared_base_url, str):
        raise LoadProfileError("target.base_url must be a string")
    validate_target(
        declared_base_url,
        allow_private_test_target=True,
        approved_private_test_target=target_environment == "APPROVED_PRIVATE_SYNTHETIC",
        approval_reference=approval_reference,
    )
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
        or timeout > 3600
        or minimum < 1
        or messages_per_decision < 1
        or context_tokens < 0
        or concurrent_dialogues < 0
        or concurrency > 1000
    ):
        raise LoadProfileError(
            "positive peak/duration/timeout/minimum required; timeouts are capped at 3600s "
            "and concurrency at 1000"
        )
    if not all(math.isfinite(float(value)) for value in (peak, duration, timeout, error_fraction)):
        raise LoadProfileError("peak, duration, timeout and error budget must be finite numbers")
    if not 0 <= error_fraction <= 1:
        raise LoadProfileError("allowed_error_fraction must be between 0 and 1")
    if not math.isfinite(float(retry_rate)) or not 0 <= retry_rate <= 1:
        raise LoadProfileError("retry_rate must be between 0 and 1")
    workload_kind = profile.get("workload_kind")
    if not isinstance(workload_kind, str) or workload_kind not in {
        "FACTS_ONLY",
        "QWEN_CHAT",
        "MIXED",
    }:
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
            or not {"name", "weight", "request"}.issubset(item)
            or not set(item).issubset({"name", "weight", "request", "result_poll"})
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
        if (
            not isinstance(request, dict)
            or not {"method", "path"}.issubset(request)
            or not set(request).issubset({"method", "path", "headers", "body"})
            or not isinstance(request.get("method"), str)
        ):
            raise LoadProfileError("each request_mix item needs a request method/path template")
        if not _is_local_request_path(request.get("path")) or "{resource_id}" in request["path"]:
            raise LoadProfileError(
                "request path must be local and may not use the result_poll resource_id placeholder"
            )
        if request.get("method", "").upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise LoadProfileError("unsupported HTTP method in request template")
        headers = request.get("headers", {})
        _validate_headers(headers)
        body = request.get("body")
        if body is not None and (not isinstance(body, dict) or body.get("synthetic") is not True):
            raise LoadProfileError(
                "request body must be an object explicitly marked synthetic=true"
            )
        if _contains_resource_id_placeholder(body):
            raise LoadProfileError("resource_id placeholder is only allowed in result_poll.path")
        if _contains_non_finite_number(body):
            raise LoadProfileError("request body must not contain NaN or infinity")
        result_poll = item.get("result_poll")
        if result_poll is not None:
            poll_fields = {
                "method",
                "path",
                "resource_id_json_pointer",
                "interval_seconds",
                "timeout_seconds",
                "headers",
            }
            if not isinstance(result_poll, dict) or set(result_poll) != poll_fields:
                raise LoadProfileError(
                    "result_poll must declare method, path, resource_id_json_pointer, "
                    "interval_seconds, timeout_seconds and headers"
                )
            poll_path = result_poll.get("path")
            resource_pointer = result_poll.get("resource_id_json_pointer")
            if (
                result_poll.get("method") != "GET"
                or not isinstance(poll_path, str)
                or not _is_local_request_path(poll_path)
                or poll_path.count("{resource_id}") != 1
                or not isinstance(resource_pointer, str)
                or not resource_pointer.startswith("/")
            ):
                raise LoadProfileError(
                    "result_poll requires GET, a local path with one {resource_id}, "
                    "and a JSON pointer to that ID"
                )
            poll_interval = result_poll.get("interval_seconds")
            poll_timeout = result_poll.get("timeout_seconds")
            if (
                not isinstance(poll_interval, (int, float))
                or isinstance(poll_interval, bool)
                or not math.isfinite(float(poll_interval))
                or poll_interval <= 0
                or not isinstance(poll_timeout, (int, float))
                or isinstance(poll_timeout, bool)
                or not math.isfinite(float(poll_timeout))
                or poll_timeout <= 0
                or poll_timeout > 3600
                or poll_interval >= poll_timeout
            ):
                raise LoadProfileError(
                    "result_poll interval must be positive and shorter than its timeout; "
                    "timeout must be in (0, 3600] seconds"
                )
            poll_headers = result_poll.get("headers")
            _validate_headers(poll_headers)
    statuses = profile.get("status_classification")
    if not isinstance(statuses, dict) or set(statuses) != CLASSIFICATIONS:
        raise LoadProfileError(
            "status_classification must define exactly accepted/completed/rejected/expired/queued"
        )
    codes: list[int] = []
    for classification, values in statuses.items():
        if not isinstance(values, list) or any(
            type(code) is not int or not 100 <= code <= 599 for code in values
        ):
            raise LoadProfileError(
                "each status classification must be a list of HTTP status integers"
            )
        allowed_range = (
            (200, 299) if classification in {"accepted", "completed", "queued"} else (400, 499)
        )
        if any(not allowed_range[0] <= code <= allowed_range[1] for code in values):
            raise LoadProfileError(
                f"HTTP codes for {classification} must be in {allowed_range[0]}-{allowed_range[1]}"
            )
        codes.extend(values)
    if len(codes) != len(set(codes)):
        raise LoadProfileError("an HTTP status code may map to only one classification")
    queue_pointer = profile.get("queue_delay_json_pointer")
    if not isinstance(queue_pointer, str) or (queue_pointer and not queue_pointer.startswith("/")):
        raise LoadProfileError(
            "queue_delay_json_pointer must be explicitly supplied (empty string disables it)"
        )
    queue_delay_unit = profile.get("queue_delay_unit")
    if not isinstance(queue_delay_unit, str) or queue_delay_unit not in {
        "milliseconds",
        "seconds",
    }:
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


def validate_target(
    base_url: str,
    allow_private_test_target: bool = False,
    *,
    approved_private_test_target: bool = False,
    approval_reference: str | None = None,
) -> str:
    if not isinstance(base_url, str) or (
        any(ord(character) <= 32 or ord(character) == 127 for character in base_url)
        or "\\" in base_url
        or "%" in base_url
        or "?" in base_url
        or "#" in base_url
    ):
        raise LoadProfileError("target URL must not contain whitespace, controls or backslashes")
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
    except ValueError as exc:
        raise LoadProfileError("target URL is malformed") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not isinstance(hostname, str)
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise LoadProfileError(
            "target must be a plain http(s) origin without credentials, path, query or fragment"
        )
    try:
        _port = parsed.port
    except ValueError as exc:
        raise LoadProfileError("base URL contains an invalid port") from exc
    if _port == 0:
        raise LoadProfileError("target port must be between 1 and 65535")
    host = hostname.lower()
    if "%" in host:
        raise LoadProfileError("scoped IP addresses are not approved load-test targets")
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise LoadProfileError(
            "target must use an explicit loopback or approved private IP literal; "
            "DNS names are forbidden"
        ) from exc
    if address.is_loopback:
        if approved_private_test_target or approval_reference is not None:
            raise LoadProfileError("loopback targets must use LOOPBACK_SYNTHETIC approval")
        return f"{parsed.scheme}://{parsed.netloc}"
    is_approved_private_network = any(
        address.version == network.version and address in network
        for network in PRIVATE_TEST_NETWORKS
    )
    if (
        allow_private_test_target
        and approved_private_test_target
        and approval_reference is not None
        and is_approved_private_network
    ):
        return f"{parsed.scheme}://{parsed.netloc}"
    raise LoadProfileError(
        "private IP targets require profile approval_reference and --allow-private-test-target"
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


def _expand(value: object, request_id: str, resource_id: str | None = None) -> object:
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            if match.group(1) == "resource_id":
                if resource_id is None:
                    raise LoadProfileError(
                        "resource_id placeholder is only valid in result_poll.path"
                    )
                return resource_id
            return request_id

        return PLACEHOLDER.sub(replace, value)
    if isinstance(value, list):
        return [_expand(item, request_id, resource_id) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, request_id, resource_id) for key, item in value.items()}
    return value


def _header_value(value: object) -> str:
    if isinstance(value, dict) and set(value) == {"env"} and isinstance(value["env"], str):
        env_name = value["env"]
        if env_name not in os.environ:
            raise LoadProfileError(f"required header environment variable {env_name!r} is missing")
        value = os.environ[env_name]
    if not isinstance(value, str):
        raise LoadProfileError('header values must be strings or {"env": "NAME"} references')
    if "\r" in value or "\n" in value:
        raise LoadProfileError("header values must not contain CR or LF line breaks")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise LoadProfileError("header values must not contain control characters")
    if len(value.encode("utf-8")) > MAX_HEADER_VALUE_BYTES:
        raise LoadProfileError("header value exceeds the configured byte limit")
    return value


def _validate_request_bounds(headers: dict[str, str], body: bytes | None) -> None:
    header_bytes = sum(
        len(str(name).encode("ascii")) + len(value.encode("utf-8")) + 4
        for name, value in headers.items()
    )
    if header_bytes > MAX_REQUEST_HEADER_BYTES:
        raise LoadProfileError("request headers exceed the configured byte limit")
    if body is not None and len(body) > MAX_REQUEST_BODY_BYTES:
        raise LoadProfileError("request body exceeds the configured byte limit")


def _validate_header_environment(profile: dict[str, Any]) -> None:
    for item in profile["request_mix"]:
        header_sets = [item["request"].get("headers", {})]
        result_poll = item.get("result_poll")
        if result_poll is not None:
            header_sets.append(result_poll["headers"])
        for headers in header_sets:
            for value in headers.values():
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
    load_tool_sha256: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    cfg = cast(dict[str, Any], validate_profile(profile))
    cfg = cast(dict[str, Any], json.loads(json.dumps(cfg, allow_nan=False)))
    if not re.fullmatch(r"[0-9a-f]{40,64}", git_sha):
        raise LoadProfileError("tested Git SHA must be a full hexadecimal commit SHA")
    if not re.fullmatch(r"[0-9a-f]{64}", profile_sha256):
        raise LoadProfileError("profile SHA-256 must contain 64 lowercase hexadecimal characters")
    source_sha256 = load_tool_sha256 or hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha256):
        raise LoadProfileError("load tool SHA-256 must contain 64 lowercase hexadecimal characters")
    if not git_worktree_clean:
        raise LoadProfileError("load evidence requires a clean Git worktree")
    target_config = cast(dict[str, Any], cfg["target"])
    approved_private = target_config["environment"] == "APPROVED_PRIVATE_SYNTHETIC"
    target = validate_target(
        str(target_config["base_url"]),
        allow_private_test_target,
        approved_private_test_target=approved_private,
        approval_reference=cast(str | None, target_config["approval_reference"]),
    )
    supplied_target = validate_target(
        base_url,
        allow_private_test_target,
        approved_private_test_target=approved_private,
        approval_reference=cast(str | None, target_config["approval_reference"]),
    )
    if supplied_target != target:
        raise LoadProfileError("--base-url must exactly match the target frozen in the profile")
    mix = cfg["request_mix"]
    assert isinstance(mix, list)
    rng = random.Random(cfg["seed"])
    weights = [float(item["weight"]) for item in mix]
    planned_attempts = float(cfg["peak_rps"]) * float(cfg["duration_seconds"])
    if not math.isfinite(planned_attempts) or planned_attempts > MAX_HTTP_REQUESTS:
        raise LoadProfileError(
            f"profile schedules more than {MAX_HTTP_REQUESTS:,} primary requests; split the run"
        )
    total_attempt_slots = math.floor(planned_attempts + 1e-12)
    if total_attempt_slots < 1:
        raise LoadProfileError(
            "peak_rps multiplied by duration_seconds must schedule at least one request"
        )
    max_polls_per_primary = 0
    maximum_polls_per_primary = MAX_HTTP_REQUESTS // total_attempt_slots - 1
    for item in mix:
        poll_config = item.get("result_poll")
        if poll_config is None:
            continue
        poll_ratio = float(poll_config["timeout_seconds"]) / float(poll_config["interval_seconds"])
        if not math.isfinite(poll_ratio) or poll_ratio > maximum_polls_per_primary:
            raise LoadProfileError(
                "profile's scheduled requests plus worst-case result polling exceed "
                f"the {MAX_HTTP_REQUESTS:,} HTTP request safety limit"
            )
        max_polls_per_primary = max(max_polls_per_primary, math.ceil(poll_ratio))
    maximum_http_requests = total_attempt_slots * (1 + max_polls_per_primary)
    if maximum_http_requests > MAX_HTTP_REQUESTS:
        raise LoadProfileError(
            "profile's scheduled requests plus worst-case result polling exceed "
            f"the {MAX_HTTP_REQUESTS:,} HTTP request safety limit"
        )
    _validate_header_environment(cfg)
    start = clock()
    mix_counts: Counter[str] = Counter()
    mix_attempt_counts: Counter[str] = Counter()
    retry_count = 0
    unsent_attempt_slots = 0
    attempt_results: list[AttemptResult] = []
    next_attempt_index: Counter[str] = Counter()
    status_map = {
        int(code): name for name, codes in cfg["status_classification"].items() for code in codes
    }
    response_value_map = {
        value: name for name, values in cfg["status_values"].items() for value in values
    }

    def issue(
        item: dict[str, Any],
        scheduled_at: float,
        request_id: str,
        attempt_index: int,
    ) -> AttemptResult:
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
        _validate_request_bounds(headers, body)
        issued_at = clock()
        schedule_lag_ms = max(0.0, (issued_at - scheduled_at) * 1000)
        path = _expand(request["path"], request_id)
        url = target + str(path)
        request_latencies: list[float] = []
        http_request_count = 0
        error_count = 0
        timeout_count = 0
        poll_request_count = 0
        result_poll_timed_out = False
        queue_ms: float | None = None
        used_fallback = False

        def send_one(
            method: str,
            request_url: str,
            request_headers: dict[str, str],
            request_body: bytes | None,
            request_timeout: float,
        ) -> tuple[HttpResponse | None, float, bool]:
            nonlocal http_request_count, error_count, timeout_count
            request_started = clock()
            http_request_count += 1
            try:
                response = transport.send(
                    method, request_url, request_headers, request_body, request_timeout
                )
                request_finished = clock()
                request_latencies.append(max(0.0, (request_finished - request_started) * 1000))
                return response, request_finished, False
            except (TimeoutError, urllib.error.URLError) as exc:
                request_finished = clock()
                request_latencies.append(max(0.0, (request_finished - request_started) * 1000))
                timed_out = isinstance(exc, TimeoutError) or isinstance(
                    getattr(exc, "reason", None), TimeoutError
                )
                error_count += 1
                timeout_count += timed_out
                return None, request_finished, timed_out
            except Exception:
                request_finished = clock()
                request_latencies.append(max(0.0, (request_finished - request_started) * 1000))
                error_count += 1
                return None, request_finished, False

        def classify(response: HttpResponse) -> str:
            nonlocal queue_ms, used_fallback
            try:
                payload = json.loads(response.body) if response.body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {}
            category = status_map.get(response.status, "error")
            if 300 <= response.status < 400:
                return "error"
            response_status = _pointer(payload, cfg["status_json_pointer"])
            if response_status is not None and 200 <= response.status < 300:
                category = (
                    response_value_map.get(response_status, "error")
                    if isinstance(response_status, str)
                    else "error"
                )
            queue = _pointer(payload, cfg["queue_delay_json_pointer"])
            fallback = _pointer(payload, cfg["fallback_template_json_pointer"])
            if fallback is not None and not isinstance(fallback, bool):
                return "error"
            parsed_queue = (
                float(queue) * (1000 if cfg["queue_delay_unit"] == "seconds" else 1)
                if isinstance(queue, (int, float))
                and not isinstance(queue, bool)
                and math.isfinite(float(queue))
                and queue >= 0
                else None
            )
            if parsed_queue is not None:
                queue_ms = parsed_queue
            used_fallback = used_fallback or fallback is True
            return cast(str, category)

        response, finished_at, _ = send_one(
            request["method"].upper(), url, headers, body, float(cfg["timeout_seconds"])
        )
        category = "error" if response is None else classify(response)
        ingress_category = category
        if response is not None and category == "error":
            error_count += 1

        poll_config = item.get("result_poll")
        if category in {"accepted", "queued"} and poll_config is not None and response is not None:
            try:
                initial_payload = json.loads(response.body) if response.body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                initial_payload = {}
            resource_id = _pointer(initial_payload, poll_config["resource_id_json_pointer"])
            decoded_resource_id = resource_id if isinstance(resource_id, str) else ""
            for _ in range(3):
                decoded_resource_id = unquote(decoded_resource_id)
            if (
                not isinstance(resource_id, str)
                or decoded_resource_id in {".", ".."}
                or "/" in decoded_resource_id
                or "\\" in decoded_resource_id
                or not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", resource_id)
            ):
                category = "error"
                error_count += 1
            else:
                poll_deadline = finished_at + float(poll_config["timeout_seconds"])
                poll_headers = {
                    str(key): _header_value(value) for key, value in poll_config["headers"].items()
                }
                poll_headers["X-Correlation-ID"] = request_id
                _validate_request_bounds(poll_headers, None)
                poll_path = cast(str, _expand(poll_config["path"], request_id, resource_id))
                poll_url = target + poll_path
                while category in {"accepted", "queued"} and clock() < poll_deadline:
                    remaining = poll_deadline - clock()
                    sleep(min(float(poll_config["interval_seconds"]), max(0.0, remaining)))
                    remaining = poll_deadline - clock()
                    if remaining <= 0:
                        break
                    poll_timeout = min(float(poll_config["timeout_seconds"]), remaining)
                    poll_response, poll_finished_at, _ = send_one(
                        "GET", poll_url, poll_headers, None, poll_timeout
                    )
                    poll_request_count += 1
                    finished_at = poll_finished_at
                    if poll_response is None:
                        category = "error"
                        break
                    category = classify(poll_response)
                    if category == "error":
                        error_count += 1
                        break
                if category in {"accepted", "queued"} and clock() >= poll_deadline:
                    result_poll_timed_out = True

        return AttemptResult(
            request_id=request_id,
            attempt_index=attempt_index,
            ingress_category=ingress_category,
            category=category,
            request_latencies_ms=tuple(request_latencies),
            queue_delay_ms=queue_ms,
            used_fallback=used_fallback,
            schedule_lag_ms=schedule_lag_ms,
            started_at=issued_at,
            finished_at=finished_at,
            http_request_count=http_request_count,
            error_count=error_count,
            timeout_count=timeout_count,
            poll_request_count=poll_request_count,
            result_poll_timed_out=result_poll_timed_out,
        )

    def collect(future: concurrent.futures.Future[AttemptResult]) -> None:
        attempt_results.append(future.result())

    with concurrent.futures.ThreadPoolExecutor(max_workers=int(cfg["concurrency"])) as pool:
        pending: set[concurrent.futures.Future[AttemptResult]] = set()
        last_logical_request: tuple[str, dict[str, Any]] | None = None
        for index in range(total_attempt_slots):
            due = start + index / float(cfg["peak_rps"])
            delay = due - clock()
            if delay > 0:
                sleep(delay)
            done, pending = concurrent.futures.wait(
                pending, timeout=0, return_when=concurrent.futures.FIRST_COMPLETED
            )
            for future in done:
                collect(future)
            if len(pending) >= int(cfg["concurrency"]):
                unsent_attempt_slots += 1
                continue
            if last_logical_request is not None and rng.random() < float(cfg["retry_rate"]):
                request_id, item = last_logical_request
                next_attempt_index[request_id] += 1
                attempt_index = next_attempt_index[request_id]
                retry_count += 1
            else:
                item = rng.choices(mix, weights=weights, k=1)[0]
                request_id = str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"creditshield-load:{cfg['seed']}:{index}")
                )
                last_logical_request = (request_id, item)
                attempt_index = 0
                next_attempt_index[request_id] = 0
                mix_counts[item["name"]] += 1
            mix_attempt_counts[item["name"]] += 1
            pending.add(pool.submit(issue, item, due, request_id, attempt_index))
        for future in concurrent.futures.as_completed(pending):
            collect(future)

    def percentiles(values: list[float]) -> dict[str, float | int | None]:
        ordered = sorted(values)
        if not ordered:
            return {"sample_count": 0, "p50": None, "p95": None, "p99": None}

        def at(q: float) -> float:
            return round(ordered[max(0, math.ceil(q * len(ordered)) - 1)], 3)

        return {
            "sample_count": len(ordered),
            "p50": at(0.50),
            "p95": at(0.95),
            "p99": at(0.99),
        }

    results_by_request: dict[str, list[AttemptResult]] = {}
    for attempt in attempt_results:
        results_by_request.setdefault(attempt.request_id, []).append(attempt)

    status_counts: Counter[str] = Counter()
    ingress_status_counts: Counter[str] = Counter()
    ingress_to_result: list[float] = []
    queue_delays: list[float] = []
    fallback_templates = 0
    final_error_count = 0
    ingress_error_count = 0
    for request_attempts in results_by_request.values():
        first_attempt = min(request_attempts, key=lambda attempt: attempt.attempt_index)
        final_attempt = max(request_attempts, key=lambda attempt: attempt.attempt_index)
        if first_attempt.ingress_category in CLASSIFICATIONS:
            ingress_status_counts[first_attempt.ingress_category] += 1
        else:
            ingress_error_count += 1
        if final_attempt.category in CLASSIFICATIONS:
            status_counts[final_attempt.category] += 1
        else:
            final_error_count += 1
        if final_attempt.category == "completed":
            ingress_to_result.append(
                max(0.0, (final_attempt.finished_at - first_attempt.started_at) * 1000)
            )
        observed_queue_delays = [
            attempt.queue_delay_ms
            for attempt in sorted(request_attempts, key=lambda attempt: attempt.attempt_index)
            if attempt.queue_delay_ms is not None
        ]
        if observed_queue_delays:
            queue_delays.append(observed_queue_delays[-1])
        fallback_templates += final_attempt.used_fallback

    errors = sum(attempt.error_count for attempt in attempt_results)
    timeouts = sum(attempt.timeout_count for attempt in attempt_results)
    request_latencies = [
        latency for attempt in attempt_results for latency in attempt.request_latencies_ms
    ]
    schedule_lags = [attempt.schedule_lag_ms for attempt in attempt_results]
    attempted_http_requests = sum(attempt.http_request_count for attempt in attempt_results)
    poll_request_count = sum(attempt.poll_request_count for attempt in attempt_results)
    result_poll_timeout_count = sum(
        any(attempt.result_poll_timed_out for attempt in request_attempts)
        for request_attempts in results_by_request.values()
    )
    logical_requests = len(results_by_request)
    completed = status_counts["completed"]
    error_fraction = errors / attempted_http_requests if attempted_http_requests else 1.0
    elapsed_seconds = max(clock() - start, 0.001)
    error_gate = error_fraction <= float(cfg["allowed_error_fraction"])
    completion_gate = completed >= int(cfg["minimum_completed_requests"])
    scheduler_gate = unsent_attempt_slots == 0
    passed = error_gate and completion_gate and scheduler_gate
    canonical_profile = json.dumps(
        cfg, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    parsed_target = urlsplit(target)
    report: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "tested_git_sha": git_sha,
        "git_worktree_clean": git_worktree_clean,
        "profile_sha256": profile_sha256,
        "profile_config_sha256": hashlib.sha256(canonical_profile).hexdigest(),
        "profile_frozen": True,
        "load_tool_sha256": source_sha256,
        "profile": {
            "profile_id": cfg["profile_id"],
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
            "minimum_completed_requests": cfg["minimum_completed_requests"],
            "allowed_error_fraction": cfg["allowed_error_fraction"],
            "request_mix": [
                {
                    "name": item["name"],
                    "weight": item["weight"],
                    "logical_requests": mix_counts[item["name"]],
                    "scheduled_primary_attempts": mix_attempt_counts[item["name"]],
                    "request": {
                        "method": item["request"]["method"].upper(),
                        "path_template": item["request"]["path"],
                        "header_names": sorted(item["request"].get("headers", {})),
                        "body_template_sha256": hashlib.sha256(
                            json.dumps(
                                item["request"].get("body"),
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode()
                        ).hexdigest()
                        if item["request"].get("body") is not None
                        else None,
                    },
                    "result_poll": {
                        "method": item["result_poll"]["method"],
                        "path_template": item["result_poll"]["path"],
                        "resource_id_json_pointer": item["result_poll"]["resource_id_json_pointer"],
                        "interval_seconds": item["result_poll"]["interval_seconds"],
                        "timeout_seconds": item["result_poll"]["timeout_seconds"],
                        "header_names": sorted(item["result_poll"].get("headers", {})),
                    }
                    if item.get("result_poll") is not None
                    else None,
                }
                for item in mix
            ],
        },
        "target": {
            "scheme": parsed_target.scheme,
            "host": parsed_target.hostname,
            "port": parsed_target.port,
            "environment": target_config["environment"],
            "approval_reference": target_config["approval_reference"],
        },
        "scheduled_attempt_slots": total_attempt_slots,
        "unsent_attempt_slots": unsent_attempt_slots,
        "logical_requests": logical_requests,
        "attempted_http_requests": attempted_http_requests,
        "actual_elapsed_seconds": round(elapsed_seconds, 3),
        "status_counts": {name: status_counts[name] for name in sorted(CLASSIFICATIONS)},
        "ingress_status_counts": {
            name: ingress_status_counts[name] for name in sorted(CLASSIFICATIONS)
        },
        "ingress_error_count": ingress_error_count,
        "final_error_count": final_error_count,
        "error_count": errors,
        "timeout_count": timeouts,
        "retry_count": retry_count,
        "poll_request_count": poll_request_count,
        "result_poll_timeout_count": result_poll_timeout_count,
        "observed_retry_rate": round(retry_count / (total_attempt_slots - unsent_attempt_slots), 8)
        if total_attempt_slots > unsent_attempt_slots
        else 0.0,
        "fallback_template_count": fallback_templates,
        "fallback_template_fraction": round(fallback_templates / logical_requests, 8)
        if logical_requests
        else 0.0,
        "qwen_chat_quality_evidence": False,
        "qwen_chat_quality_status": "NOT_APPLICABLE"
        if cfg["workload_kind"] == "FACTS_ONLY"
        else "NOT_EVALUATED",
        "error_fraction": round(error_fraction, 8),
        "completed_minimum": int(cfg["minimum_completed_requests"]),
        "allowed_error_fraction": float(cfg["allowed_error_fraction"]),
        "request_latency_ms": percentiles(request_latencies),
        "ingress_to_result_ms": percentiles(ingress_to_result),
        "queue_delay_ms": percentiles(queue_delays),
        "generator_schedule_lag_ms": percentiles(schedule_lags),
        "throughput_attempts_per_second": round(attempted_http_requests / elapsed_seconds, 3),
        "throughput_logical_requests_per_second": round(logical_requests / elapsed_seconds, 3),
        "gates": {
            "error_budget": {
                "status": "PASS" if error_gate else "FAIL",
                "observed_fraction": round(error_fraction, 8),
                "maximum_fraction": float(cfg["allowed_error_fraction"]),
                "error_count": errors,
                "denominator_attempts": attempted_http_requests,
            },
            "minimum_completed_requests": {
                "status": "PASS" if completion_gate else "FAIL",
                "observed": completed,
                "minimum": int(cfg["minimum_completed_requests"]),
            },
            "scheduler_capacity": {
                "status": "PASS" if scheduler_gate else "FAIL",
                "unsent_attempt_slots": unsent_attempt_slots,
                "scheduled_attempt_slots": total_attempt_slots,
            },
        },
        "result": "PASS" if passed else "FAIL",
        "capacity_evidence": False,
        "limitations": (
            "Synthetic test evidence only. A passing run records this profile's gates; "
            "it does not establish target capacity, an SLA or Qwen chat quality."
        ),
    }
    return validate_report(report)


def validate_report(report: object) -> dict[str, object]:
    if not isinstance(report, dict) or set(report) != REPORT_FIELDS:
        raise LoadProfileError("load report fields do not match the v3 report schema")
    if report.get("schema") != REPORT_SCHEMA:
        raise LoadProfileError(f"report schema must be {REPORT_SCHEMA}")
    if report.get("profile_frozen") is not True or report.get("capacity_evidence") is not False:
        raise LoadProfileError("report must mark the profile frozen and capacity evidence false")
    if report.get("qwen_chat_quality_evidence") is not False:
        raise LoadProfileError("synthetic load runs cannot claim Qwen chat quality evidence")
    qwen_quality_status = report.get("qwen_chat_quality_status")
    if not isinstance(qwen_quality_status, str) or qwen_quality_status not in {
        "NOT_APPLICABLE",
        "NOT_EVALUATED",
    }:
        raise LoadProfileError("Qwen chat quality must remain separate from load results")
    if report.get("git_worktree_clean") is not True:
        raise LoadProfileError("load evidence must identify a clean Git worktree")
    for key in ("tested_git_sha",):
        value = report.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40,64}", value):
            raise LoadProfileError(f"{key} must contain a full Git commit SHA")
    for key in ("profile_sha256", "profile_config_sha256", "load_tool_sha256"):
        value = report.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise LoadProfileError(f"{key} must contain a lowercase SHA-256 digest")
    profile_summary = report.get("profile")
    target_summary = report.get("target")
    profile_summary_fields = {
        "profile_id",
        "monthly_volume",
        "peak_rps",
        "duration_seconds",
        "concurrency",
        "workload_kind",
        "messages_per_decision",
        "context_length_tokens",
        "retry_rate",
        "concurrent_dialogues",
        "queue_delay_unit",
        "seed",
        "minimum_completed_requests",
        "allowed_error_fraction",
        "request_mix",
    }
    if not isinstance(profile_summary, dict) or set(profile_summary) != profile_summary_fields:
        raise LoadProfileError("profile summary does not match the v3 report schema")
    if not isinstance(target_summary, dict) or set(target_summary) != {
        "scheme",
        "host",
        "port",
        "environment",
        "approval_reference",
    }:
        raise LoadProfileError("target summary does not match the v3 report schema")
    target_scheme = target_summary["scheme"]
    target_host = target_summary["host"]
    target_port = target_summary["port"]
    target_environment = target_summary["environment"]
    target_approval = target_summary["approval_reference"]
    if (
        not isinstance(target_scheme, str)
        or target_scheme not in {"http", "https"}
        or not isinstance(target_host, str)
        or not target_host
        or (
            target_port is not None
            and (type(target_port) is not int or not 1 <= target_port <= 65535)
        )
        or not isinstance(target_environment, str)
        or target_environment not in {"LOOPBACK_SYNTHETIC", "APPROVED_PRIVATE_SYNTHETIC"}
    ):
        raise LoadProfileError("target summary contains invalid origin values")
    if target_environment == "APPROVED_PRIVATE_SYNTHETIC":
        if not isinstance(target_approval, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", target_approval
        ):
            raise LoadProfileError("private target summary requires an approval reference")
    elif target_approval is not None:
        raise LoadProfileError("loopback target summary must not contain an approval reference")
    bracketed_host = f"[{target_host}]" if ":" in target_host else target_host
    target_origin = f"{target_scheme}://{bracketed_host}"
    if target_port is not None:
        target_origin += f":{target_port}"
    validate_target(
        target_origin,
        allow_private_test_target=True,
        approved_private_test_target=target_environment == "APPROVED_PRIVATE_SYNTHETIC",
        approval_reference=cast(str | None, target_approval),
    )
    request_mix_summary = profile_summary["request_mix"]
    if not isinstance(request_mix_summary, list) or not request_mix_summary:
        raise LoadProfileError("profile request mix summary must be a non-empty list")
    request_mix_fields = {
        "name",
        "weight",
        "logical_requests",
        "scheduled_primary_attempts",
        "request",
        "result_poll",
    }
    request_fields = {"method", "path_template", "header_names", "body_template_sha256"}
    poll_fields = {
        "method",
        "path_template",
        "resource_id_json_pointer",
        "interval_seconds",
        "timeout_seconds",
        "header_names",
    }
    mix_names: set[str] = set()
    mix_logical_count = 0
    mix_scheduled_count = 0
    for mix_item in request_mix_summary:
        if not isinstance(mix_item, dict) or set(mix_item) != request_mix_fields:
            raise LoadProfileError("request mix summary item has an invalid schema")
        name = mix_item["name"]
        if not isinstance(name, str) or name in mix_names:
            raise LoadProfileError("request mix summary names must be unique strings")
        mix_names.add(name)
        weight = mix_item["weight"]
        if (
            not isinstance(weight, (int, float))
            or isinstance(weight, bool)
            or not math.isfinite(float(weight))
            or weight <= 0
        ):
            raise LoadProfileError("request mix summary weights must be positive finite numbers")
        for field in ("logical_requests", "scheduled_primary_attempts"):
            if type(mix_item[field]) is not int or mix_item[field] < 0:
                raise LoadProfileError(
                    f"request mix summary {field} must be a non-negative integer"
                )
        mix_logical_count += mix_item["logical_requests"]
        mix_scheduled_count += mix_item["scheduled_primary_attempts"]
        request_summary = mix_item["request"]
        if not isinstance(request_summary, dict) or set(request_summary) != request_fields:
            raise LoadProfileError("request summary does not match the v3 report schema")
        if (
            not isinstance(request_summary["method"], str)
            or request_summary["method"] not in {"GET", "POST", "PUT", "PATCH", "DELETE"}
            or not _is_local_request_path(request_summary["path_template"])
            or not isinstance(request_summary["header_names"], list)
            or any(not isinstance(header, str) for header in request_summary["header_names"])
        ):
            raise LoadProfileError("request summary contains an invalid method, path or headers")
        body_hash = request_summary["body_template_sha256"]
        if body_hash is not None and (
            not isinstance(body_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", body_hash)
        ):
            raise LoadProfileError("request body template hash must be SHA-256 or null")
        poll_summary = mix_item["result_poll"]
        if poll_summary is not None:
            if not isinstance(poll_summary, dict) or set(poll_summary) != poll_fields:
                raise LoadProfileError("result poll summary does not match the v3 report schema")
            if (
                poll_summary["method"] != "GET"
                or not _is_local_request_path(poll_summary["path_template"])
                or poll_summary["path_template"].count("{resource_id}") != 1
                or not isinstance(poll_summary["resource_id_json_pointer"], str)
                or not poll_summary["resource_id_json_pointer"].startswith("/")
                or not isinstance(poll_summary["header_names"], list)
                or any(not isinstance(header, str) for header in poll_summary["header_names"])
            ):
                raise LoadProfileError("result poll summary contains an invalid path or pointer")
            poll_interval = poll_summary["interval_seconds"]
            poll_timeout = poll_summary["timeout_seconds"]
            if (
                not isinstance(poll_interval, (int, float))
                or isinstance(poll_interval, bool)
                or not math.isfinite(float(poll_interval))
                or poll_interval <= 0
                or not isinstance(poll_timeout, (int, float))
                or isinstance(poll_timeout, bool)
                or not math.isfinite(float(poll_timeout))
                or poll_interval >= poll_timeout
                or poll_timeout > 3600
            ):
                raise LoadProfileError("result poll summary contains invalid timing values")
    if mix_logical_count != report.get("logical_requests") or mix_scheduled_count != (
        report.get("scheduled_attempt_slots", 0) - report.get("unsent_attempt_slots", 0)
    ):
        raise LoadProfileError("request mix totals must agree with the report request counters")
    if (
        profile_summary["minimum_completed_requests"] != report.get("completed_minimum")
        or profile_summary["allowed_error_fraction"] != report.get("allowed_error_fraction")
        or not isinstance(profile_summary["workload_kind"], str)
        or profile_summary["workload_kind"] not in {"FACTS_ONLY", "QWEN_CHAT", "MIXED"}
        or type(profile_summary["monthly_volume"]) is not int
        or profile_summary["monthly_volume"] not in MONTHLY_VOLUMES
    ):
        raise LoadProfileError("profile summary must agree with the declared run thresholds")
    for key in ("profile_id",):
        if not isinstance(profile_summary[key], str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", profile_summary[key]
        ):
            raise LoadProfileError(f"profile summary {key} is invalid")
    for key in ("peak_rps", "duration_seconds", "retry_rate", "allowed_error_fraction"):
        value = profile_summary[key]
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
        ):
            raise LoadProfileError(f"profile summary {key} must be a finite number")
    if (
        profile_summary["peak_rps"] <= 0
        or profile_summary["duration_seconds"] <= 0
        or not 0 <= profile_summary["retry_rate"] <= 1
        or not 0 <= profile_summary["allowed_error_fraction"] <= 1
        or type(profile_summary["concurrency"]) is not int
        or not 1 <= profile_summary["concurrency"] <= 1000
        or type(profile_summary["messages_per_decision"]) is not int
        or profile_summary["messages_per_decision"] < 1
        or type(profile_summary["context_length_tokens"]) is not int
        or profile_summary["context_length_tokens"] < 0
        or type(profile_summary["concurrent_dialogues"]) is not int
        or profile_summary["concurrent_dialogues"] < 0
        or type(profile_summary["seed"]) is not int
        or not isinstance(profile_summary["queue_delay_unit"], str)
        or profile_summary["queue_delay_unit"] not in {"milliseconds", "seconds"}
    ):
        raise LoadProfileError("profile summary contains invalid workload parameters")
    if (
        type(profile_summary["minimum_completed_requests"]) is not int
        or profile_summary["minimum_completed_requests"] < 1
    ):
        raise LoadProfileError("profile summary minimum completed requests must be positive")
    expected_qwen_status = (
        "NOT_APPLICABLE" if profile_summary["workload_kind"] == "FACTS_ONLY" else "NOT_EVALUATED"
    )
    if report["qwen_chat_quality_status"] != expected_qwen_status:
        raise LoadProfileError("Qwen quality status must match the declared workload kind")
    for key in ("status_counts", "ingress_status_counts"):
        counts = report.get(key)
        if not isinstance(counts, dict) or set(counts) != CLASSIFICATIONS:
            raise LoadProfileError(f"{key} must contain exactly the five lifecycle statuses")
        if any(type(value) is not int or value < 0 for value in counts.values()):
            raise LoadProfileError(f"{key} values must be non-negative integers")
    integer_fields = (
        "scheduled_attempt_slots",
        "unsent_attempt_slots",
        "logical_requests",
        "attempted_http_requests",
        "ingress_error_count",
        "final_error_count",
        "error_count",
        "timeout_count",
        "retry_count",
        "poll_request_count",
        "result_poll_timeout_count",
        "fallback_template_count",
    )
    for key in integer_fields:
        if type(report.get(key)) is not int or cast(int, report[key]) < 0:
            raise LoadProfileError(f"{key} must be a non-negative integer")
    scheduled_slots = cast(int, report["scheduled_attempt_slots"])
    unsent_slots = cast(int, report["unsent_attempt_slots"])
    logical_requests = cast(int, report["logical_requests"])
    attempted_http_requests = cast(int, report["attempted_http_requests"])
    retry_count = cast(int, report["retry_count"])
    poll_request_count = cast(int, report["poll_request_count"])
    if (
        scheduled_slots < 1
        or unsent_slots > scheduled_slots
        or logical_requests > scheduled_slots - unsent_slots
    ):
        raise LoadProfileError("scheduled slots and logical request counts are inconsistent")
    dispatched_slots = scheduled_slots - unsent_slots
    if retry_count != dispatched_slots - logical_requests:
        raise LoadProfileError(
            "retry count must equal dispatched primary slots minus logical requests"
        )
    if attempted_http_requests != dispatched_slots + poll_request_count:
        raise LoadProfileError(
            "HTTP attempt count must include every dispatched primary and poll request"
        )
    if (
        sum(cast(dict[str, int], report["status_counts"]).values())
        + cast(int, report["final_error_count"])
        != logical_requests
    ):
        raise LoadProfileError("final status counts must account for every logical request")
    if (
        sum(cast(dict[str, int], report["ingress_status_counts"]).values())
        + cast(int, report["ingress_error_count"])
        != logical_requests
    ):
        raise LoadProfileError("ingress status counts must account for every logical request")
    if poll_request_count > attempted_http_requests:
        raise LoadProfileError("poll request count cannot exceed total HTTP attempts")
    if cast(int, report["result_poll_timeout_count"]) > logical_requests:
        raise LoadProfileError("result poll timeout count cannot exceed logical requests")
    if cast(int, report["timeout_count"]) > cast(int, report["error_count"]):
        raise LoadProfileError("timeouts must be included in the error count")
    if cast(int, report["error_count"]) > attempted_http_requests:
        raise LoadProfileError("error count cannot exceed actual HTTP attempts")
    metrics: dict[str, dict[str, object]] = {}
    for key in (
        "request_latency_ms",
        "ingress_to_result_ms",
        "queue_delay_ms",
        "generator_schedule_lag_ms",
    ):
        metric = report.get(key)
        if not isinstance(metric, dict) or set(metric) != {"sample_count", "p50", "p95", "p99"}:
            raise LoadProfileError(f"{key} does not match the latency metric schema")
        sample_count = metric["sample_count"]
        if type(sample_count) is not int or sample_count < 0:
            raise LoadProfileError(f"{key}.sample_count must be a non-negative integer")
        for quantile in ("p50", "p95", "p99"):
            value = metric[quantile]
            if value is None and sample_count == 0:
                continue
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(float(value))
                or value < 0
            ):
                raise LoadProfileError(f"{key}.{quantile} must be a finite non-negative value")
        if sample_count == 0 and any(
            metric[quantile] is not None for quantile in ("p50", "p95", "p99")
        ):
            raise LoadProfileError(f"{key} must use null percentiles when there are no samples")
        if sample_count > 0 and any(metric[quantile] is None for quantile in ("p50", "p95", "p99")):
            raise LoadProfileError(f"{key} must include all percentiles when samples exist")
        if sample_count > 0 and not (metric["p50"] <= metric["p95"] <= metric["p99"]):
            raise LoadProfileError(f"{key} percentiles must be non-decreasing")
        metrics[key] = cast(dict[str, object], metric)

    completed = cast(dict[str, int], report["status_counts"])["completed"]
    if metrics["request_latency_ms"]["sample_count"] != attempted_http_requests:
        raise LoadProfileError("request latency sample count must equal actual HTTP attempts")
    if metrics["generator_schedule_lag_ms"]["sample_count"] != dispatched_slots:
        raise LoadProfileError("schedule lag sample count must equal dispatched attempt slots")
    if metrics["ingress_to_result_ms"]["sample_count"] != completed:
        raise LoadProfileError("ingress-to-result samples must cover every completed request")
    if cast(int, metrics["queue_delay_ms"]["sample_count"]) > logical_requests:
        raise LoadProfileError("queue delay sample count cannot exceed logical requests")
    if cast(int, report["fallback_template_count"]) > logical_requests:
        raise LoadProfileError("fallback template count cannot exceed logical requests")

    numeric_fields = (
        "actual_elapsed_seconds",
        "observed_retry_rate",
        "fallback_template_fraction",
        "error_fraction",
        "completed_minimum",
        "allowed_error_fraction",
        "throughput_attempts_per_second",
        "throughput_logical_requests_per_second",
    )
    for key in numeric_fields:
        value = report.get(key)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or value < 0
        ):
            raise LoadProfileError(f"{key} must be a finite non-negative number")
    if report["actual_elapsed_seconds"] <= 0 or report["completed_minimum"] < 1:
        raise LoadProfileError("elapsed time and minimum completed requests must be positive")
    if not 0 <= report["allowed_error_fraction"] <= 1:
        raise LoadProfileError("allowed_error_fraction must be between zero and one")
    expected_error_fraction = (
        round(cast(int, report["error_count"]) / attempted_http_requests, 8)
        if attempted_http_requests
        else 1.0
    )
    if report["error_fraction"] != expected_error_fraction:
        raise LoadProfileError("error_fraction must match error count divided by HTTP attempts")
    expected_retry_rate = round(retry_count / dispatched_slots, 8) if dispatched_slots else 0.0
    if report["observed_retry_rate"] != expected_retry_rate:
        raise LoadProfileError("observed_retry_rate must use dispatched primary attempt slots")
    expected_fallback_fraction = (
        round(cast(int, report["fallback_template_count"]) / logical_requests, 8)
        if logical_requests
        else 0.0
    )
    if report["fallback_template_fraction"] != expected_fallback_fraction:
        raise LoadProfileError("fallback fraction must match logical request count")

    gates = report.get("gates")
    expected_gates = {"error_budget", "minimum_completed_requests", "scheduler_capacity"}
    if not isinstance(gates, dict) or set(gates) != expected_gates:
        raise LoadProfileError("report must contain both mandatory status gates")
    error_gate = gates.get("error_budget")
    completion_gate = gates.get("minimum_completed_requests")
    scheduler_gate = gates.get("scheduler_capacity")
    if not isinstance(error_gate, dict) or set(error_gate) != {
        "status",
        "observed_fraction",
        "maximum_fraction",
        "error_count",
        "denominator_attempts",
    }:
        raise LoadProfileError("error budget gate has an invalid schema")
    if not isinstance(completion_gate, dict) or set(completion_gate) != {
        "status",
        "observed",
        "minimum",
    }:
        raise LoadProfileError("minimum completion gate has an invalid schema")
    if not isinstance(scheduler_gate, dict) or set(scheduler_gate) != {
        "status",
        "unsent_attempt_slots",
        "scheduled_attempt_slots",
    }:
        raise LoadProfileError("scheduler capacity gate has an invalid schema")
    if (
        error_gate["denominator_attempts"] != attempted_http_requests
        or error_gate["error_count"] != report["error_count"]
        or error_gate["maximum_fraction"] != report["allowed_error_fraction"]
        or error_gate["observed_fraction"] != report["error_fraction"]
        or completion_gate["observed"] != completed
        or completion_gate["minimum"] != report["completed_minimum"]
        or scheduler_gate["unsent_attempt_slots"] != unsent_slots
        or scheduler_gate["scheduled_attempt_slots"] != scheduled_slots
    ):
        raise LoadProfileError("status gate evidence must agree with the reported counters")
    error_passed = report["error_fraction"] <= report["allowed_error_fraction"]
    completion_passed = completed >= report["completed_minimum"]
    scheduler_passed = unsent_slots == 0
    if error_gate["status"] != ("PASS" if error_passed else "FAIL") or completion_gate[
        "status"
    ] != ("PASS" if completion_passed else "FAIL"):
        raise LoadProfileError("status gate PASS/FAIL values must follow their declared thresholds")
    if scheduler_gate["status"] != ("PASS" if scheduler_passed else "FAIL"):
        raise LoadProfileError("scheduler gate must fail when any scheduled slot is unsent")
    expected_result = "PASS" if error_passed and completion_passed and scheduler_passed else "FAIL"
    if report.get("result") != expected_result:
        raise LoadProfileError("overall result must fail when either mandatory gate fails")
    return cast(dict[str, object], report)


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
        if args.profile.resolve() == args.output.resolve():
            raise LoadProfileError("report output path must not overwrite the frozen input profile")
        raw = args.profile.read_bytes()
        profile = validate_profile(json.loads(raw))
        source_path = Path(__file__).resolve()
        source_bytes = source_path.read_bytes()
        source_sha256 = hashlib.sha256(source_bytes).hexdigest()
        initial_git_sha = _git_sha()
        initial_worktree_clean = _git_worktree_clean()
        profile_sha256 = hashlib.sha256(raw).hexdigest()
        report = cast(
            dict[str, Any],
            run_profile(
                profile,
                args.base_url,
                profile_sha256=profile_sha256,
                git_sha=initial_git_sha,
                transport=UrllibTransport(),
                allow_private_test_target=args.allow_private_test_target,
                git_worktree_clean=initial_worktree_clean,
                load_tool_sha256=source_sha256,
            ),
        )
        if (
            report.get("tested_git_sha") != initial_git_sha
            or report.get("profile_sha256") != profile_sha256
            or report.get("load_tool_sha256") != source_sha256
        ):
            raise LoadProfileError("report SHA bindings do not match the frozen run inputs")
        if args.profile.read_bytes() != raw:
            raise LoadProfileError(
                "profile file changed during the run; generated evidence is discarded"
            )
        current_source_bytes = source_path.read_bytes()
        if (
            current_source_bytes != source_bytes
            or hashlib.sha256(current_source_bytes).hexdigest() != source_sha256
            or _git_sha() != initial_git_sha
            or not initial_worktree_clean
            or not _git_worktree_clean()
        ):
            raise LoadProfileError(
                "Git checkout or load tool changed during the run; generated evidence is discarded"
            )
        validate_report(report)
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
                    "poll_requests": report["poll_request_count"],
                    "result_poll_timeouts": report["result_poll_timeout_count"],
                },
                sort_keys=True,
            )
        )
        return 0 if report["result"] == "PASS" else 1
    except (OSError, ValueError, LoadProfileError, subprocess.CalledProcessError) as exc:
        print(f"load test failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
