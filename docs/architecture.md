# CreditShield Core + API architecture

## Runtime shape

The local stack contains a FastAPI process, a separate deterministic Core worker process and PostgreSQL 17.12. There is no mandatory external broker. The API mounts decision/context/revision/explanation, dialog, delivery, question and review routes. Explanation jobs are claimed with tenant-scoped leases and fencing; the worker validates persisted field/reason evidence, calls deterministic Core, and stores an immutable typed projection. GET and question template rendering rebuild the client projection under the current disclosure policy. Incomplete evidence returns neutral LIMITED or UNAVAILABLE. A first question creates the dialog and initial message atomically; follow-ups are version-fenced. Qwen is not yet a source for the question HTTP workflow. Other paths remain partial: no delivery-token issuer is active, scenario recalculation is unsupported, and bank review callbacks fail closed pending the bank's authority and transition rules. The worker polls explanation jobs, runs the outbox dispatcher and handles SIGINT/SIGTERM. The optional HTTP receiver is loopback-only for local/test, and is disabled by default.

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

Worker process (explanation job polling + stop-aware outbox dispatcher; optional loopback sink defaults to standby)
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
- Forced RLS covers all 26 tenant-owned tables, including the versioned disclosure-policy table. Policies read a private transaction-scope row established by security-definer functions after API-token or worker-lease verification.
- Composite foreign keys preserve organization/integration/subject/decision lineage.
- `decisions.py` atomically persists trusted contexts, initial decisions, immutable revisions, current explanation pointers and durable jobs; revisions use optimistic version checks.
- Decision contexts/revisions, evidence, projections, review events, receipts, usage and audit records are append-only at the database layer.
- Idempotency reservations use a unique scope key and atomic conflict handling.
- Worker jobs use `SKIP LOCKED`, bounded leases and fencing tokens; jobs for superseded revisions cannot publish stale explanations.
- API/worker roles have no direct service-key table access. Key issue/rotation/revocation uses a separate `creditshield_key_admin_login` → `creditshield_key_admin` operator identity with narrow function grants; the key-admin role has no RLS bypass, while only the migrator role has `BYPASSRLS`.

See [`tenant-isolation.md`](tenant-isolation.md), [`threat-model.md`](threat-model.md) and [`data-retention.md`](data-retention.md) for security boundaries and limitations.

## Processes and failure modes

- `/health/live` reports process liveness and does not query PostgreSQL.
- `/health/ready` checks the database, schema, current disclosure policy, mandatory audit access and restore quarantine; a required dependency failure or active quarantine returns a safe 503 with `Retry-After`.
- The error mapper keeps machine-readable codes and a request trace ID but does not expose raw exception messages or request values.
- JSON logs include only an allowlist of operational metadata. Request bodies, decision features, credentials and message text are excluded.
- The worker claims and executes deterministic Core explanation jobs without requiring Qwen. It exits on SIGINT/SIGTERM and disposes DB resources. A successful job completion requires a current typed projection validated against the immutable decision revision and worker lease.

## Implemented and pending stages

| Stage | State |
|---|---|
| 01. Project inspection/planning | Complete |
| 02. Architecture/project foundation | Complete |
| 03. REST/OpenAPI contracts | Complete; runtime mounts v1 routes and OpenAPI reports each route as implemented or partial |
| 04. PostgreSQL, SQLAlchemy, migrations, roles, RLS, credentials, integrity, idempotency, audit and retention guard | Implemented; integration coverage is available, final acceptance remains per the registry |
| 05. Dataset preparation | Preregistration and gated preparation tooling implemented; real GMSC access is paused pending source terms and physical isolation |
| 06. Model training/selection | Reproducible preregistration, tooling and synthetic tests implemented; no GMSC fit, locked evaluation or model bundle exists |
| 07. Explanation engine | Deterministic Core, typed evidence persistence, current-policy client projection, verification and bounded simulation implemented; normative acceptance remains open |
| 08. API use-case integration | Partial; context/decision/revision/job/status/dialog/question/outbox/review workflows are wired; delivery issuance and bank-authoritative review callbacks remain incomplete |
| 09. Qwen integration | Signed-artifact verification contract, CPU supervisor, exact tokenizer and synthetic worker executor are implemented; no approved GGUF/trust roots, real inference, HTTP integration or full dialog evaluation |
| 10–16. Dialog, security hardening, operations, optimization, docs/audit/acceptance | Partial components exist; end-to-end acceptance, target operations and external approvals remain open |

Review creation writes a restricted `review.created` event into the tenant-scoped outbox in the same transaction as the review and initial review event. The API can insert only this event type and read back only the generated outbox row ID; the worker owns claiming and dispatch privileges.

The worker application starts the stop-aware outbox dispatcher. Without `CREDITSHIELD_OUTBOX_RECEIVER_URL`, no events are claimed; with it, the configured receiver must remain a loopback HTTP(S) endpoint in a `local`/`test` environment and acknowledge the stable event ID. This is a local integration test facility, not external bank/platform delivery. Physical deletion/anonymization is disabled and retention requests are blocked.
