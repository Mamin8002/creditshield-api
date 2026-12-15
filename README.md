# CreditShield Core + API

CreditShield explains an already completed bank decision. It does **not** make approval/decline decisions and does not infer a bank's official reason from a risk-model estimate.

The local refusal-explanation path runs end to end: the bank registers an already-made decision, supplies revision-bound field/reason evidence, the deterministic Core worker builds a typed projection, and authenticated GET reapplies the current disclosure policy before returning it. Verified bank reasons and permitted facts can produce `VERIFIED`/`FACTS_ONLY`; incomplete provenance produces a neutral `LIMITED` result. The basic explanation path does not require Qwen or a trained ML model. The first client question atomically provisions a dialog and its first message; deterministic templates answer supported typed intents from the current policy-filtered projection, while free text receives supported topics. Assistant answers are stored as versioned dialog messages and re-rendered under current permissions on history reads. Qwen supervisor, artifact authorization, tokenizer and worker-executor primitives exist, but the real model is not approved and Qwen is not wired into the HTTP question flow or main worker process. Scenarios remain unsupported. The internal delivery-token issuer and receipt persistence are implemented, but public issuance remains blocked until a separate POST contract is approved; GET remains read-only. Bank review callbacks remain unavailable until the bank approves their authority and transition rules. The worker starts the outbox dispatcher, but its sink is disabled by default and external delivery is not enabled. No real GMSC training, Qwen inference, bank approval, or production readiness is claimed.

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

The local API exposes health routes and the mounted v1 operations described below. Use only synthetic test records while required acceptance IDs and external approvals remain open. Check:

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
| `make acceptance ID=A01 PROFILE=FACTS_ONLY` | Run the normative full criterion suite; absent suite/evidence remains `NOT_TESTED` |
| `make acceptance-focused ID=A01 PROFILE=FACTS_ONLY` | Run diagnostic regression subset; success is `PARTIAL`, never full acceptance |
| `make acceptance-report` / `make acceptance-validate` | Generate and validate the SHA-bound inventory of all 77 acceptance IDs and three readiness levels |
| `make test-load LOAD_PROFILE=… LOAD_BASE_URL=http://127.0.0.1:8000` | Run an explicitly frozen synthetic load profile; no target capacity is inferred |
| `make test-qwen-benchmark QWEN_BENCHMARK_ARGS='…'` | Run the signed-GGUF 100-turn technical benchmark after all trust/cgroup prerequisites exist |
| `make handoff-check` | Read-only SUP-012 Git/PR/CI handoff validation |

Generate bounded, deterministic synthetic feature fixtures (never GMSC rows or outcome labels):

```bash
uv run --frozen python scripts/generate_synthetic_fixtures.py \
  --output /tmp/creditshield-synthetic.jsonl --seed 20261215 --rows 40
```

The generated sibling manifest records `synthetic=true`, seed, schema version, row count and SHA-256. The output command refuses traversal/symlink paths and accidental overwrite; `--force` is required to replace existing files.

PostgreSQL integration test. The supplied URL is an administrative connection with `CREATEDB` and `CREATEROLE`; the runner creates a uniquely named temporary database and removes only that database and the exact application roles it created. Because PostgreSQL roles are cluster-wide, it refuses to modify or reuse any pre-existing application role by default. Run it against a dedicated disposable PostgreSQL cluster. Only `scripts/compose_smoke.sh` opts into reusing the roles initialized inside its unique disposable Compose project; the runner verifies their full security attributes, exact memberships and matching passwords, and never alters or drops them in that mode.

```bash
export CREDITSHIELD_TEST_DATABASE_URL='postgresql+psycopg://admin:password@127.0.0.1:5432/postgres'
make test-postgres
```

