# Changelog

## Unreleased — API v1 contract design

- Expanded the OpenAPI 3.1 design contract for trusted decision contexts, decision registration/revisions, explanation status polling, delivery receipts, questions/dialogs, scenarios and review events.
- Added explicit ten-feature, trusted metadata, projection-mode, status-branch, receipt and review-event validation; `/v1/*` remains contract-only in the runtime.
- Added canonical JSON reference vectors, sample `data_hash` bindings, event JSON Schemas, API/integration documentation and stable idempotency/replay metadata.
- Added positive and negative contract checks for mode/source consistency, strict context/revision binding, idempotency priority, dialog preconditions and domain event payloads.
- Fixed `AdditionalAmount.amount` OpenAPI export so non-negative bounds use standard JSON Schema `minimum` for both strict numeric types.
- No Core decision engine, persistence workflow, migration, tenant auth/RLS, durable outbox, model or Qwen runtime is claimed as implemented.

## 0.1.0 — P1 architecture foundation

- Added layered Python package boundaries for domain, core, application, adapters, API and worker.
- Added strict settings, PostgreSQL connectivity adapter, safe structured logging and typed HTTP errors.
- Added health endpoints, a worker standby lifecycle, a versioned OpenAPI design contract and local Docker Compose.
- Added uv dependency locking, Ruff, mypy, pytest/Hypothesis and GitHub Actions foundations.
- No decision/explanation business workflows, persistent job queue, migrations, tenant authorization, model pipeline or Qwen integration are claimed as implemented.
