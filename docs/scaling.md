# Scaling considerations

## Current architecture

The current application is a Python/FastAPI API with PostgreSQL persistence and a separate deterministic Core worker process. Durable jobs, idempotency, tenant-scoped persistence, typed projection completion and an outbox are implemented. The worker polls and processes explanation jobs. The outbox dispatcher has a bounded batch/lease/sink interface, but the worker loop is not wired to it and no external sink is configured.

The API is designed to be stateless between requests, while PostgreSQL stores durable state and idempotency. This provides a basis for multiple API processes, but no horizontal-scale deployment, load balancer, broker, Kubernetes or production database topology is configured. The local Compose stack is not evidence of production scalability.

## Main capacity factors

- PostgreSQL connection pool size, transaction duration, lock contention and index selectivity.
- Number of decisions, revisions, explanation jobs, questions, receipts and audit/outbox rows retained.
- Worker concurrency, lease duration, retry rate, stale-job recovery and sink throughput.
- Workload mix between facts-only API operations and future Qwen dialogue inference.
- Dialogue turns per decision, context length, concurrent dialogues and model memory per process.
- Tenant distribution and per-tenant request rates, including burstiness and retry storms.

Monthly request volume alone is insufficient to size the system. Freeze peak RPS, duration, request mix, retry rate, messages per decision, context tokens and concurrent dialogues for every capacity exercise.

## Safe measurement

Use `make test-load LOAD_PROFILE=<profile.json> LOAD_BASE_URL=<approved-loopback-or-private-target>` only with a predeclared synthetic profile. The harness requires explicit synthetic classification and records accepted/completed/rejected/expired/queued counts, latency and error behavior. Do not point it at a public or production endpoint without infrastructure authorization. Record hardware, exact Git SHA, profile hash, duration, concurrency, workload mix and result artifact.

No throughput, latency, concurrency ceiling or capacity figure has been established for the current system. Proposed monthly profiles in the specification (100k, 500k, 1m and 5m decisions) are workload scenarios, not demonstrated capacity or an SLA. See [capacity planning](capacity-planning.md) and [benchmarks](benchmarks.md).

## Scaling work required

Before increasing replicas, wire and test outbox dispatch, define sink retry/deduplication behavior, validate database pool budgets across all processes, set tenant quotas, measure queue delay and end-to-end completion, test failover and restore, and agree on target hardware and SLOs with infrastructure owners. Keep optional Qwen inference capacity separate from API/Core worker capacity. No scaling decision should be based on synthetic CI pass counts.
