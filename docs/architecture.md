# Architecture — P1 foundation

## Runtime shape

The local stack is one API process, one separate worker process and PostgreSQL 17.12. There are no mandatory brokers or external platform services. The application images are pinned by digest (Python 3.12.16 base). The worker is deliberately in standby until the PostgreSQL-backed durable job lifecycle is implemented in P5; it verifies DB reachability and handles SIGINT/SIGTERM but does not claim jobs.

```text
HTTP client
    |
    v
api (FastAPI transport) -----> application ports
                                     |
worker (standby process) ----------+ |
                                     v
                              adapters/database
                                     |
                                     v
                                 PostgreSQL

domain + core: pure Python; no inbound dependency on any box above
```

## Package responsibilities

| Package | Responsibility | Allowed dependencies |
|---|---|---|
| `domain` | Domain vocabulary and immutable domain types | Python standard library and domain-safe libraries only |
| `core` | Deterministic validation/explanation/simulation/verification | `domain`, standard library; no I/O |
| `application` | Use-case orchestration and ports/interfaces | `domain`, `core`, standard library |
| `adapters` | Settings, database connections, model/catalog resources and telemetry | Concrete infrastructure packages |
| `api` | HTTP routes, schemas, middleware and error mapping | FastAPI, Pydantic, application ports |
| `worker` | Worker process and lifecycle | Application ports and adapters at composition root |

Import-boundary tests currently enforce that `domain` and `core` cannot import FastAPI, Starlette, SQLAlchemy, Psycopg, adapters, API or worker packages. More detailed use cases and business types are P2, not empty feature placeholders in P1.

## Processes and failure modes

- `/health/live` reports process liveness and does not query PostgreSQL.
- `/health/ready` performs a PostgreSQL `SELECT 1`; failures return a safe 503 with `Retry-After`.
- The error mapper keeps machine-readable codes and a request trace ID but does not expose raw exception messages or request values.
- JSON logs include only an allowlist of operational metadata. Request bodies, decision features, credentials and message text are excluded.
- The worker exits on SIGINT/SIGTERM and disposes DB resources. It logs `worker_mode=standby` and `work_consumption_enabled=false` so that standby cannot be mistaken for queue processing.

## Planned, not yet implemented

P2 introduces domain objects, pure functions, evidence and deterministic canonicalization. P5 introduces migrations, database roles/RLS, immutable records, job leasing, retry budget, fencing and transactional outbox. P6 adds delivery, projection and review workflows. P7 adds local Qwen integration. P8 hardens audit, security and operations. No P1 statement should be read as evidence that these future controls already exist.
