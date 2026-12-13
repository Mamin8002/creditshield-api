# CreditShield Core + API

CreditShield explains an already completed bank decision. It does **not** make approval/decline decisions and does not infer a bank's official reason from a risk-model estimate.

This repository is being delivered in small phases against [`docs/TECHNICAL_SPECIFICATION.md`](docs/TECHNICAL_SPECIFICATION.md). The current implementation is the P1 architecture/API-contract foundation. Runtime HTTP endpoints are limited to `/health/live` and `/health/ready`; the remaining versioned operations are described in [`contracts/openapi.json`](contracts/openapi.json) and explicitly marked `contract-only` until their implementation phases. The worker starts in visible standby mode and does not claim or consume jobs yet.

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

The API is bound to `127.0.0.1:8000`. PostgreSQL is bound to `127.0.0.1:5432`. The worker connects to PostgreSQL and remains in explicit standby. Check:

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
| `make sync` | Install exact locked runtime and dev dependencies |
| `make format` / `make format-check` | Ruff formatter |
| `make lint` | Ruff linter |
| `make type-check` | Strict mypy |
| `make test-core` | Offline unit and architecture tests |
| `make test-contract` | Check generated OpenAPI and contract tests |
| `make test-postgres` | Test connectivity to a real PostgreSQL server |
| `make test-e2e` | Build and smoke-test a disposable Compose stack |
| `make docs-check` | Required docs, Markdown links and acceptance ID baseline |
| `make ci` | All offline quality/unit/contract/documentation checks |

PostgreSQL integration test:

```bash
export CREDITSHIELD_TEST_DATABASE_URL='postgresql+psycopg://user:password@127.0.0.1:5432/creditshield_test'
make test-postgres
```

Compose smoke test creates a unique disposable Compose project and removes only its own test volume on exit. It does not touch the regular `creditshield-local` volume.

## Contracts and implementation status

- `contracts/openapi.json` is the versioned **design contract**, generated from the Pydantic transport schema. Synthetic request/error/status examples are in `contracts/examples/`; tests validate them against the matching schemas. They do not imply that every described route is already enabled.
- `src/creditshield/api/main.py` exposes only health routes in this stage. Swagger/ReDoc and the runtime OpenAPI endpoint are disabled until the contract and implementation can be released together.
- The ten feature fields use their exact source names. Only `MonthlyIncome` and `NumberOfDependents` allow `null`. Unknown keys, booleans as numbers, non-finite numbers, negative counts and fractional counts are rejected. Ratios above `1` are preserved rather than clipped.
- The error envelope carries a stable machine code, safe detail and request trace ID. Request bodies, borrower identifiers, credentials and arbitrary exception text are not written to ordinary logs.
- `make test-postgres` currently validates a real PostgreSQL connection only. Migrations, runtime/migration roles, row-level security, durable job leasing, retries, fencing and transactional outbox belong to later registered plan stages and are not represented as implemented here.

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
