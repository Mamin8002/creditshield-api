# CreditShield Core + API architecture

## Runtime shape

The local stack contains a FastAPI process, a separate worker process and PostgreSQL 17.12. There is no mandatory external broker. The worker process currently starts in explicit standby: it verifies PostgreSQL reachability and handles SIGINT/SIGTERM, but it does not yet poll or execute Qwen jobs. PostgreSQL-backed job claiming, tenant binding, lease expiry and fenced completion are implemented as persistence primitives.

```text
Bank integration
      |
      v
FastAPI transport ----> application use cases ----> CreditShield Core
      |                         |                         |
      |                         v                         |
      +----------------> SQLAlchemy adapters <-------------+
                                |
                                v
                         PostgreSQL 17
                         |           |
                  API tenant scope  worker job lease
                         |           |
                         +-----+-----+
                               |
                         private RLS scope

Worker process (standby; job claim/lease adapter is ready, Qwen loop pending)
```

## Package responsibilities

| Package | Responsibility | Allowed dependencies |
|---|---|---|
| `domain` | Domain vocabulary and immutable domain types | Python standard library and domain-safe libraries only |
| `core` | Deterministic validation/explanation/simulation/verification | `domain`, standard library; no I/O |
| `application` | Use-case orchestration and ports/interfaces | `domain`, `core`, standard library |
| `adapters` | Settings, SQLAlchemy persistence, PostgreSQL transactions, model/catalog resources and telemetry | Concrete infrastructure packages |
| `api` | HTTP routes, schemas, middleware and error mapping | FastAPI, Pydantic, application ports |
| `worker` | Worker process and lifecycle | Application ports and adapters at composition root |

Import-boundary tests enforce that `domain` and `core` cannot import FastAPI, Starlette, SQLAlchemy, Psycopg, adapters, API or worker packages.

## Persistence and access boundary

- SQLAlchemy 2 async sessions and Alembic own the versioned schema.
- PostgreSQL roles are separated into API, worker and migrator groups; API/worker are `NOBYPASSRLS`.
- Forced RLS covers all 25 tenant-owned tables. Policies read a private transaction-scope row established by security-definer functions after API-token or worker-lease verification.
- Composite foreign keys preserve organization/integration/subject/decision lineage.
- `decisions.py` atomically persists trusted contexts, initial decisions, immutable revisions, current explanation pointers and durable jobs; revisions use optimistic version checks.
- Decision contexts/revisions, evidence, projections, review events, receipts, usage and audit records are append-only at the database layer.
- Idempotency reservations use a unique scope key and atomic conflict handling.
- Worker jobs use `SKIP LOCKED`, bounded leases and fencing tokens; jobs for superseded revisions cannot publish stale explanations.
- API/worker roles have no direct service-key table access. Key lifecycle is a protected operator action.

See [`tenant-isolation.md`](tenant-isolation.md), [`threat-model.md`](threat-model.md) and [`data-retention.md`](data-retention.md) for security boundaries and limitations.

## Processes and failure modes

- `/health/live` reports process liveness and does not query PostgreSQL.
- `/health/ready` performs a PostgreSQL `SELECT 1`; failures return a safe 503 with `Retry-After`.
- The error mapper keeps machine-readable codes and a request trace ID but does not expose raw exception messages or request values.
- JSON logs include only an allowlist of operational metadata. Request bodies, decision features, credentials and message text are excluded.
- The worker exits on SIGINT/SIGTERM and disposes DB resources. It logs `worker_mode=standby` and `work_consumption_enabled=false`; this is not evidence of Qwen job processing.

## Implemented and pending stages

| Stage | State |
|---|---|
| 01. Project inspection/planning | Complete |
| 02. Architecture/project foundation | Complete |
| 03. REST/OpenAPI contracts | Complete; `/v1` business routes remain contract-only |
| 04. PostgreSQL, SQLAlchemy, migrations, roles, RLS, credentials, integrity, idempotency, audit and retention guard | Implemented; real PostgreSQL integration tests pass |
| 05. Dataset preparation | Not started |
| 06. Model training/selection | Not started |
| 07. Explanation engine | Not started |
| 08. Full API use-case integration | Not started |
| 09. Qwen integration | Not started |
| 10–16. Dialog, security hardening, operations, optimization, docs/audit/acceptance | Pending |

The database worker primitives do not complete the worker application loop. The transactional outbox is written by API/worker operations, but delivery claiming/acknowledgement and an external receiver remain pending. Physical deletion/anonymization is disabled and retention requests are blocked.
