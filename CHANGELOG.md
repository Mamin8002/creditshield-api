# Changelog

## Unreleased — API v1 workflows and acceptance hardening

- Mounted server-side v1 workflows for trusted decision contexts, decision registration/revisions, explanation enqueue/status, dialog reads, delivery receipts, questions, and review create/read. OpenAPI now reports each operation's runtime state (`implemented` or `partial`) rather than describing every business route as contract-only.
- Added separate delivery, question and review application/persistence gateways. They fail closed when token issuance, an existing approved dialog, or the bank's authoritative review callback rules are unavailable; commercial metering remains disabled.
- Added a dedicated `creditshield_key_admin_login` / `creditshield_key_admin` identity for service-key lifecycle operations. The operator CLI uses `CREDITSHIELD_KEY_ADMIN_DATABASE_URL`; key-admin has narrow function grants and no RLS bypass, separate from the migrator.
- Review creation now appends a restricted `review.created` outbox row atomically with the review and initial review event. Migration `e7b4c91a6d20` grants the API only the required outbox INSERT privilege; the API can read back only the generated row ID. No dispatch occurs while the worker remains in standby and no sink is configured.
- Added per-ID focused acceptance runs, a frozen 77-ID inventory, exact-SHA/evidence-hash validation, and separate ENGINEERING_READY, PILOT_READY and PRODUCTION_READY report gates. Focused test runs remain PARTIAL and do not close full acceptance criteria.
- Hardened Core explanation projections against current permission/evidence/model-registry revocation and constrained scenario evidence and capabilities.
- Added stop-aware outbox dispatcher and shutdown handling components; the worker executable remains in standby and does not launch the dispatcher.
- Expanded the OpenAPI 3.1 design contract for trusted decision contexts, decision registration/revisions, explanation status polling, delivery receipts, questions/dialogs, scenarios and review events.
- Added explicit ten-feature, trusted metadata, projection-mode, status-branch, receipt and review-event validation. Some API workflows remain partial, as listed in [`docs/api-contract.md`](docs/api-contract.md).
- Added canonical JSON reference vectors, sample `data_hash` bindings, event JSON Schemas, API/integration documentation and stable idempotency/replay metadata.
- Added positive and negative contract checks for mode/source consistency, strict context/revision binding, idempotency priority, dialog preconditions and domain event payloads.
- Fixed `AdditionalAmount.amount` OpenAPI export so non-negative bounds use standard JSON Schema `minimum` for both strict numeric types.
- No trained GMSC model, signed Qwen model, production delivery-token issuer, bank callback authority, live Qwen answering loop, or production-ready deployment is claimed.

## Latest recorded local verification

The implementation snapshot recorded on 2026-12-15 02:46 (+05:00) at HEAD `b6665cbe252ecc3c4da9c6d937d73d63ed0230da` passed `make ci` (unit 562 passed, ML synthetic 42 passed, OpenAPI/contract 55 passed, worker 15 passed, plus lint, types and documentation checks). `make test-e2e` also passed on a disposable Compose/PostgreSQL stack: 17 synthetic isolation negative checks, fresh upgrade to `e7b4c91a6d20`, `alembic check`, downgrade/re-upgrade and 13 PostgreSQL integration tests. These are local results for the then-current working tree, not a GitHub Actions run on a new commit. The SHA-bound acceptance artifact lists all 77 IDs as `NOT_TESTED` and all three readiness levels as `NOT_READY`; the working tree was dirty and no criterion-specific full-acceptance evidence was supplied. `make docs-check` is rerun after this documentation reconciliation.

## 0.1.0 — P1 architecture foundation

- Added layered Python package boundaries for domain, core, application, adapters, API and worker.
- Added strict settings, PostgreSQL connectivity adapter, safe structured logging and typed HTTP errors.
- Added health endpoints, a worker standby lifecycle, a versioned OpenAPI design contract and local Docker Compose.
- Added uv dependency locking, Ruff, mypy, pytest/Hypothesis and GitHub Actions foundations.
- No decision/explanation business workflows, persistent job queue, migrations, tenant authorization, model pipeline or Qwen integration are claimed as implemented.