The runner refuses to change or reuse pre-existing application roles because PostgreSQL roles are cluster-wide; provide a dedicated disposable PostgreSQL cluster with no `creditshield_api`, `creditshield_worker`, `creditshield_migrator`, or `creditshield_key_admin` group roles or their login roles. It creates only the roles needed by this test run and drops only those it created after dropping the temporary database. The suite exercises two organizations with overlapping subject UUIDs, client-level isolation, forged GUC attempts, API-key verification/staged rotation/revocation, immutable revisions/audit, idempotency races, worker `SKIP LOCKED` claims and fencing, and fail-closed retention. It tests a fresh install, upgrade from the previous revision, downgrade/re-upgrade and `alembic check`.

Service credentials are managed by the operator CLI through the dedicated `creditshield_key_admin_login` / `creditshield_key_admin` database identity. It requires `CREDITSHIELD_KEY_ADMIN_DATABASE_URL` and `CREDITSHIELD_API_KEY_PEPPER`; the connection URL must use the key-admin login, which receives only the narrow issue/rotate/revoke/check-access functions. The migrator credential is not used for service-key lifecycle operations. The newly issued raw token is printed once and must be stored in the bank's secret manager:

```bash
make service-key ARGS='issue --organization-id <synthetic-org-uuid> --integration-id <synthetic-integration-uuid> --environment test --permissions contexts:write,decisions:write,explanations:create --expires-in-days 1'
make service-key ARGS='rotate --credential-id <uuid>'
make service-key ARGS='revoke --credential-id <uuid>'
make service-key ARGS='check-access'
```

Compose smoke test creates a unique disposable Compose project and removes only its own test volume on exit. It does not touch the regular `creditshield-local` volume.

## Contracts and implementation status

- `contracts/openapi.json` is the versioned **design contract**, generated from the Pydantic transport schema. Synthetic request/error/status examples are in `contracts/examples/`; each operation carries a runtime status of `implemented`, `partial` or `contract-only`.
- `src/creditshield/api/main.py` mounts the context/decision/revision/explanation, dialog, delivery, question and review routers. Swagger/ReDoc are available only in `local` and `test` environments.
- The ten feature fields use their exact source names. Only `MonthlyIncome` and `NumberOfDependents` allow `null`. Unknown keys, booleans as numbers, non-finite numbers, negative counts and fractional counts are rejected. Ratios above `1` are preserved rather than clipped.
- The error envelope carries a stable machine code, safe detail and request trace ID. Request bodies, borrower identifiers, credentials and arbitrary exception text are not written to ordinary logs.
- PostgreSQL storage is implemented under `src/creditshield/adapters/persistence/`. API, worker and key-admin logins are non-superuser, `NOBYPASSRLS` credentials with separate non-login group roles. The non-login `creditshield_migrator` role owns the schema and is the only application role with `BYPASSRLS`; its login is reserved for migrations. The separate key-admin identity receives only the database functions required for service-key lifecycle operations.
- RLS scope is stored in the private `creditshield_private.tenant_scopes` table, keyed by backend PID and transaction ID. API scope is populated only after PostgreSQL verifies the full token digest and active integration; worker scope is populated only for a currently leased job. User-settable `app.*` GUCs are not used by policies.
- The active decision routes register trusted contexts and decisions, append optimistic-versioned immutable revisions, enqueue explanation jobs and expose status reads. The deterministic Core worker validates revision-bound evidence and the current disclosure policy, persists a typed envelope, and GET reconstructs the client projection under the live policy. Missing provenance never becomes a client claim and yields neutral LIMITED. Scenario requests remain unsupported.
- Dialog read, delivery receipt, question and review create/read routes are mounted through separate workflow gateways. The internal delivery-token issuer and receipt persistence are implemented, but there is no public issuance route while GET must remain read-only; a separate POST operation needs approval under BLK-009. A first question creates the dialog, user message and versioned assistant answer atomically with `201`; later messages require `dialog_id + expected_dialog_version`. History reads re-render stored assistant responses against the current disclosure policy, and expired dialogs return 410. Template answers use the current typed projection; no Qwen invocation is claimed. Review event callbacks return 503 until the owning bank approves authentication and state-transition rules. Creating a review atomically stores a restricted `review.created` outbox row. The worker runs the outbox dispatcher; the optional HTTP receiver is restricted to explicit loopback local/test configuration and remains disabled by default. Commercial metering remains disabled.
- API-key hashes are not readable by API/worker roles. Job claiming uses `FOR UPDATE SKIP LOCKED`, expiring leases and fencing tokens; jobs for superseded revisions are fenced before they can publish results.
- Retention policies and deletion requests are stored and audited. Physical deletion/anonymization is deliberately disabled: requests are marked `BLOCKED` until legal approvals, external-store coverage, recovery/journal controls and an approved executor exist.
- `make test-postgres` now runs the full PostgreSQL migration and storage-security suite; `make ci` remains the offline quality/unit/contract/docs gate. Compose E2E is a separate gate.

