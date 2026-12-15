"""Small Prometheus text registry with bounded labels and no customer data."""

from __future__ import annotations

import math
import threading
from collections import defaultdict

ALLOWED_OUTCOMES = frozenset({"success", "error", "unavailable"})
ALLOWED_DEPENDENCIES = frozenset({"postgresql", "access", "policy", "audit", "restore"})
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "OTHER"})


class PrometheusMetrics:
    """Thread-safe counters/histograms; arbitrary labels are intentionally unsupported."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._dependency: dict[tuple[str, str], int] = defaultdict(int)
        self._latency_buckets: dict[tuple[str, str], list[int]] = defaultdict(
            lambda: [0] * len(BUCKETS)
        )
        self._latency_count: dict[tuple[str, str], int] = defaultdict(int)
        self._latency_sum: dict[tuple[str, str], float] = defaultdict(float)

    def observe_request(self, method: str, route: str, outcome: str, seconds: float) -> None:
        if not isinstance(method, str):
            raise ValueError("HTTP method label must be a string")
        if method not in ALLOWED_METHODS:
            method = "OTHER"
        if not isinstance(route, str) or route not in {
            "health_live",
            "health_ready",
            "metrics",
            "other",
        }:
            raise ValueError("route label must be a route template from the allowlist")
        if (
            not isinstance(outcome, str)
            or outcome not in ALLOWED_OUTCOMES
            or isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            raise ValueError("invalid request metric")
        with self._lock:
            self._requests[(method, route, outcome)] += 1
            key = (method, route)
            self._latency_count[key] += 1
            self._latency_sum[key] += seconds
            for index, bucket in enumerate(BUCKETS):
                if seconds <= bucket:
                    self._latency_buckets[key][index] += 1

    def observe_dependency(self, dependency: str, outcome: str) -> None:
        if (
            not isinstance(dependency, str)
            or dependency not in ALLOWED_DEPENDENCIES
            or not isinstance(outcome, str)
            or outcome not in ALLOWED_OUTCOMES
        ):
            raise ValueError("unsupported dependency metric label")
        with self._lock:
            self._dependency[(dependency, outcome)] += 1

    def render(self) -> str:
        with self._lock:
            requests = dict(self._requests)
            dependencies = dict(self._dependency)
            latency_buckets = {key: tuple(values) for key, values in self._latency_buckets.items()}
            latency_count = dict(self._latency_count)
            latency_sum = dict(self._latency_sum)
        lines = [
            "# HELP creditshield_http_requests_total Completed HTTP requests.",
            "# TYPE creditshield_http_requests_total counter",
        ]
        for (method, route, outcome), count in sorted(requests.items()):
            lines.append(
                "creditshield_http_requests_total"
                f'{{method="{method}",route="{route}",outcome="{outcome}"}} {count}'
            )
        lines.extend(
            [
                "# HELP creditshield_dependency_checks_total Dependency check outcomes.",
                "# TYPE creditshield_dependency_checks_total counter",
            ]
        )
        for (dependency, outcome), count in sorted(dependencies.items()):
            lines.append(
                "creditshield_dependency_checks_total"
                f'{{dependency="{dependency}",outcome="{outcome}"}} {count}'
            )
        lines.extend(
            [
                "# HELP creditshield_http_request_duration_seconds Request duration.",
                "# TYPE creditshield_http_request_duration_seconds histogram",
            ]
        )
        for (method, route), counts in sorted(latency_buckets.items()):
            for bucket, count in zip(BUCKETS, counts, strict=True):
                lines.append(
                    "creditshield_http_request_duration_seconds_bucket"
                    f'{{method="{method}",route="{route}",le="{bucket:g}"}} {count}'
                )
            lines.append(
                "creditshield_http_request_duration_seconds_bucket"
                f'{{method="{method}",route="{route}",le="+Inf"}} {latency_count[(method, route)]}'
            )
            lines.append(
                "creditshield_http_request_duration_seconds_count"
                f'{{method="{method}",route="{route}"}} {latency_count[(method, route)]}'
            )
            lines.append(
                "creditshield_http_request_duration_seconds_sum"
                f'{{method="{method}",route="{route}"}} {latency_sum[(method, route)]:.9g}'
            )
        return "\n".join(lines) + "\n"


metrics = PrometheusMetrics()
