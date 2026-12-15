import pytest

from creditshield.adapters.ops.telemetry import PrometheusMetrics


def test_metrics_render_only_bounded_operational_labels() -> None:
    metrics = PrometheusMetrics()
    metrics.observe_request("GET", "health_ready", "success", 0.02)
    metrics.observe_dependency("postgresql", "success")
    rendered = metrics.render()
    assert 'method="GET",route="health_ready",outcome="success"' in rendered
    assert 'dependency="postgresql",outcome="success"' in rendered
    assert "borrower" not in rendered


def test_histogram_buckets_are_cumulative_and_storage_is_fixed_size() -> None:
    metrics = PrometheusMetrics()
    for duration in (0.001, 0.02, 0.2, 8.0):
        metrics.observe_request("GET", "health_ready", "success", duration)
    rendered = metrics.render()
    assert 'le="0.005"} 1' in rendered
    assert 'le="0.025"} 2' in rendered
    assert 'le="+Inf"} 4' in rendered
    assert len(metrics._latency_buckets[("GET", "health_ready")]) == 10
    assert not hasattr(metrics, "_latency")


def test_unknown_http_methods_are_collapsed_to_a_bounded_label() -> None:
    metrics = PrometheusMetrics()
    metrics.observe_request("CUSTOM-VERB", "other", "success", 0.01)
    assert 'method="OTHER",route="other",outcome="success"' in metrics.render()


@pytest.mark.parametrize(
    ("method", "route", "outcome", "duration"),
    [
        ("GET", "/borrowers/123", "success", 0.1),
        ("GET", "health_ready", "secret-client-id", 0.1),
        ("GET", "health_ready", "success", float("nan")),
        ("GET", "health_ready", "success", True),
        ([], "health_ready", "success", 0.1),
        ("GET", [], "success", 0.1),
    ],
)
def test_metrics_reject_unbounded_or_invalid_values(method, route, outcome, duration) -> None:
    with pytest.raises(ValueError):
        PrometheusMetrics().observe_request(method, route, outcome, duration)


@pytest.mark.parametrize(
    ("dependency", "outcome"),
    [([], "success"), ("postgresql", []), ("customer-123", "success")],
)
def test_dependency_metrics_reject_non_string_and_unbounded_labels(dependency, outcome) -> None:
    with pytest.raises(ValueError):
        PrometheusMetrics().observe_dependency(dependency, outcome)
