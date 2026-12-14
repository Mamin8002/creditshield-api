# CreditShield Core + API

CreditShield explains an already completed bank decision. It does **not** make approval/decline decisions and does not infer a bank's official reason from a risk-model estimate.

This repository is being delivered in small phases against [`docs/TECHNICAL_SPECIFICATION.md`](docs/TECHNICAL_SPECIFICATION.md). Stages 01–03 are complete. Stage 04 now includes SQLAlchemy persistence, versioned Alembic migrations, forced RLS, protected transaction scopes, separated PostgreSQL roles, API-key lifecycle, idempotency, append-only snapshots/audit and fenced explanation-job leases. Runtime HTTP endpoints are still limited to `/health/live` and `/health/ready`; the remaining versioned operations in [`contracts/openapi.json`](contracts/openapi.json) remain `contract-only`. The worker process does not yet execute Qwen or consume jobs in an application loop; the database claim/lease/complete primitives are available for that integration phase.

## Architecture

```text
src/creditshield/
  domain/        domain vocabulary and entities (pure Python)
  core/          deterministic business rules (pure Python; no I/O)
  application/   use-case orchestration and infrastructure ports
  adapters/      environment settings, PostgreSQL and telemetry
  api/           FastAPI transport and HTTP error mapping
  worker/        independent background process lifecycle
```

`domain` and `core` must not import FastAPI, Starlette, SQLAlchemy, Psycopg, adapters, or process entrypoints. Application depends on ports, not concrete database/HTTP types. API and worker compose the required adapters at process startup.

## Requirements

