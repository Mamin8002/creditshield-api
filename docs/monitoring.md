# Monitoring and telemetry

## Available instrumentation

The API exposes `/metrics` in Prometheus text format. The metrics adapter uses bounded operational labels and excludes request/customer identifiers. Request middleware emits structured logs with a request ID and service/environment context. Health endpoints provide process liveness and dependency-aware readiness. Readiness checks PostgreSQL, schema/access, audit, disclosure policy and restore quarantine; dependency failures are reported as 503 with a safe response.

## Privacy requirements

Do not export customer names, bank/client/subject identifiers, feature values, decision payloads, explanation text, prompts, model outputs, service keys, authorization headers, raw exception messages or personal data in metrics, logs or traces. Use bounded labels such as route template, status class and dependency name. Never use high-cardinality request IDs as Prometheus labels.

## Operational signals to collect

The local metrics surface should be used to inspect request counts/latency, dependency health and available bounded worker/queue signals. For a future operational environment, collect queue age/depth, job outcomes, retry/dead-letter counts, worker liveness, outbox age and delivery failures, database pool saturation/transaction errors, readiness failures, quarantine state, API error rates and resource utilization. Ensure every metric has a documented owner and privacy review before export.

## Alerting gaps

Prometheus exposition and structured logging exist locally. No production Prometheus server, OpenTelemetry collector/exporter, dashboards, alert rules, paging integration, on-call rotation or alert acknowledgement workflow is configured. Therefore there are no validated production alert thresholds or monitoring coverage claims. Health checks in Compose are local process/dependency checks only.

## Suggested alert conditions for target design

Infrastructure and product owners must set thresholds using measured baseline data. Candidate conditions include sustained readiness failure, PostgreSQL connection exhaustion, growing oldest-job age, worker restart loops, outbox delivery failures, dead-letter growth, elevated 5xx/429 rates, latency budget breach, repeated restore quarantine and disk/backup exhaustion. These are design topics, not active alerts. See [operations](operations.md), [scaling](scaling.md) and [release checklist](release-checklist.md).