## GiveMeSomeCredit research status

The current GMSC archive is locally available and its SHA-256/ZIP metadata match the technical specification. Real CSV/XLS payload access remains paused: the recorded source and terms-of-use permitting the specific local research/training purpose are not yet confirmed (BLK-004), and the preparation/training/evaluator trust zones have not been physically proven (BLK-005). The current user pause also remains in force. Under r6/D-055, a signed Data Owner manifest is required for production admission, not for local research; the Model Owner approves the first accepted model, not each experiment (BLK-011). The six model candidates, equal search budget, metrics, tolerances and evaluator policy are pre-registered in [`configs/ml/gmsc_preregistration.json`](configs/ml/gmsc_preregistration.json). The pinned ML toolchain, synthetic model-family fit smoke tests, grouped fold tooling, calibration/metrics helpers, private experiment registry and bundle integrity checks are available. **No estimator has been fitted on GMSC**; no real-dataset statistics or performance claims exist. Synthetic fit tests do not prove physical ACL isolation or model quality on the dataset. See [`docs/GMSC_DATA_PREPARATION.md`](docs/GMSC_DATA_PREPARATION.md), [`docs/GMSC_MODEL_EXPERIMENTS.md`](docs/GMSC_MODEL_EXPERIMENTS.md), [`reports/GMSC_MODEL_CARD.md`](reports/GMSC_MODEL_CARD.md) and [`reports/GMSC_MODEL_COMPARISON.md`](reports/GMSC_MODEL_COMPARISON.md).

## Scope boundaries

This repository does not build a website, frontend, customer/bank portal, admin dashboard, billing, payment, tariff, platform orchestration or external bank-model adapter. It does not require Redis, Kafka, Kubernetes, GPU, a cloud LLM or Qwen to start the basic local API. Commercial metering remains disabled by default.

## Project records

- [Development plan](DEVELOPMENT_PLAN.md)
- [Architecture](docs/architecture.md)
- [Configuration](docs/configuration.md)
- [API contract](docs/api-contract.md)
- [Server-to-server integration guide](docs/integration.md)
- [Model card](docs/model-card.md)
- [Evidence and acceptance artifacts](docs/evidence.md)
- [Operations](docs/operations.md)
- [Deployment](docs/deployment.md)
- [Scaling and capacity planning](docs/scaling.md) / [capacity profiles](docs/capacity-planning.md)
- [Monitoring](docs/monitoring.md)
- [Disaster recovery](docs/disaster-recovery.md)
- [Platform integration](docs/platform-integration.md)
- [Usage metering](docs/usage-metering.md)
- [LLM evaluation](docs/llm-evaluation.md) / [benchmarks](docs/benchmarks.md)
- [Release checklist](docs/release-checklist.md) / [known limitations](docs/known-limitations.md)
- [Postman collection](postman/CreditShield-Core-API.postman_collection.json)
- [Python example](examples/integrations/python/README.md) / [server-JS example](examples/integrations/server-js/README.md)
- [Production-readiness criteria](docs/production-readiness.md)
- [Current progress](PROGRESS.md)
- [Open blockers](BLOCKERS.md)