- Docker Engine 29+ and Docker Compose v2 for the complete local stack. The current images are pinned by digest to Python 3.12.16 and PostgreSQL 17.12.
- Python 3.12.16 and [uv 0.13.15](https://docs.astral.sh/uv/) for local development.
- Git.

## Local setup

```bash
cp .env.example .env
uv sync --frozen --all-groups --python 3.12
make ci
```

`.env.example` contains local-only credentials. Do not reuse them outside a disposable development environment. The `.env` file is ignored by Git.

## Run the services

```bash
docker compose up --build --wait
```

The API is bound to `127.0.0.1:8000`. PostgreSQL is bound to `127.0.0.1:5432`. The PostgreSQL init scripts create the API, worker and migrator roles on a fresh volume. Apply the schema using the protected migrator credential before enabling database-backed operations:

```bash
# Use the host-published port when running Make from the host.
export CREDITSHIELD_MIGRATION_DATABASE_URL='postgresql+psycopg://creditshield_migrator_login:<migration-password>@127.0.0.1:5432/creditshield'
make db-upgrade
make db-check
```

The API health endpoints remain available while `/v1` is contract-only. Check:

```bash
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
docker compose logs --tail=50 api worker postgres
```

Stop without deleting the local database volume:

```bash
docker compose down
```

To delete the local database volume as well, use `docker compose down --volumes` only when you intentionally want to reset local development data.

## Developer commands

| Command | Purpose |
|---|---|
| `make sync` | Install exact locked API runtime and dev dependencies (without optional ML toolchain) |
| `make ml-sync` | Install the additional pinned ML research/training dependency group |
| `make ml-env-check` | Check pinned ML package versions and six public model-family imports; does not fit models |
| `make format` / `make format-check` | Ruff formatter |
| `make lint` | Ruff linter |
| `make type-check` | Strict mypy |
| `make test-core` | Offline unit and architecture tests |
| `make test-contract` | Check generated OpenAPI and contract tests |
| `make test-postgres` | Create an isolated PostgreSQL database, test fresh/upgrade/downgrade migrations, compare ORM metadata, then run real isolation/concurrency tests |
| `make test-e2e` | Build and smoke-test a disposable Compose stack |
| `make db-upgrade` / `make db-current` | Apply or inspect Alembic migrations using the migrator URL |
| `make db-check` | Compare live PostgreSQL schema with SQLAlchemy metadata |
| `make service-key ARGS='…'` | Protected operator issue/rotate/revoke command |
| `make docs-check` | Required docs, Markdown links and acceptance ID baseline |
| `make gmsc-archive-audit` | Check pinned GMSC ZIP SHA and ZIP member metadata only; does not read CSV/XLS contents or verify data-owner admission |
| `make gmsc-model-plan-check` | Validate the frozen model experiment preregistration; does not authorize or run model training |
| `make gmsc-bundle-check GMSC_BUNDLE_MANIFEST=…` | Verify a local model bundle manifest and component hashes; never authorizes activation |
| `make gmsc-registry-check` | Verify the private append-log schema and SHA-256 chain; empty registry means no experiment has run |
| `make ci` | All offline quality/unit/contract/documentation checks |

PostgreSQL integration test. The supplied URL is an administrative connection with `CREATEDB` and `CREATEROLE`; the runner creates a uniquely named temporary database and removes only that database and the exact application roles it created. Because PostgreSQL roles are cluster-wide, it refuses to modify or reuse any pre-existing application role by default. Run it against a dedicated disposable PostgreSQL cluster. Only `scripts/compose_smoke.sh` opts into reusing the roles initialized inside its unique disposable Compose project; the runner verifies their full security attributes, exact memberships and matching passwords, and never alters or drops them in that mode.

```bash
export CREDITSHIELD_TEST_DATABASE_URL='postgresql+psycopg://admin:password@127.0.0.1:5432/postgres'
make test-postgres
```

The runner refuses to change or reuse pre-existing application roles because PostgreSQL roles are cluster-wide; provide a dedicated disposable PostgreSQL cluster with no `creditshield_api`, `creditshield_worker`, `creditshield_migrator` group roles or their login roles. It creates only the roles needed by this test run and drops only those it created after dropping the temporary database. The suite exercises two organizations with overlapping subject UUIDs, client-level isolation, forged GUC attempts, API-key verification/staged rotation/revocation, immutable revisions/audit, idempotency races, worker `SKIP LOCKED` claims and fencing, and fail-closed retention. It tests a fresh install, upgrade from the previous revision, downgrade/re-upgrade and `alembic check`.

Service credentials are managed by the operator CLI. It requires `CREDITSHIELD_MIGRATION_DATABASE_URL` and `CREDITSHIELD_API_KEY_PEPPER`; the newly issued raw token is printed once and must be stored in the bank's secret manager:

```bash
make service-key ARGS='issue --organization-id <uuid> --integration-id <uuid> --environment test --permissions decision:write,explanation:read'
make service-key ARGS='rotate --credential-id <uuid>'
make service-key ARGS='revoke --credential-id <uuid>'
```

Compose smoke test creates a unique disposable Compose project and removes only its own test volume on exit. It does not touch the regular `creditshield-local` volume.

## Contracts and implementation status

- `contracts/openapi.json` is the versioned **design contract**, generated from the Pydantic transport schema. Synthetic request/error/status examples are in `contracts/examples/`; tests validate them against the matching schemas. They do not imply that every described route is already enabled.
- `src/creditshield/api/main.py` exposes only health routes in this stage. Swagger/ReDoc and the runtime OpenAPI endpoint are disabled until the contract and implementation can be released together.
- The ten feature fields use their exact source names. Only `MonthlyIncome` and `NumberOfDependents` allow `null`. Unknown keys, booleans as numbers, non-finite numbers, negative counts and fractional counts are rejected. Ratios above `1` are preserved rather than clipped.
- The error envelope carries a stable machine code, safe detail and request trace ID. Request bodies, borrower identifiers, credentials and arbitrary exception text are not written to ordinary logs.
- PostgreSQL storage is implemented under `src/creditshield/adapters/persistence/`. `creditshield_api_login` and `creditshield_worker_login` are non-superuser, `NOBYPASSRLS` credentials. The non-login `creditshield_migrator` role owns the schema and is the only role with `BYPASSRLS`; its login is reserved for migrations and operator commands.
- RLS scope is stored in the private `creditshield_private.tenant_scopes` table, keyed by backend PID and transaction ID. API scope is populated only after PostgreSQL verifies the full token digest and active integration; worker scope is populated only for a currently leased job. User-settable `app.*` GUCs are not used by policies.
- `decisions.py` atomically registers trusted contexts and decisions, validates the exact ten feature keys, appends optimistic-versioned immutable revisions, supersedes prior explanations and creates durable jobs. Decision contexts/revisions, evidence, projections, review events, receipts, usage and audit records have append-only database triggers.
- API-key hashes are not readable by API/worker roles. Job claiming uses `FOR UPDATE SKIP LOCKED`, expiring leases and fencing tokens; jobs for superseded revisions are fenced before they can publish results.
- Retention policies and deletion requests are stored and audited. Physical deletion/anonymization is deliberately disabled: requests are marked `BLOCKED` until legal approvals, external-store coverage, recovery/journal controls and an approved executor exist.
- `make test-postgres` now runs the full PostgreSQL migration and storage-security suite; `make ci` remains the offline quality/unit/contract/docs gate. Compose E2E is a separate gate.

## GiveMeSomeCredit research status

The current GMSC archive is locally available and its SHA-256/ZIP metadata match the technical specification. Real CSV/XLS payload access remains blocked until the Data Owner provides the signed admission manifest and signer trust policy (BLK-004), the three-way preparation/training/evaluator boundary is physically proven (BLK-005), and the Model Owner approves the exact preregistration SHA (BLK-011). Preparation and training commands fail closed while those approvals are pending. The six model candidates, equal search budget, metrics, tolerances and evaluator policy are pre-registered in [`configs/ml/gmsc_preregistration.json`](configs/ml/gmsc_preregistration.json). The pinned ML toolchain, synthetic model-family fit smoke tests, grouped fold tooling, calibration/metrics helpers, private experiment registry and bundle integrity checks are available. **No estimator has been fitted on GMSC**; no real-dataset statistics or performance claims exist. Synthetic fit tests do not prove physical ACL isolation or model quality on the dataset. See [`docs/GMSC_DATA_PREPARATION.md`](docs/GMSC_DATA_PREPARATION.md), [`docs/GMSC_MODEL_EXPERIMENTS.md`](docs/GMSC_MODEL_EXPERIMENTS.md), [`reports/GMSC_MODEL_CARD.md`](reports/GMSC_MODEL_CARD.md) and [`reports/GMSC_MODEL_COMPARISON.md`](reports/GMSC_MODEL_COMPARISON.md).

## Scope boundaries

This repository does not build a website, frontend, customer/bank portal, admin dashboard, billing, payment, tariff, platform orchestration or external bank-model adapter. It does not require Redis, Kafka, Kubernetes, GPU, a cloud LLM or Qwen to start the basic local API. Commercial metering remains disabled by default.

## Project records

- [Development plan](DEVELOPMENT_PLAN.md)
- [Architecture](docs/architecture.md)
- [Configuration](docs/configuration.md)
- [API contract](docs/api-contract.md)
- [Server-to-server integration guide](docs/integration.md)
- [Production-readiness criteria](docs/production-readiness.md)
- [Current progress](PROGRESS.md)
- [Open blockers](BLOCKERS.md)
